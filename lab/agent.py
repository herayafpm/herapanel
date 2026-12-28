"""WSL pilot agent. Install a root-owned copy, never run from a site volume."""
import json
import os
import pwd
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
from http.client import HTTPConnection
from pathlib import Path

import obs
import dbconnect
import siteid
import siteops
import stagingauth
import webhook
import database
import dbmove
import downloads
import github_bridge
import isolation as linux
import fsquota
import modules
import phpconfig
import phpmyadmin
import sitelogs
import sysinfo
import siterestore
import sitepurge
import installretry
import bootcheck
import web
import webserver
from verify import as_user, output
from workpool import Pool, RouteTable

dbpath = os.path.join(os.environ.get('HERA_DATA', '/var/lib/hera-panel/data'), 'hera.db')
state = Path('/var/lib/hera-agent')
base = linux.base
units = linux.units
query = """SELECT d.*,s.domain,s.mode,(p.site IS NOT NULL OR m.blocked OR dl.site IS NOT NULL) AS stopped,
(stg.site IS NOT NULL) AS staging,
s.owner AS owner,coalesce(dm.actual,'Shared') AS dbmode,dm.ram AS dbram,dm.leftover AS dbleft
FROM deployments d JOIN sites s ON s.id=d.site JOIN members m ON m.id=s.owner
LEFT JOIN paused p ON p.site=s.id LEFT JOIN deletions dl ON dl.site=s.id LEFT JOIN stagings stg ON stg.site=s.id
LEFT JOIN dbmodes dm ON dm.owner=s.owner"""
run = linux.run


def descriptor(row):
    sid = row['site']
    if type(sid) is not int or not 0 < sid < 10**12:
        raise ValueError('Invalid ID')
    domain = row['domain']
    if len(domain)>253 or '.' not in domain or not all(
        re.fullmatch('[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label) for label in domain.split('.')):
        raise ValueError('Invalid domain')
    if row['mode'] not in ('Native','Container'):
        raise ValueError('Invalid runtime')
    for key, low, high in [('cpu',10,200),('ram',256,2048),('tasks',32,512),('disk',1,10)]:
        if type(row[key]) is not int or not low <= row[key] <= high:
            raise ValueError('Invalid quota')
    name = f'hp_panel_{sid}'
    owner, mode = row['owner'], row['dbmode']
    leftover = database.sock_for(row['dbleft'], owner) if row['dbleft'] else None
    return dict(linux_user=name, site=domain, domain=domain, database=name, staging=bool(row['staging']),
                php_version=row['php_version'] if 'php_version' in row.keys() else '8.3',
                dbowner=owner, dbsock=database.sock_for(mode, owner), dbram=row['dbram'] if mode=='Dedicated' else None,
                dbleft=leftover if row['dbleft']=='Shared' else None,
                backend='systemd' if row['mode']=='Native' else 'podman-rootless',
                socket=f'/run/hera/{name}/php.sock', volume=f'/srv/hera/sites/{name}')


def marker_matches(marker, site):
    return siteid.same(json.loads(marker.read_text()), site)


def check_site_artifacts(site):
    """Do not attach retained material from an earlier site to a reused legacy ID."""
    name = site['linux_user']
    marker = state / (name + '.json')
    if marker.exists():
        if not marker_matches(marker, site):
            raise RuntimeError('Identity mismatch')
        return
    retained = [siteops.BACKUPS / name]
    retained += [siteops.CONFIG / (name + suffix) for suffix in
                 ('.repository', '.password', '.json', '.ini', '.key', '.fetch')]
    if any(path.exists() or path.is_symlink() for path in retained):
        raise RuntimeError('Sisa backup atau konfigurasi untuk ID situs ini harus diperiksa admin.')


def reserve_retained_ids(db):
    """Migrate locally retained legacy IDs before the agent provisions new sites."""
    for root, pattern in (
        (siteops.BACKUPS, r'hp_panel_([1-9][0-9]{0,11})'),
        (siteops.CONFIG, r'hp_panel_([1-9][0-9]{0,11})\.(?:repository|password|json|ini|key|fetch)'),
    ):
        if not root.exists():
            continue
        for path in root.iterdir():
            match = re.fullmatch(pattern, path.name)
            if match:
                db.execute('INSERT OR IGNORE INTO retired_site_ids(id) VALUES(?)', (int(match.group(1)),))


def volume(site, size, uid, gid):
    name = site['linux_user']
    path = Path(site['volume'])
    image = state/(name+'.ext4')
    if path.resolve()!=path:
        raise ValueError('Unexpected volume path')
    if not image.exists():
        if path.exists() or path.is_symlink():
            # A restore can leave an unmounted empty directory from a site ID that is no longer in the
            # snapshot. Remove only an empty plain directory; anything else is retained for the operator.
            if path.is_symlink() or not path.is_dir() or path.is_mount():
                raise ValueError('Existing volume')
            try:
                path.rmdir()
            except OSError:
                raise ValueError('Existing volume') from None
        tmp = image.with_suffix('.building')
        run('truncate','-s',f'{size}G',tmp)
        run('mkfs.ext4','-q','-m','0','-F',tmp)
        tmp.replace(image)
    if image.stat().st_size != size*1024**3:
        raise ValueError('Disk size is immutable')
    path.mkdir(exist_ok=True,mode=0o700)
    unit = output('systemd-escape','--path','--suffix=mount',str(path))
    linux.write(units/unit,f"""[Unit]
Description=Hera site storage {name}
Before=local-fs.target
[Mount]
What={image}
Where={path}
Type=ext4
Options=loop,nodev,nosuid,noexec
[Install]
WantedBy=local-fs.target""")
    run('systemctl','daemon-reload')
    run('systemctl','enable','--now',unit)
    if not path.is_mount():
        raise RuntimeError('Mount failed')
    os.chown(path,uid,gid)
    path.chmod(0o700)


def setup(site,row):
    name = site['linux_user']
    php = phpconfig.load(name, site.get('php_version', '8.3'))
    check_site_artifacts(site)
    uid,gid = linux.account(name)
    volume(site,row['disk'],uid,gid)
    fsquota.sync_user(name, int(row['disk'])*1024**3)
    web.sockets([site],name)
    marker = state/(name+'.json')
    if site['dbram']:
        database.ensure_dedicated(site['dbowner'],site['dbram'])
    if not marker.exists():
        database.grant_sites([name],site['dbsock'])
        default_layout(site)
        marker.write_text(json.dumps(siteid.identity(site)))
    if not marker_matches(marker,site):
        raise RuntimeError('Identity mismatch')
    version = state/(name+'.v1')
    if not version.exists():
        web.prepare_root(base,site,[],php)
        version.touch()
    limits = f"CPUQuota={row['cpu']}%\nMemoryMax={row['ram']}M\nTasksMax={row['tasks']}"
    root = base/'php'/name
    if site['backend']=='systemd':
        linux.native(site,root,limits,php['version'])
        group = f'hera_{name}.slice'
    else:
        user = as_user(name,uid)
        cached = state/(name+'.v1.image')
        image = cached.read_text() if cached.exists() else None
        linux.container(site,root,limits,uid,image,php['version'])
        cached.write_text(output(*user,'podman','inspect','--format','{{.Image}}',name))
        group = f'user-{uid}.slice'
    group_path = Path('/sys/fs/cgroup')/('user.slice' if group.startswith('user-') else '')/group
    quota,period = map(int,(group_path/'cpu.max').read_text().split())
    if (quota*100 != period*row['cpu'] or int((group_path/'memory.max').read_text())!=row['ram']*1048576
            or int((group_path/'pids.max').read_text())!=row['tasks']):
        raise RuntimeError('Kernel rejected limits')


DEFAULT_INDEX = """<?php
header('Content-Type: text/html; charset=UTF-8');
?><!doctype html>
<html lang="id">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>HeraPanel</title></head>
<body><h1>HeraPanel</h1><p>Situs PHP siap. Unggah atau sunting berkas di folder <code>www/</code> dengan <code>index.php</code> sebagai titik masuk.</p></body>
</html>
"""
LEGACY_INDEX = """<?php
require __DIR__ . '/public/index.php';
"""


def write_owned(path, content, uid, gid):
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    except FileExistsError:
        return False
    with os.fdopen(fd, 'w', encoding='utf-8') as out:
        out.write(content)
    os.chown(path, uid, gid)
    os.chmod(path, 0o644)
    return True


def default_layout(site):
    """Create the generic PHP layout for new sites and migrate legacy site folders once."""
    name = site['linux_user']
    volume = Path(site['volume'])
    if not volume.is_dir() or volume.is_symlink() or not volume.is_mount():
        return False
    www = volume / 'www'
    if www.is_symlink():
        raise RuntimeError('Unexpected www symlink')
    if not www.exists():
        try:
            user = pwd.getpwnam(name)
        except KeyError:
            return False
        www.mkdir(mode=0o755)
        os.chown(www, user.pw_uid, user.pw_gid)
        www.chmod(0o755)
    elif not www.is_dir():
        raise RuntimeError('Unexpected www path')
    index = www / 'index.php'
    if index.exists() or index.is_symlink():
        return True
    try:
        user = pwd.getpwnam(name)
    except KeyError:
        return False
    legacy = www / 'public' / 'index.php'
    if legacy.is_file() and not legacy.is_symlink():
        write_owned(index, LEGACY_INDEX, user.pw_uid, user.pw_gid)
    else:
        write_owned(index, DEFAULT_INDEX, user.pw_uid, user.pw_gid)
    return True


def migrate_schema(db):
    """Drop retired columns and add the multi-PHP schema to existing lab databases."""
    columns = [row[1] for row in db.execute('PRAGMA table_info(sites)')]
    if 'app' in columns:
        db.execute('BEGIN IMMEDIATE')
        try:
            db.execute('DROP TRIGGER IF EXISTS deployment_freeze')
            db.execute('ALTER TABLE sites DROP COLUMN app')
            db.execute("""CREATE TRIGGER IF NOT EXISTS deployment_freeze BEFORE UPDATE OF domain,owner,mode ON sites
WHEN EXISTS(SELECT 1 FROM deployments WHERE site=old.id)
BEGIN SELECT RAISE(ABORT,'deployed site'); END""")
            db.execute('COMMIT')
        except BaseException:
            db.execute('ROLLBACK')
            raise
    db.execute('BEGIN IMMEDIATE')
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS php_versions(
 version TEXT PRIMARY KEY,
 enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)))""")
        db.execute("INSERT OR IGNORE INTO php_versions(version,enabled) VALUES('8.3',1),('8.4',1)")
        dep_columns = [row[1] for row in db.execute('PRAGMA table_info(deployments)')]
        if 'php_version' not in dep_columns:
            db.execute("ALTER TABLE deployments ADD COLUMN php_version TEXT NOT NULL DEFAULT '8.3'")
        for row in db.execute("SELECT d.site,d.php_version FROM deployments d").fetchall():
            name = f'hp_panel_{row[0]}'
            try:
                if not phpconfig.path_for(name).is_file():
                    continue
                version = phpconfig.load(name)['version']
            except (OSError, ValueError):
                continue
            if version != row[1]:
                db.execute('UPDATE deployments SET php_version=? WHERE site=?', (version, row[0]))
        db.execute('COMMIT')
    except BaseException:
        db.execute('ROLLBACK')
        raise


def module_enabled(name):
    """Whether a module is enabled; unrecorded modules keep their legacy installed behaviour."""
    data = modules.load_state()
    entry = data.get('modules', {}).get(name)
    return True if entry is None else bool(entry.get('enabled'))


def migrate_web_sites(db):
    """Install the generic front helper and default PHP layout once per existing site."""
    for row in db.execute("SELECT s.id,s.domain FROM sites s JOIN deployments d ON d.site=s.id WHERE d.state='ready'"):
        name = f'hp_panel_{row[0]}'
        if not (base / 'php' / name / 'app').is_dir():
            continue
        web.install_front(base, name)
        done = state / (name + '.front1')
        if done.exists():
            continue
        site = dict(linux_user=name, site=row['domain'], domain=row['domain'], volume=f'/srv/hera/sites/{name}')
        if not default_layout(site):
            continue
        done.write_text('1\n')


def stop(site):
    name = site['linux_user']
    if not (state/(name+'.json')).exists():
        return
    unit = 'hera-'+name+'.service'
    if site['backend']=='systemd':
        try:
            run('systemctl','disable','--now',unit)
        except subprocess.CalledProcessError:
            # A purge interrupted after runtime cleanup has no unit file left; only fail if it still exists.
            if (units/unit).exists():
                raise
    else:
        try:
            uid,_ = linux.account(name)
        except KeyError:
            return
        user = as_user(name,uid)
        path = Path('/etc/containers/systemd/users')/str(uid)/('hera-'+name+'.container')
        if path.exists():
            try:
                run(*user,'systemctl','--user','stop',unit)
            except subprocess.CalledProcessError:
                pass
            path.unlink()
            run(*user,'systemctl','--user','daemon-reload')


def connect():
    db = dbconnect.connect(dbpath, isolation_level=None, wal=True)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA trusted_schema=OFF')
    return db


working = sysinfo.agent_workers()
WORKERS = working
# Provisioning and backups are heavy. A full restore also owns the single private route.
LANES = ({'provision': 1, 'heavy': 1, 'restore_full': 1} if working <= 2 else
         {'provision': 2, 'heavy': 2, 'restore_full': 1})
HEAVY = ('backup', 'copy', 'restore', 'restore_file', 'resize')
pool = Pool(WORKERS, LANES, connect)
table = RouteTable(lambda active, private: web.frontend_for(base,units,active,panel=True,private=private))


def lane(kind):
    return 'restore_full' if kind == 'restore_full' else 'heavy' if kind in HEAVY else None


def site_name(site_id):
    return f'hp_panel_{site_id}'


def routes(db,extra=None,token=None):
    stagingauth.sync(db)
    def active():
        sites = [descriptor(r) for r in db.execute(query) if r['state']=='ready' and not r['stopped']]
        return [site for site in sites if not siterestore.maintenance(site['linux_user'])]
    # Separate configuration, port and PID from the benchmark frontend.
    table.write(pool.site, active, extra, token)


def release_routes(name):
    """A task that registered a temporary route clears it when it ends."""
    if name not in table.extras:
        return
    db = connect()
    try:
        table.release(name, lambda: [descriptor(r) for r in db.execute(query)
                                     if r['state']=='ready' and not r['stopped']
                                     and not siterestore.maintenance(descriptor(r)['linux_user'])])
    finally:
        db.close()


def probe(site,token=None):
    for _ in range(20):
        port = webserver.probe_port()
        conn = HTTPConnection('127.0.0.1',port,timeout=6)
        try:
            headers = {'Host':f"{site['domain']}:{port}"}
            if token:
                headers['X-Hera-Restore'] = token
            if site.get('staging') and webserver.probe_needs_secret():
                headers['X-Hera-Probe'] = stagingauth.probe_key()
            conn.request('GET','/',headers=headers)
            res = conn.getresponse()
            body = res.read(1)
            if res.status==200 and body:
                return
        except OSError:
            pass
        finally:
            conn.close()
        time.sleep(.5)
    raise RuntimeError('HTTP probe failed')


def reconcile(db,row):
    key = (row['site'],row['generation'])
    def update(status,message=''):
        db.execute('UPDATE deployments SET state=?,message=? WHERE site=? AND generation=?',
                   (status,message,*key))
    site = descriptor(row)
    update('running')
    try:
        if row['stopped']:
            routes(db)
            stop(site)
            update('stopped')
            return
        setup(site,row)
        current = db.execute(query+' WHERE d.site=?',(row['site'],)).fetchone()
        if current['stopped'] or current['generation']!=key[1]:
            routes(db)
            stop(site)
            update('stopped')
            return
        routes(db,site)
        probe(site)
        update('ready','HTTP lokal · 127.0.0.1:18788')
        installretry.clear(db,row['site'])
    except Exception as exc:
        traceback.print_exc()
        obs.event('error', 'agent.reconcile_failed', site=row['site'], generation=key[1], error=str(exc))
        update('failed',installretry.record_failure(db,*key))
        routes(db)
        stop(site)


def reconcile_task(db,site_id):
    # Re-read after waiting for a free worker: the request may have changed meanwhile.
    row = db.execute(query+' WHERE d.site=?',(site_id,)).fetchone()
    if row and needs_reconcile(row) and not siterestore.maintenance(site_name(site_id)):
        reconcile(db,row)


def purge_task(db,site_id):
    """Remove a site whose deletion is due. Resumes after an interruption; never undoes a cancelled request."""
    claimed = db.execute("UPDATE deletions SET phase='purging',message='' WHERE site=? AND phase IN ('waiting','purging') AND due<=unixepoch()",
                         (site_id,)).rowcount
    row = db.execute(query+' WHERE d.site=?',(site_id,)).fetchone() if claimed else None
    if row is None:
        return
    try:
        site = descriptor(row)
        routes(db)
        snapshot = sitepurge.purge(site,stop)
        db.execute('BEGIN IMMEDIATE')
        try:
            for sql in ('DELETE FROM operations WHERE site=?1','DELETE FROM deletions WHERE site=?1',
                        'DELETE FROM deployments WHERE site=?1','DELETE FROM sites WHERE id=?1'):
                db.execute(sql,(site_id,))
            db.execute('COMMIT')
        except BaseException:
            db.execute('ROLLBACK')
            raise
        print(f'site purged site={site_id} final_snapshot={snapshot}')
    except Exception as error:
        traceback.print_exc()
        step = getattr(error,'step','data situs')
        obs.event('error', 'agent.purge_failed', site=site_id, step=step, error=str(error))
        db.execute("UPDATE deletions SET phase='failed',message=? WHERE site=?",
                   (f'Pembersihan gagal pada langkah: {step}. Backup akhir yang sudah dibuat tetap tersimpan. Admin dapat mengulang.',site_id))


def needs_reconcile(row):
    return row['state']=='queued' or (row['state'] in ('ready','stopped') and
                                      bool(row['stopped'])!=(row['state']=='stopped'))


def operation_task(db,job):
    def update_routes(extra=None, token=None):
        routes(db, extra, token)
    def current(site_id):
        return lambda: db.execute(query+' WHERE d.site=?', (site_id,)).fetchone()
    def restore(site, row, job, data, auth):
        return siterestore.restore(site, current(row['site']), job, data, auth, update_routes, stop, setup, probe)
    def reload(site):
        routes(db)
        time.sleep(.5)
        probe(site)
    siteops.execute(db,job,query,descriptor,reload,restore)


def dbmove_task(db,owner):
    """Move the account's databases to the other instance, or discard the old copy. The loop already set 'running'."""
    row = db.execute('SELECT * FROM dbmodes WHERE owner=?',(owner,)).fetchone()
    if row['discard']:
        dbmove.discard(db,owner,query,descriptor)
    else:
        dbmove.move(db,owner,query,descriptor,stop,lambda: routes(db))


def backup_task(db,site):
    siteops.run_scheduled(site)


def backup_control_task(db):
    """Execute one queued admin request from the Monitoring page: trigger the backup service or update the timer."""
    row = db.execute("SELECT id,action,at,delay_minutes FROM backup_controls WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
    if not row:
        return
    claimed = db.execute("UPDATE backup_controls SET state='running',message='',updated=unixepoch() WHERE id=? AND state='queued'", (row['id'],)).rowcount
    if claimed != 1:
        return
    state, message = 'done', ''
    try:
        if row['action'] == 'trigger':
            result = subprocess.run(['systemctl', 'start', '--no-block', 'hera-state-backup.service'],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
            if result.returncode != 0:
                detail = (result.stderr or result.stdout).decode(errors='replace').strip()[:200]
                raise RuntimeError(detail or 'Gagal memulai layanan backup.')
            message = 'Permintaan backup dikirim; status diperbarui setelah layanan selesai.'
        elif row['action'] in ('schedule', 'reset'):
            argv = [sys.executable, '-B', '/opt/hera/lab/panelstate.py', 'schedule']
            if row['action'] == 'schedule':
                at = row['at'] or ''
                delay = row['delay_minutes']
                if not re.fullmatch(r'(?:[01]?\d|2[0-3]):[0-5]\d', at) or type(delay) is not int or not 0 <= delay <= 60:
                    raise ValueError('Jadwal backup tidak valid.')
                argv += ['--at', at, '--delay-minutes', str(delay)]
            else:
                argv.append('--reset')
            result = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=90)
            if result.returncode != 0:
                detail = (result.stderr or result.stdout).strip()
                raise RuntimeError(detail[-300:] if detail else 'Perintah jadwal gagal.')
            message = 'Jadwal backup disimpan.' if row['action'] == 'schedule' else 'Jadwal backup dikembalikan ke bawaan.'
        else:
            raise ValueError('Aksi backup tidak dikenal.')
    except Exception as exc:
        state, message = 'error', str(exc)[:300]
    db.execute("UPDATE backup_controls SET state=?,message=?,updated=unixepoch() WHERE id=?", (state, message, row['id']))


MODULE_RUNNER = '/opt/hera/lab/module-runner.py'
MIGRATION_RUNNER = '/opt/hera/lab/migration-runner.py'


def module_actions_task(db):
    """Start an approved module plan in a transient unit outside hera-agent so a checkpoint can stop Hera."""
    row = db.execute("SELECT id FROM module_actions WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
    if not row:
        return
    if db.execute("UPDATE module_actions SET state='running',updated=unixepoch() WHERE id=? AND state='queued'",
                  (row['id'],)).rowcount != 1:
        return
    unit = f'hp-modules-{row["id"]}'
    try:
        proc = subprocess.run(['systemd-run', '--unit', unit, '--collect', '--quiet',
                               '--description', 'HeraPanel Module Manager apply',
                               sys.executable, '-B', MODULE_RUNNER, str(row['id'])],
                              capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            raise RuntimeError('systemd-run failed')
    except Exception:
        db.execute("UPDATE module_actions SET state='error',result=?,updated=unixepoch() WHERE id=?",
                   (json.dumps({'ok': False, 'error': 'Gagal memulai penerapan modul.'}), row['id']))


def module_migrations_task(db):
    """Start an approved web server migration in a transient unit outside hera-agent."""
    row = db.execute("SELECT id FROM module_migrations WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
    if not row:
        return
    if db.execute("UPDATE module_migrations SET state='running',updated=unixepoch() WHERE id=? AND state='queued'",
                  (row['id'],)).rowcount != 1:
        return
    unit = f'hp-migrate-{row["id"]}'
    try:
        proc = subprocess.run(['systemd-run', '--unit', unit, '--collect', '--quiet',
                               '--description', 'HeraPanel web server migration',
                               sys.executable, '-B', MIGRATION_RUNNER, str(row['id'])],
                              capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            raise RuntimeError('systemd-run failed')
    except Exception:
        db.execute("UPDATE module_migrations SET state='error',result=?,updated=unixepoch() WHERE id=?",
                   (json.dumps({'ok': False, 'error': 'Gagal memulai migrasi web server.'}), row['id']))


NOTIFY_FILE = Path('/var/lib/hera-monitor/notify.json')
NOTIFY_MONITOR = '/opt/hera/lab/monitor.py'


def monitor_notify_tasks(db):
    """Apply notification settings to the collector config and answer queued test requests."""
    row = db.execute("SELECT * FROM monitor_notify WHERE id=1 AND applied=0").fetchone()
    if row:
        try:
            if row['enabled']:
                payload = {'enabled': True, 'notify_resolved': bool(row['notify_resolved'])}
                if row['webhook_url']:
                    payload['webhook'] = {'url': row['webhook_url'], 'secret': row['webhook_secret']}
                if row['telegram_token'] and row['telegram_chat']:
                    payload['telegram'] = {'token': row['telegram_token'], 'chat_id': row['telegram_chat']}
                if row['email_host'] and row['email_from'] and row['email_to']:
                    recipients = [item.strip() for item in row['email_to'].split(',') if item.strip()]
                    payload['email'] = {
                        'host': row['email_host'], 'port': int(row['email_port']),
                        'ssl': bool(row['email_ssl']), 'starttls': bool(row['email_starttls']),
                        'username': row['email_username'], 'password': row['email_password'],
                        'from': row['email_from'], 'to': recipients,
                    }
            else:
                payload = {'enabled': False}
            NOTIFY_FILE.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(prefix='.notify.', suffix='.tmp', dir=NOTIFY_FILE.parent)
            try:
                os.fchown(fd, 0, 0)
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, 'w', encoding='utf-8') as out:
                    json.dump(payload, out, indent=2)
                    out.write('\n')
                    out.flush()
                    os.fsync(out.fileno())
                os.replace(temporary, NOTIFY_FILE)
            except BaseException:
                try:
                    os.unlink(temporary)
                except FileNotFoundError:
                    pass
                raise
            db.execute("UPDATE monitor_notify SET applied=1,message='',updated=unixepoch() WHERE id=1")
        except Exception:
            traceback.print_exc()
            db.execute("UPDATE monitor_notify SET applied=2,message=?,updated=unixepoch() WHERE id=1",
                       ('Gagal menerapkan konfigurasi notifikasi.',))
    action = db.execute("SELECT id FROM monitor_notify_actions WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
    if not action:
        return
    if db.execute("UPDATE monitor_notify_actions SET state='running',updated=unixepoch() WHERE id=? AND state='queued'",
                  (action['id'],)).rowcount != 1:
        return
    state, result = 'error', json.dumps({'ok': False, 'error': 'Tes notifikasi gagal dijalankan.'})
    try:
        proc = subprocess.run([sys.executable, '-B', NOTIFY_MONITOR, '--notify-test'],
                              capture_output=True, text=True, timeout=90)
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        data = json.loads(lines[-1]) if lines else None
        if isinstance(data, dict):
            state = 'done'
            result = json.dumps(data, ensure_ascii=False)[:4000]
    except Exception:
        pass
    db.execute("UPDATE monitor_notify_actions SET state=?,result=?,updated=unixepoch() WHERE id=?",
               (state, result, action['id']))


def webhook_task(db,pending,site):
    def reload(site):
        routes(db)
        time.sleep(.5)
        probe(site)
    webhook.run(db,pending,site,query,reload)


def main():
    state.mkdir(mode=0o700,exist_ok=True)
    if os.geteuid() == 0:
        sitelogs.prepare()
        try:
            if module_enabled('phpmyadmin'):
                phpmyadmin.ensure()
            else:
                phpmyadmin.stop_ready()
        except Exception:
            traceback.print_exc()
            obs.event('error', 'agent.phpmyadmin_failed')
    db = connect()
    migrate_schema(db)
    migrate_web_sites(db)
    reserve_retained_ids(db)
    if os.geteuid() == 0:
        try:
            fsquota.sync_database(db)
        except Exception as exc:
            traceback.print_exc()
            obs.event('error', 'agent.fsquota_failed', error=str(exc))
    db.execute("UPDATE deployments SET state='queued' WHERE state='running'")
    for row in db.execute(query).fetchall():
        site = descriptor(row)
        pool.site = site['linux_user']
        def update_routes(extra=None, token=None):
            routes(db, extra, token)
        try:
            recovered = siterestore.recover(site, row, update_routes, stop, setup, probe)
            if recovered:
                phase = recovered['phase']
                result = ({'message':'Situs dan MariaDB dipulihkan.'} if phase == 'committed'
                          else {'error':'Restore terputus. Data situs sebelum restore dipertahankan.'})
                db.execute("UPDATE operations SET state=?,result=?,created=unixepoch() WHERE id=? AND state='running'",
                           ('done' if phase == 'committed' else 'error', json.dumps(result), recovered['job']))
                print(f"restore recovered job={recovered['job']} site={row['site']} phase={phase}")
        except Exception as exc:
            traceback.print_exc()
            obs.event('error', 'agent.restore_recovery_failed', site=row['site'], error=str(exc))
        release_routes(site['linux_user'])
    pool.site = None
    db.execute("""UPDATE operations SET state='error',created=unixepoch(),
               result='{"error":"Agen terputus. Periksa keadaan sebelum mencoba lagi."}' WHERE state='running'""")
    webhook.interrupted(db)
    dbmove.recover(db,query,descriptor)
    routes(db)
    downloads.start(dbpath, query, descriptor, siterestore.maintenance)
    github_bridge.start(dbpath, query, descriptor)
    booted, probe_at, give_up = False, 0, time.time() + 180
    control_cleanup = time.time()
    catalog, refreshed = modules.load_catalog(), 0
    # Only this loop decides what starts. Each site runs one task at a time in the pool, so a slow
    # restore or install for one customer no longer blocks the others.
    while True:
        for row in db.execute(query).fetchall():
            name = site_name(row['site'])
            if needs_reconcile(row) and not siterestore.maintenance(name):
                heavy = None if row['stopped'] else 'provision'
                if pool.can(name,heavy):
                    pool.submit(name,heavy,reconcile_task,row['site'],done=release_routes)
        installretry.requeue(db)
        if db.execute("SELECT EXISTS(SELECT 1 FROM stagings WHERE password IS NOT NULL)").fetchone()[0]:
            routes(db)    # a new or rotated staging password: write its htpasswd and reload the routes
        if not booted and time.time() >= probe_at:
            probe_at = time.time() + 5
            if bootcheck.settled() or time.time() >= give_up:
                booted = True
                check = lambda site: bootcheck.drift(site, lambda name: as_user(name, linux.account(name)[0]))
                for site_id, reason in bootcheck.recover(db, query, descriptor, check, siterestore.maintenance):
                    print(f'boot recovery site={site_id} reason={reason}')
        for gone in db.execute("SELECT site FROM deletions WHERE phase IN ('waiting','purging') AND due<=unixepoch()").fetchall():
            name = site_name(gone['site'])
            if not siterestore.maintenance(name) and pool.can(name,'heavy'):
                pool.submit(name,'heavy',purge_task,gone['site'],done=release_routes)
        job = siteops.claim(db, lambda j: pool.can(site_name(j['site']),lane(j['kind'])))
        while job:
            pool.submit(site_name(job['site']),lane(job['kind']),operation_task,job,done=release_routes)
            job = siteops.claim(db, lambda j: pool.can(site_name(j['site']),lane(j['kind'])))
        db.execute("DELETE FROM operations WHERE created<unixepoch()-900 AND state IN ('done','error') AND kind IN ('read','list','write')")
        site = siteops.due(db,query,descriptor,siterestore.maintenance,lambda name: pool.can(name,'heavy'))
        if site:
            pool.submit(site['linux_user'],'heavy',backup_task,site,done=release_routes)
        for pending in db.execute("SELECT owner FROM dbmodes WHERE state='idle' AND (wanted<>actual OR discard=1)").fetchall():
            names = [site_name(r['id']) for r in db.execute('SELECT id FROM sites WHERE owner=?',(pending['owner'],))]
            key = f"dbmove_{pending['owner']}"
            if (not any(siterestore.maintenance(n) for n in names) and pool.can(key,'heavy',also=names)
                    and db.execute("UPDATE dbmodes SET state='running' WHERE owner=? AND state='idle'",(pending['owner'],)).rowcount):
                pool.submit(key,'heavy',dbmove_task,pending['owner'],done=release_routes,also=names)
        wanted = webhook.due(db,query,descriptor,siterestore.maintenance,lambda name: pool.can(name,'heavy'))
        if wanted and webhook.claim(db,wanted[0]):
            pool.submit(wanted[1]['linux_user'],'heavy',webhook_task,wanted[0],wanted[1],done=release_routes)
        try:
            backup_control_task(db)
            if time.time() - control_cleanup > 3600:
                control_cleanup = time.time()
                db.execute("DELETE FROM backup_controls WHERE created<unixepoch()-604800 AND state IN ('done','error')")
                db.execute("DELETE FROM monitor_notify_actions WHERE created<unixepoch()-604800 AND state IN ('done','error')")
            monitor_notify_tasks(db)
        except Exception as exc:
            traceback.print_exc()
            obs.event('error', 'agent.backup_control_failed', error=str(exc))
        try:    # Module Manager: planning, status refresh and approved apply jobs
            module_state = modules.load_state()
            modules.process(db,catalog,module_state,lambda: modules.usage_from_db(db))
            module_actions_task(db)
            module_migrations_task(db)
            if time.time()-refreshed >= 30:
                refreshed = time.time()
                modules.refresh(db,catalog,module_state)
        except Exception as exc:
            traceback.print_exc()
            obs.event('error', 'agent.modules_failed', error=str(exc))
        time.sleep(.2)


if __name__=='__main__':
    try:
        main()
    except BaseException as exc:
        obs.event('fatal', 'agent.stopped', error=str(exc))
        raise
