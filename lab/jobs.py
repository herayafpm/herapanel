"""One-shot site jobs. Run as root after deploying the lab."""
from pathlib import Path
import argparse, json, pwd, subprocess, secrets, time
from isolation import names, base
from verify import as_user, output, require
from transfer import transfer

def command(site, task, timer=False):
    name = site['linux_user']
    uid = pwd.getpwnam(name).pw_uid
    native = site['backend'] == 'systemd'
    env = ['SITE='+site['site'], 'HERA_DB='+name, 'HERA_PEERS='+','.join(n for n in names if n!=name),
           'HOME=/tmp', 'COMPOSER_DISABLE_NETWORK=1','COMPOSER_ROOT_VERSION=1.0.0']
    cli = ['/usr/bin/php8.3','-c','/etc/php.ini','/task.php',task]
    mounts = ['/usr/bin/php8.3','/run/hera-db:/run/db',str(Path(__file__).with_name('task.php').resolve())+':/task.php']
    if task=='composer':
        mounts += ['/usr/bin/composer','/usr/share/php','/etc/ssl/certs/ca-certificates.crt','/usr/lib/php/20230831/intl.so:/intl.so']
        mounts += [str(f) for f in Path('/lib/x86_64-linux-gnu').glob('libicu*.so.74')]
        cli[1:1] = ['-d','extension=/intl.so']
    run = ['systemd-run','--quiet','--wait','--collect']
    if timer:
        run.remove('--wait')
        env.append('MARKER='+timer)
        run += ['--on-active=1s','--timer-property=AccuracySec=100ms']
    else:
        run += ['--pipe']
    if native:
        props = ['RootDirectory='+str(base/'php'/name),'User='+name,'Group='+name,
                 'Slice=hera_'+name+'.slice','PrivateNetwork=yes','PrivateTmp=yes','PrivateDevices=yes',
                 'ProtectSystem=strict','ProtectProc=invisible','MountAPIVFS=yes','NoNewPrivileges=yes',
                 'CapabilityBoundingSet=','RestrictNamespaces=yes','RestrictAddressFamilies=AF_UNIX',
                 'SystemCallFilter=@system-service','BindPaths='+site['volume']+':/data','ReadWritePaths=/data']
        props += ['BindReadOnlyPaths='+m for m in mounts]
        return run + ['--property='+p for p in props]+['--setenv='+e for e in env]+cli
    user = as_user(name,uid)
    image = output(*user,'podman','inspect','--format','{{.Image}}',name)
    pod = ['podman','run','--rm','--pull=never','--read-only','--network=none','--userns=keep-id',
           '--user',str(uid),'--cap-drop=all','--security-opt=no-new-privileges','-v',site['volume']+':/data:rw']
    if task == 'steady':
        pod.append('-i')
    pod += ['--volume='+(m if ':' in m else m+':'+m)+':ro' for m in mounts]+['--env='+e for e in env]
    return user+run+['--user']+pod+[image]+cli


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('hera')
    parser.add_argument('mode', choices=['native', 'container', 'hybrid'])
    parser.add_argument('tasks', nargs='+', choices=['worker', 'composer', 'cron', 'sftp'])
    args = parser.parse_args()
    sites = json.loads(output(args.hera, 'matrix', 'examples/lab.json'))[args.mode]['sites']
    require([s['linux_user'] for s in sites]==names,'Invalid lab')
    for site in sites:
        for task in args.tasks:
            if task=="sftp":
                transfer(site, sites)
                print("PASS",site["site"],task,flush=True)
                continue
            if task in ('worker','composer') and site['site']!='laravel':
                continue
            marker = '.scheduled-'+secrets.token_hex(8) if task=='cron' else None
            cmd=command(site,task,marker)
            result=subprocess.run(cmd,stdout=subprocess.PIPE,text=True,timeout=60,check=True)
            if marker:
                path=Path(site['volume'])/marker
                for _ in range(100):
                    if path.is_file() and path.stat().st_size:
                        break
                    time.sleep(.2)
                require(path.is_file() and not path.is_symlink() and path.stat().st_uid==pwd.getpwnam(site['linux_user']).pw_uid,'Timer failed')
                path.unlink()
            if task=='composer':
                require('is valid' in result.stdout,'Composer failure')
            print('PASS',site['site'],task,flush=True)
