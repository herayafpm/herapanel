"""Bounded, site-scoped WSL operations for the provisioning agent."""
import json
from datetime import datetime
import fcntl
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import traceback
import time
from contextlib import contextmanager

import obs
import siteid
from sitefiles import require, safe
from database import endpoint
import aliases
import appscan
import bwhistory
import cfdns
import certupload
import cron
import dbextra
import dbusers
import dirprotect
import ipblock
import isolation as linux
import phpconfig
import public_site
import redirects
import routing
import sftpauth
import sitelogs
import fsquota
import sysinfo
import webserver

ROOT = Path('/var/lib/hera-agent')
BACKUPS = Path('/var/backups/hera')
CONFIG = Path('/etc/hera')


def cmd(*argv, timeout=300, **kwargs):
    return subprocess.run(argv, check=True, timeout=timeout, stdout=subprocess.PIPE, **kwargs).stdout


def local(name, kind, data, commit=''):
    source = {'input':data} if isinstance(data,bytes) else {'stdin':data}
    raw = cmd(sys.executable,'-IB',Path(__file__).with_name('sitefiles.py'),name,kind,
              **source,env=dict(os.environ,COMMIT=commit))
    result=json.loads(raw)
    if 'error' in result:
        raise ValueError(result['error'])
    return result


def restic(name,*args,init=False,timeout=300):
    folder = BACKUPS/name
    repo, key = folder/'repo',folder/'key'
    if init:
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        if not key.exists() and not repo.exists():
            with key.open('x') as file:
                file.write(secrets.token_hex(32))
            key.chmod(0o600)
        if not repo.exists():
            cmd('restic','-r',repo,'-p',key,'init')
    return cmd('restic','-r',repo,'-p',key,*args,timeout=timeout,
               env=dict(os.environ,GOMAXPROCS=str(sysinfo.restic_threads()),HOME='/root'))


def prune_local(name, keep, protect=None):
    """Forget oldest local snapshots beyond keep (0 = keep all), keeping protect when supplied."""
    require(isinstance(name, str) and re.fullmatch(r'hp_panel_[1-9][0-9]{0,11}', name) is not None,
            'Identitas situs tidak valid.')
    require(type(keep) is int and 0 <= keep <= 100, 'Retensi backup tidak valid.')
    require(protect is None or (isinstance(protect, str) and re.fullmatch('[a-f0-9]{64}', protect) is not None),
            'Snapshot tidak valid.')
    folder = BACKUPS / name
    if not keep or not (folder / 'repo' / 'config').exists():
        return []
    snapshots = json.loads(restic(name, 'snapshots', '--json', '--tag', name))
    require(isinstance(snapshots, list) and all(isinstance(s, dict) and isinstance(s.get('id'), str)
                                                and re.fullmatch('[a-f0-9]{64}', s['id']) is not None
                                                and isinstance(s.get('time'), str) for s in snapshots),
            'Daftar snapshot tidak valid.')
    snapshots.sort(key=lambda s: (datetime.fromisoformat(s['time'].replace('Z', '+00:00')).timestamp(), s['id']))
    stale = snapshots[:-keep] if len(snapshots) > keep else []
    ids = [s['id'] for s in stale if s['id'] != protect]
    if not ids:
        return []
    restic(name, 'forget', '--prune', *ids, timeout=1800)
    for snap in ids:
        (folder / ('copied-' + snap)).unlink(missing_ok=True)
    return ids


def external(name,snap):
    require(re.fullmatch('[a-f0-9]{64}',snap),'Snapshot tidak valid.')
    folder=BACKUPS/name
    destination=CONFIG/(name+'.repository')
    password=CONFIG/(name+'.password')
    for path in (destination,password):
        require(path.is_file() and path.stat().st_uid==0 and not path.stat().st_mode & 0o077,
                'Tujuan eksternal belum siap.')
    cmd('restic','--repository-file',destination,'-p',password,'copy',
        '--from-repo',folder/'repo','--from-password-file',folder/'key',snap,
        env=dict(os.environ,HOME='/root',GOMAXPROCS=str(sysinfo.restic_threads())))
    (folder/('copied-'+snap)).touch()
    return {'message':'Snapshot disalin ke repositori kedua.'}


def inspect_database(site):
    """Read status for the provisioned site's own schema; never accept a schema from the request."""
    name = site['linux_user']
    require(re.fullmatch(r'hp_panel_[1-9][0-9]{0,11}', name) and site['database'] == name,
            'Identitas database tidak valid.')
    query = f"""SELECT EXISTS(SELECT 1 FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='{name}'),
      (SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA='{name}'),
      (SELECT COALESCE(SUM(DATA_LENGTH + INDEX_LENGTH),0) FROM information_schema.TABLES WHERE TABLE_SCHEMA='{name}');
      SELECT HEX(TABLE_NAME), CASE TABLE_TYPE WHEN 'BASE TABLE' THEN 'table' WHEN 'VIEW' THEN 'view' ELSE 'other' END,
      COALESCE(DATA_LENGTH,0) + COALESCE(INDEX_LENGTH,0) FROM information_schema.TABLES
      WHERE TABLE_SCHEMA='{name}' ORDER BY TABLE_NAME LIMIT 101;"""
    try:
        result = subprocess.run(['mariadb', '--no-defaults', '--socket=' + site.get('dbsock', endpoint),
                                 '-uroot', '--batch', '--skip-column-names'], input=query.encode(),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=10)
        require(len(result.stdout) <= 131072, 'Respons database tidak valid.')
        lines = result.stdout.decode('ascii').splitlines()
        require(lines, 'Respons database tidak valid.')
        parts = lines[0].split('\t')
        require(len(parts) == 3 and all(re.fullmatch(r'[0-9]{1,20}', value) for value in parts),
                'Respons database tidak valid.')
        present, tables, size = map(int, parts)
        require(present in (0, 1) and tables <= 2**53 - 1 and size <= 2**53 - 1 and len(lines) <= 102,
                'Respons database tidak valid.')
        require(present == 1 or (tables == 0 and size == 0 and len(lines) == 1), 'Respons database tidak valid.')
        items = []
        for line in lines[1:101]:
            values = line.split('\t')
            require(len(values) == 3 and re.fullmatch(r'(?:[0-9A-F]{2}){1,256}', values[0]) and
                    values[1] in ('table', 'view', 'other') and re.fullmatch(r'[0-9]{1,20}', values[2]),
                    'Respons database tidak valid.')
            table_name = bytes.fromhex(values[0]).decode('utf-8')
            table_size = int(values[2])
            require(table_size <= 2**53 - 1, 'Respons database tidak valid.')
            items.append(dict(name=table_name, kind=values[1], bytes=table_size))
        return dict(present=bool(present), tables=tables, bytes=size, items=items,
                    truncated=len(lines) > 101 or tables > len(items))
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise ValueError('Database tidak dapat diperiksa. Periksa layanan MariaDB.') from None


def backup(site, *, copy_external=True, timeout=300):
    name=site['linux_user']
    sock=site.get('dbsock',endpoint)
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        dump=Path(tmp)/'database.sql'
        with dump.open('wb') as out:
            subprocess.run(['mariadb-dump','--no-defaults','--socket='+sock,
                            '--single-transaction','--quick','--skip-lock-tables',name],
                           stdout=out,check=True,timeout=timeout)
        extras=[]
        for schema in dbextra.names(name):
            charset,collation=dbextra.encoding(schema,sock)
            extras.append(dict(schema=schema,charset=charset,collation=collation))
            with (Path(tmp)/('extra-'+schema+'.sql')).open('wb') as out:
                subprocess.run(['mariadb-dump','--no-defaults','--socket='+sock,
                                '--single-transaction','--quick','--skip-lock-tables',schema],
                               stdout=out,check=True,timeout=timeout)
        (Path(tmp)/'site.json').write_text(json.dumps(dict(siteid.identity(site),release=active(name),extras=extras)))
        result=restic(name,'backup','--json','--one-file-system','--exclude','.hera-upload-*',
                      '--tag',name,site['volume'],tmp,init=True,timeout=timeout)
        snap=json.loads(result.splitlines()[-1])['snapshot_id']
    message = None
    if copy_external and (CONFIG/(name+'.repository')).exists():
        try:
            external(name,snap)
        except Exception:
            traceback.print_exc()
            message = 'Backup lokal berhasil. Salinan eksternal gagal, coba lagi.'
    try:
        keep = schedule_info(name).get('keep', 0)
        require(type(keep) is int and 0 <= keep <= 100, 'Retensi backup tidak valid.')
        prune_local(name, keep, protect=snap)
    except Exception:
        traceback.print_exc()
        message = (message + ' ' if message else '') + 'Retensi snapshot gagal, coba lagi.'
    return {'snapshot':snap, **({'message':message} if message else {})}


def volume_image(site):
    name=site['linux_user']
    image=ROOT/(name+'.ext4')
    dev=cmd('findmnt','-nr','-o','SOURCE','--mountpoint',site['volume']).decode().strip()
    require(re.fullmatch('/dev/loop[0-9]+',dev) and
            cmd('losetup','-lnO','BACK-FILE',dev).decode().strip()==str(image),'Volume tidak cocok.')
    return image, dev


def grow(db,site,row,job,auth):
    size=job['requested_disk']
    require(type(size)==int and row['disk']<size<=10,'Hanya pembesaran hingga 10 GiB.')
    image,dev=volume_image(site)
    snap=backup(site)
    auth()
    target=size*1024**3
    require(image.stat().st_size<=target,'Pengecilan ditolak.')
    cmd('truncate','-s',str(target),image)
    cmd('losetup','-c',dev)
    cmd('resize2fs',dev)
    fs=os.statvfs(site['volume'])
    require(fs.f_blocks*fs.f_frsize>target*.9,'Periksa kapasitas filesystem.')
    db.execute('UPDATE deployments SET disk=? WHERE site=?',(size,job['site']))
    fsquota.sync_user(site['linux_user'], size*1024**3)
    return dict(snap,size=size)


def active(name):
    path=ROOT/(name+'.release')
    version=path.read_text().strip() if path.exists() else ''
    require(not version or re.fullmatch('[a-f0-9]{40}-[a-f0-9]{10}',version),'Versi tidak valid.')
    return version


def check_volume(site):
    name = site['linux_user']
    require(Path(site['volume']).is_mount() and siteid.same(json.loads((ROOT/(name+'.json')).read_text()), site),
            'Volume atau identitas tidak cocok.')


def git(name, *args):
    repo=Path('/var/lib/hera-git')/name
    require(repo.is_dir(),'Hubungkan mirror Git situs di server terlebih dahulu.')
    return cmd('runuser','-u','hera-git','--','git','--git-dir='+str(repo),*args)


@contextmanager
def git_lock(name):
    with (ROOT/(name+'.gitlock')).open('ab') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def publish(site,kind,args,reload,auth):
    with git_lock(site['linux_user']):
        return _publish(site,kind,args,reload,auth)


def _publish(site,kind,args,reload,auth):
    name=site['linux_user']
    current=active(name)
    history=ROOT/(name+'.previous')
    pointer=ROOT/(name+'.release')
    if kind=='rollback':
        require(history.exists(),'Tidak ada versi sebelumnya.')
        new=history.read_text().strip()
    else:
        branch=args.get('branch','main')
        require(re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9._/-]{0,90}',branch) and '..' not in branch,'Cabang tidak valid.')
        if (CONFIG/(name+'.fetch')).is_file():
            git(name,'-c','protocol.allow=never','-c','protocol.https.allow=always',
                'fetch','--no-tags','origin','refs/heads/'+branch+':refs/heads/'+branch)
        commit=git(name,'rev-parse','--verify','refs/heads/'+branch+'^{commit}').decode().strip()
        require(re.fullmatch('[0-9a-f]{40}',commit),'Commit tidak valid.')
        if kind=='git':
            return dict(commit=commit)
        if kind=='promote':
            # The commit that is live on staging, which must already be part of the production branch.
            wanted=args.get('commit')
            require(isinstance(wanted,str) and re.fullmatch('[0-9a-f]{40}',wanted),'Commit tidak valid.')
            try:
                git(name,'merge-base','--is-ancestor',wanted,commit)
            except subprocess.CalledProcessError:
                raise ValueError('Commit staging belum ada di cabang produksi. Gabungkan dulu.')
            commit=wanted
        else:
            require(commit==args.get('commit'),'Cabang berubah. Tinjau ulang.')
        if current.startswith(commit+'-'):
            return dict(release=current)
        with tempfile.TemporaryFile() as f:
            subprocess.run(['runuser','-u','hera-git','--','prlimit','--fsize=268435456','--',
                'git','--git-dir=/var/lib/hera-git/'+name,'archive','--format=tar',commit],
                stdout=f,timeout=90,check=True)
            f.seek(0)
            new=local(name,'release',f,commit)['release']
    auth()
    pointer.write_text(new)
    try:
        reload(site)
        auth()
    except Exception:
        pointer.write_text(current)
        reload(site)
        raise
    history.write_text(current)
    return dict(release=new)


def promote(db,job,query,descriptor,data,site,reload,auth):
    """Publish the commit that is live on this site's staging site. Nothing is copied between volumes:
    production builds it from its own Git mirror, so it must be reachable from the production branch."""
    link=db.execute("SELECT site FROM stagings WHERE production=?",(job['site'],)).fetchone()
    require(link,'Situs ini tidak punya staging.')
    row=db.execute(query+' WHERE d.site=?',(link['site'],)).fetchone()
    require(row and row['state']=='ready','Staging belum siap.')
    release=active(descriptor(row)['linux_user'])
    require(release,'Staging belum punya rilis dari Git.')
    return publish(site,'promote',{'branch':data.get('branch','main'),'commit':release[:40]},reload,auth)


def staging_info(db,job,query,descriptor):
    link=db.execute("SELECT st.site,s.domain FROM stagings st JOIN sites s ON s.id=st.site WHERE st.production=?",(job['site'],)).fetchone()
    if not link:
        return None
    row=db.execute(query+' WHERE d.site=?',(link['site'],)).fetchone()
    return dict(site=link['site'],domain=link['domain'],release=active(descriptor(row)['linux_user']) if row else '')


def snapshot_page(name, offset):
    """Return a bounded page of local snapshots, newest entries first."""
    require(type(offset) is int and 0 <= offset <= 2**31 - 1 and offset % 20 == 0, 'Halaman snapshot tidak valid.')
    snapshots = []
    if (BACKUPS/name/'repo/config').exists():
        snapshots = json.loads(restic(name, 'snapshots', '--json', '--tag', name))
        snapshots.sort(key=lambda s: (datetime.fromisoformat(s['time'].replace('Z', '+00:00')).timestamp(), s['id']))
    total = len(snapshots)
    offset = min(offset, max(0, (total - 1) // 20 * 20))
    end = total - offset
    page = snapshots[max(0, end - 20):end][::-1]
    return dict(snapshots=[dict(id=s['id'], time=s['time'], copied=(BACKUPS/name/('copied-'+s['id'])).exists()) for s in page],
                snapshot_total=total, snapshot_offset=offset)


def perform(db,job,query,descriptor,reload,restore_full):
    def auth():
        row=db.execute(query+""" WHERE d.site=? AND d.generation=? AND d.state='ready'
         AND EXISTS(SELECT 1 FROM actors a JOIN sessions se ON a.id=se.user_id
         WHERE a.id=? AND se.digest=? AND se.expires>unixepoch()
         AND (a.role='admin' OR (?=1 AND a.role IN ('customer','reseller') AND s.owner=a.id)))""",
         (job['site'],job['generation'],job['actor'],job['session'],
          job['kind'] in ('database_inspect', 'db_users', 'db_user_save', 'db_user_delete', 'db_extras', 'db_extra_create', 'db_extra_delete', 'bandwidth', 'cert_upload',
                          'sftp_accounts', 'sftp_save', 'sftp_delete', 'sftp_key_add', 'sftp_key_delete', 'aliases', 'routing', 'app_scan'))).fetchone()
        require(row and not row['stopped'],'Akses tidak lagi aktif.')
        return row
    row=auth()
    site=descriptor(row)
    name=site['linux_user']
    import siterestore
    require(not siterestore.maintenance(name), 'Situs ditahan sampai pemulihan selesai. Periksa jurnal hera-agent.')
    check_volume(site)
    kind=job['kind']
    data=json.loads(job['payload'])
    if kind=='info':
        page=snapshot_page(name, data.get('snapshot_offset', 0))
        return dict(**page,external=(CONFIG/(name+'.repository')).exists(), release=active(name),rollback=(ROOT/(name+'.previous')).exists(),
                    schedule=schedule_info(name),public=public_site.status(site),git=(Path('/var/lib/hera-git')/name).is_dir(),
                    git_fetch=(CONFIG/(name+'.fetch')).is_file(),
                    staging=staging_info(db,job,query,descriptor), redirects=redirects.load(name),
                    cron=cron.load(name), protect=dirprotect.public(dirprotect.load(name)),
                    ips=ipblock.load(name), php=phpconfig.load(name, site.get('php_version', '8.3')),
                    php_versions=list(phpconfig.enabled_versions(db)),
                    aliases=aliases.load(name, site['domain']),
                    routing=routing.load(name))
    if kind=='app_scan':
        require(data == {}, appscan.ERROR_SCAN)
        return appscan.scan(site)
    if kind=='routing':
        return save_routing(site, data, reload)
    if kind=='database_inspect':
        require(data == {}, 'Parameter pemeriksaan database tidak valid.')
        return inspect_database(site)
    if kind=='db_users':
        require(data == {}, 'Permintaan pengguna database tidak valid.')
        return {'users': dbusers.list_users(site)}
    if kind=='db_user_save':
        return {'users': dbusers.save(site, data), 'message': 'Pengguna database tersimpan.'}
    if kind=='db_user_delete':
        return {'users': dbusers.delete(site, data), 'message': 'Pengguna database dihapus.'}
    if kind=='db_extras':
        require(data == {}, dbextra.ERROR_REQUEST)
        return {'databases': dbextra.list_databases(site)}
    if kind=='db_extra_create':
        return {'databases': dbextra.create(site, data), 'message': 'Database tambahan dibuat.'}
    if kind=='db_extra_delete':
        return {'databases': dbextra.delete(site, data), 'message': 'Database tambahan dihapus.'}
    if kind in ('list','read','write','mkdir','file_search','disk_usage','file_copy','file_move','file_chmod','file_zip','file_unzip','file_trash','trash_list','trash_restore','trash_delete','upload_start','upload_chunk','upload_finish','upload_cancel'):
        return local(name,kind,job['payload'].encode())
    if kind=='schedule':
        require(isinstance(data,dict) and set(data) and set(data) <= {'hours','keep'}, 'Jadwal backup tidak valid.')
        settings=schedule_info(name)
        if 'hours' in data:
            hours=data['hours']
            require(type(hours)==int and hours in (0,1,6,12,24,168),'Interval tidak valid.')
            settings.update(hours=hours,next=int(time.time())+hours*3600 if hours else 0)
        if 'keep' in data:
            keep=data['keep']
            require(type(keep)==int and (keep==0 or 1<=keep<=100),'Retensi backup tidak valid.')
            settings['keep']=keep
        save_schedule(name,settings)
        return {'message':'Jadwal backup tersimpan.'}
    if kind=='prune_snapshots':
        require(data == {}, 'Permintaan retensi backup tidak valid.')
        keep=schedule_info(name).get('keep',0)
        require(type(keep)==int and keep>0, 'Retensi backup belum diatur.')
        removed=prune_local(name, keep)
        return {'removed':len(removed), 'message':'Snapshot lama dihapus.' if removed else 'Tidak ada snapshot lama yang perlu dihapus.'}
    if kind=='backup':
        return backup(site)
    if kind=='copy':
        return external(name,data['snapshot'])
    if kind=='restore_file':
        snap,path=data.get('snapshot'),data.get('path')
        require(isinstance(snap,str) and re.fullmatch('[a-f0-9]{64}',snap),'Snapshot tidak valid.')
        require(str(safe(path, check_links=False))!='.','Pilih satu berkas.')
        # Dump streams through a temporary file so a failed Restic read cannot publish a partial file.
        folder=BACKUPS/name
        with tempfile.TemporaryFile(dir=ROOT) as staged:
            subprocess.run(['restic','-r',folder/'repo','-p',folder/'key','dump',snap,
                            site['volume']+'/'+path],stdout=staged,check=True,timeout=300)
            staged.seek(0)
            auth()
            raw=cmd(sys.executable,'-IB',Path(__file__).with_name('sitefiles.py'),name,kind,
                    stdin=staged,env=dict(os.environ,HERA_PATH=path))
        result=json.loads(raw)
        if 'error' in result:
            raise ValueError(result['error'])
        return result
    if kind=='restore':
        snap=data['snapshot']
        require(re.fullmatch('[a-f0-9]{64}',snap),'Snapshot tidak valid.')
        target=Path(tempfile.mkdtemp(dir=BACKUPS/name,prefix='restore-'))
        restic(name,'restore',snap,'--verify','--target',target)
        return dict(restored=target.name)
    if kind=='restore_full':
        print(f"restore start job={job['id']} actor={job['actor']} site={job['site']} snapshot={data['snapshot']}")
        return restore_full(site, row, job, data, auth)
    if kind=='resize':
        return grow(db,site,row,job,auth)
    if kind=='redirect':
        return save_redirects(site,data,reload)
    if kind=='cron':
        require(isinstance(data, dict) and set(data) == {'jobs'}, 'Permintaan cron tidak valid.')
        jobs = cron.save(name, data['jobs'])
        return {'jobs': jobs, 'message': 'Jadwal cron tersimpan.'}
    if kind=='protect':
        return save_protect(site,data,reload)
    if kind=='ip_block':
        return save_ip_block(site,data,reload)
    if kind=='aliases':
        require(not site.get('staging'), aliases.ERROR_STAGING)
        require(isinstance(data, dict) and set(data) == {'aliases'}, aliases.ERROR_REQUEST)
        name = site['linux_user']
        previous = aliases.load(name, site['domain'])
        values = aliases.save(name, site['domain'], data['aliases'])
        try:
            reload(site)
        except Exception:
            aliases.save(name, site['domain'], previous)
            raise
        return {'aliases': values, 'message': 'Alias domain tersimpan.'}
    if kind=='logs':
        require(isinstance(data, dict) and set(data) == {'log'}, 'Permintaan log tidak valid.')
        return sitelogs.read(site, data['log'])
    if kind=='php_config':
        return save_php_config(site, row, data, reload, db, job['site'])
    if kind=='bandwidth':
        require(data == {}, 'Permintaan bandwidth tidak valid.')
        return dict(**sitelogs.summary(site['linux_user']), history=bwhistory.record(site['linux_user']))
    if kind=='cert_upload':
        return save_certificate(site, data, reload)
    if kind=='sftp_accounts':
        require(data == {}, 'Permintaan akun SFTP tidak valid.')
        return {'accounts': sftpauth.list_accounts(site['linux_user']), 'host_key': sftpauth.host_key_info()}
    if kind=='sftp_save':
        return {'accounts': sftpauth.save(site['linux_user'], data), 'host_key': sftpauth.host_key_info(), 'message': 'Akun SFTP tersimpan.'}
    if kind=='sftp_delete':
        return {'accounts': sftpauth.delete(site['linux_user'], data), 'host_key': sftpauth.host_key_info(), 'message': 'Akun SFTP dihapus.'}
    if kind=='sftp_key_add':
        return {'accounts': sftpauth.add_key(site['linux_user'], data), 'host_key': sftpauth.host_key_info(), 'message': 'Kunci SSH ditambahkan.'}
    if kind=='sftp_key_delete':
        return {'accounts': sftpauth.delete_key(site['linux_user'], data), 'host_key': sftpauth.host_key_info(), 'message': 'Kunci SSH dihapus.'}
    if kind=='sftp_host_rotate':
        key = sftpauth.rotate_host_key(data)
        return {'accounts': sftpauth.list_accounts(site['linux_user']), 'host_key': key, 'message': 'Kunci host SFTP dirotasi.'}
    if kind in ('git','publish','rollback'):
        return publish(site,kind,data,reload,auth)
    if kind=='promote':
        return promote(db,job,query,descriptor,data,site,reload,auth)
    if kind in ('dns','https'):
        return public_site.apply(site,kind,reload,auth)
    if kind=='dns_setup':
        return cfdns.setup(site,data,public_site.profile)
    if kind=='dns_disconnect':
        return cfdns.disconnect(site)
    if kind=='dns_list':
        return cfdns.listing(site,public_site.profile)
    if kind=='dns_change':
        return cfdns.change(site,data,public_site.profile,auth)
    raise ValueError('Operasi tidak tersedia.')


def save_certificate(site, data, reload):
    try:
        site_aliases = aliases.load(site['linux_user'], site['domain'])
    except (OSError, ValueError):
        site_aliases = []
    certificate, private_key = certupload.validate(data, site['domain'], ROOT, site_aliases)
    target = public_site.certificate(site)
    backup = {}
    for name in ('fullchain.pem', 'privkey.pem'):
        path = target / name
        backup[name] = path.read_bytes() if path.is_file() and not path.is_symlink() else None
    with tempfile.TemporaryDirectory(dir=ROOT, prefix='cert-install-') as tmp:
        folder = Path(tmp)
        (folder / 'fullchain.pem').write_bytes(certificate)
        (folder / 'privkey.pem').write_bytes(private_key)
        public_site.install(site, folder)
    try:
        reload(site)
    except Exception:
        if all(value is not None for value in backup.values()):
            with tempfile.TemporaryDirectory(dir=ROOT, prefix='cert-restore-') as tmp:
                folder = Path(tmp)
                for name, value in backup.items():
                    (folder / name).write_bytes(value)
                public_site.install(site, folder)
        else:
            for name in backup:
                (target / name).unlink(missing_ok=True)
        try:
            reload(site)
        except Exception:
            traceback.print_exc()
        raise
    return {'message': 'Sertifikat manual terpasang.'}


def save_php_config(site, row, data, reload, db=None, site_id=None):
    name = site['linux_user']
    settings = phpconfig.validate(data)
    if db is not None:
        require(phpconfig.version_enabled(db, settings['version']), 'Versi PHP sedang dinonaktifkan.')
    previous = phpconfig.load(name, site.get('php_version', '8.3'))
    root = linux.base / 'php' / name
    limits = f"CPUQuota={row['cpu']}%\nMemoryMax={row['ram']}M\nTasksMax={row['tasks']}"

    def prepare(config):
        import web
        web.prepare_root(linux.base, site, [], config)

    def runtime(config):
        if site['backend'] == 'systemd':
            linux.native(site, root, limits, config['version'])
        elif site['backend'] == 'podman-rootless':
            uid, _ = linux.account(name)
            cache = ROOT / (name + '.v1.image')
            old_image = cache.read_text() if cache.is_file() else None
            linux.container(site, root, limits, uid, None, config['version'])
            new_image = linux.output(*linux.as_user(name, uid), 'podman', 'inspect',
                                     '--format', '{{.Image}}', name)
            cache.write_text(new_image)
            if old_image and old_image != new_image:
                subprocess.run([*linux.as_user(name, uid), 'podman', 'rmi', old_image],
                               check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            raise ValueError('Backend situs tidak dikenal.')

    phpconfig.save(name, settings)
    try:
        prepare(settings)
        runtime(settings)
    except Exception:
        phpconfig.save(name, previous)
        try:
            prepare(previous)
            runtime(previous)
        except Exception:
            traceback.print_exc()
        raise
    if db is not None and site_id is not None:
        db.execute('UPDATE deployments SET php_version=? WHERE site=?', (settings['version'], site_id))
    reload(site)
    return {'php': settings, 'message': 'Konfigurasi PHP tersimpan.'}


def save_protect(site, data, reload):
    require(not site.get('staging'), 'Perlindungan folder belum didukung pada situs staging.')
    name = site['linux_user']
    previous = dirprotect.load(name)
    config = dirprotect.build(data, previous)
    dirprotect.save(name, config)
    try:
        reload(site)
    except Exception:
        dirprotect.save(name, previous)
        raise
    return {'protect': dirprotect.public(config), 'message': 'Perlindungan folder tersimpan.'}


def save_ip_block(site, data, reload):
    require(isinstance(data, dict) and set(data) == {'ips'}, 'Permintaan pemblokiran IP tidak valid.')
    name = site['linux_user']
    previous = ipblock.load(name)
    entries = ipblock.validate(data['ips'])
    ipblock.save(name, entries)
    try:
        reload(site)
    except Exception:
        ipblock.save(name, previous)
        raise
    return {'ips': entries, 'message': 'Aturan alamat IP tersimpan.'}


def save_redirects(site, data, reload):
    require(isinstance(data, dict) and set(data) == {'rules'}, 'Permintaan pengalihan tidak valid.')
    name = site['linux_user']
    rules = redirects.validate(data['rules'])
    previous = redirects.load(name)
    redirects.save(name, rules)
    try:
        reload(site)
    except Exception:
        redirects.save(name, previous)
        raise
    return {'rules': rules, 'message': 'Aturan pengalihan tersimpan.'}


def save_routing(site, data, reload):
    require(isinstance(data, dict) and set(data) == {'fallback'}, 'Permintaan fallback routing tidak valid.')
    name = site['linux_user']
    previous = routing.load(name)
    value = routing.save(name, data['fallback'])
    try:
        reload(site)
    except Exception:
        routing.save(name, previous)
        raise
    return {'routing': value, 'message': 'Fallback routing tersimpan.'}


def schedule_info(name):
    path=ROOT/(name+'.schedule')
    settings={'hours':0,'next':0,'keep':0}
    if path.exists():
        loaded=json.loads(path.read_text())
        require(isinstance(loaded,dict),'Jadwal backup tidak valid.')
        settings.update(loaded)
    return settings


def save_schedule(name, settings):
    path=ROOT/(name+'.schedule')
    temp=path.with_suffix('.schedule.tmp')
    temp.write_text(json.dumps(settings))
    temp.replace(path)


def due(db,query,descriptor,maintenance,accept=lambda name: True):
    """First site whose scheduled backup is due and which accept() allows to start now."""
    for row in db.execute(query+" WHERE d.state='ready'").fetchall():
        if row['stopped']:
            continue
        site=descriptor(row)
        name=site['linux_user']
        if maintenance(name) or not accept(name):
            continue
        settings=schedule_info(name)
        if not settings['hours'] or settings['next']>time.time():
            continue
        if db.execute("SELECT 1 FROM operations WHERE site=? AND state IN ('queued','running')",(row['site'],)).fetchone():
            continue
        return site


def run_scheduled(site):
    name=site['linux_user']
    settings=schedule_info(name)
    try:
        result=backup(site)
        settings.update(last=int(time.time()), snapshot=result['snapshot'],
                        status=result.get('message','Backup lokal berhasil.'))
        settings['next']=int(time.time())+settings['hours']*3600
    except Exception:
        traceback.print_exc()
        obs.event('error', 'agent.backup_failed', site=name)
        settings.update(status='Backup gagal. Dicoba lagi dalam 15 menit.',next=int(time.time())+900)
    save_schedule(name,settings)


def scheduled(db,query,descriptor,maintenance):
    site=due(db,query,descriptor,maintenance)
    if site:
        run_scheduled(site)


def claim(db,accept=lambda job: True):
    """Mark the oldest queued job that accept() allows as running and return it."""
    for job in db.execute("SELECT * FROM operations WHERE state='queued' ORDER BY id LIMIT 64").fetchall():
        if not accept(job):
            continue
        claimed = db.execute("UPDATE operations SET state='running',payload='{}' WHERE id=? AND state='queued'",(job['id'],))
        if claimed.rowcount:
            return job


def execute(db,job,query,descriptor,reload,restore_full):
    try:
        result=perform(db,job,query,descriptor,reload,restore_full)
        state='done'
    except Exception as exc:
        traceback.print_exc()
        obs.event('error', 'agent.operation_failed', job=job['id'], site=job['site'],
                  kind=job['kind'], error=str(exc)[:180] if type(exc) == ValueError else type(exc).__name__)
        result={'error':str(exc)[:180] if type(exc)==ValueError else 'Gagal. Periksa jurnal hera-agent.'}
        state='error'
    db.execute("""UPDATE operations SET state=?,result=?,
               created=CASE WHEN kind='restore_full' THEN unixepoch() ELSE created END
               WHERE id=?""",(state,json.dumps(result),job['id']))
    if job['kind']=='restore_full':
        print(f"restore result job={job['id']} actor={job['actor']} site={job['site']} state={state} {json.dumps(result)}")


def process(db,query,descriptor,reload,restore_full):
    job=claim(db)
    if job:
        execute(db,job,query,descriptor,reload,restore_full)
