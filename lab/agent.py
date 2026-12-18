"""WSL pilot agent. Install a root-owned copy, never run from a site volume."""
import json
import os
import re
import sqlite3
import subprocess
import time
import traceback
from http.client import HTTPConnection
from pathlib import Path

import siteops
import apps
import database
import downloads
import isolation as linux
import siterestore
import web
from verify import as_user, output

dbpath = '/var/lib/hera-panel/data/hera.db'
state = Path('/var/lib/hera-agent')
base = linux.base
units = linux.units
query = """SELECT d.*,s.domain,s.app,s.mode,(p.site IS NOT NULL OR m.blocked) AS stopped
FROM deployments d JOIN sites s ON s.id=d.site JOIN members m ON m.id=s.owner
LEFT JOIN paused p ON p.site=s.id"""
run = linux.run


def descriptor(row):
    sid = row['site']
    if type(sid) is not int or not 0 < sid < 10**12:
        raise ValueError('Invalid ID')
    domain = row['domain']
    if len(domain)>253 or '.' not in domain or not all(
        re.fullmatch('[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label) for label in domain.split('.')):
        raise ValueError('Invalid domain')
    if row['mode'] not in ('Native','Container') or row['app'] not in ('PHP','WordPress','Laravel'):
        raise ValueError('Invalid runtime')
    for key, low, high in [('cpu',10,200),('ram',256,2048),('tasks',32,512),('disk',1,10)]:
        if type(row[key]) is not int or not low <= row[key] <= high:
            raise ValueError('Invalid quota')
    name = f'hp_panel_{sid}'
    return dict(linux_user=name, site=domain, domain=domain, database=name, app=row['app'],
                backend='systemd' if row['mode']=='Native' else 'podman-rootless',
                socket=f'/run/hera/{name}/php.sock', volume=f'/srv/hera/sites/{name}')


def volume(site, size, uid, gid):
    name = site['linux_user']
    path = Path(site['volume'])
    image = state/(name+'.ext4')
    if path.resolve()!=path:
        raise ValueError('Unexpected volume path')
    if not image.exists():
        if path.exists():
            raise ValueError('Existing volume')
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
    uid,gid = linux.account(name)
    volume(site,row['disk'],uid,gid)
    web.sockets([site],name)
    marker = state/(name+'.json')
    if not marker.exists():
        database.grant_sites([name])
        if site['app']!='PHP':
            apps.install(name,site['app'],site['domain'])
        marker.write_text(json.dumps(site))
    if json.loads(marker.read_text())!=site:
        raise RuntimeError('Identity mismatch')
    version = state/(name+'.v1')
    if not version.exists():
        web.prepare_root(base,site,[])
        version.touch()
    limits = f"CPUQuota={row['cpu']}%\nMemoryMax={row['ram']}M\nTasksMax={row['tasks']}"
    root = base/'php'/name
    if site['backend']=='systemd':
        linux.native(site,root,limits)
        group = f'hera_{name}.slice'
    else:
        user = as_user(name,uid)
        cached = state/(name+'.v1.image')
        image = cached.read_text() if cached.exists() else None
        linux.container(site,root,limits,uid,image)
        cached.write_text(output(*user,'podman','inspect','--format','{{.Image}}',name))
        group = f'user-{uid}.slice'
    group_path = Path('/sys/fs/cgroup')/('user.slice' if group.startswith('user-') else '')/group
    quota,period = map(int,(group_path/'cpu.max').read_text().split())
    if (quota*100 != period*row['cpu'] or int((group_path/'memory.max').read_text())!=row['ram']*1048576
            or int((group_path/'pids.max').read_text())!=row['tasks']):
        raise RuntimeError('Kernel rejected limits')


def stop(site):
    name = site['linux_user']
    if not (state/(name+'.json')).exists():
        return
    unit = 'hera-'+name+'.service'
    if site['backend']=='systemd':
        run('systemctl','disable','--now',unit)
    else:
        uid,_ = linux.account(name)
        user = as_user(name,uid)
        path = Path('/etc/containers/systemd/users')/str(uid)/('hera-'+name+'.container')
        if path.exists():
            run(*user,'systemctl','--user','stop',unit)
            path.unlink()
            run(*user,'systemctl','--user','daemon-reload')


def routes(db,extra=None,token=None):
    active = [descriptor(r) for r in db.execute(query) if r['state']=='ready' and not r['stopped']]
    active = [site for site in active if not siterestore.maintenance(site['linux_user'])]
    if extra:
        active.append(extra)
    # Separate configuration, port and PID from the benchmark frontend.
    web.nginx(base,units,active,panel=True,private=(extra['linux_user'],token) if token else None)


def probe(site,token=None):
    for _ in range(20):
        conn = HTTPConnection('127.0.0.1',18788,timeout=6)
        try:
            headers = {'Host':site['domain']+':18788'}
            if token:
                headers['X-Hera-Restore'] = token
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
    except Exception:
        traceback.print_exc()
        update('failed','Periksa jurnal hera-agent dan coba lagi.')
        routes(db)
        stop(site)


def main():
    state.mkdir(mode=0o700,exist_ok=True)
    db = sqlite3.connect(dbpath,timeout=10,isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA trusted_schema=OFF')
    db.execute('PRAGMA foreign_keys=ON')
    db.execute("UPDATE deployments SET state='queued' WHERE state='running'")
    def update_routes(extra=None, token=None):
        routes(db, extra, token)
    for row in db.execute(query).fetchall():
        site = descriptor(row)
        try:
            recovered = siterestore.recover(site, row, update_routes, stop, setup, probe)
            if recovered:
                phase = recovered['phase']
                result = ({'message':'Situs dan MariaDB dipulihkan.'} if phase == 'committed'
                          else {'error':'Restore terputus. Data situs sebelum restore dipertahankan.'})
                db.execute("UPDATE operations SET state=?,result=?,created=unixepoch() WHERE id=? AND state='running'",
                           ('done' if phase == 'committed' else 'error', json.dumps(result), recovered['job']))
                print(f"restore recovered job={recovered['job']} site={row['site']} phase={phase}")
        except Exception:
            traceback.print_exc()
    db.execute("""UPDATE operations SET state='error',created=unixepoch(),
               result='{"error":"Agen terputus. Periksa keadaan sebelum mencoba lagi."}' WHERE state='running'""")
    downloads.start(dbpath, query, descriptor, siterestore.maintenance)
    def restore(site, row, job, data, auth):
        def current():
            return db.execute(query+' WHERE d.site=?', (row['site'],)).fetchone()
        return siterestore.restore(site, current, job, data, auth, update_routes, stop, setup, probe)
    def reload(site):
        routes(db)
        time.sleep(.5)
        probe(site)
    while True:
        for row in db.execute(query).fetchall():
            # Re-read after a potentially slow import for another tenant.
            row = db.execute(query+' WHERE d.site=?',(row['site'],)).fetchone()
            if not row:
                continue
            if siterestore.maintenance(f"hp_panel_{row['site']}"):
                continue
            if row['state']=='queued' or (row['state'] in ('ready','stopped') and
                                          bool(row['stopped'])!=(row['state']=='stopped')):
                reconcile(db,row)
        siteops.process(db,query,descriptor,reload,restore)
        db.execute("DELETE FROM operations WHERE created<unixepoch()-900 AND state IN ('done','error') AND kind IN ('read','list','write')")
        siteops.scheduled(db,query,descriptor,siterestore.maintenance)
        time.sleep(.2)


if __name__=='__main__':
    main()
