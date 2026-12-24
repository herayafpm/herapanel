"""Run only in a dedicated Ubuntu 24.04 lab as root."""
from database import endpoint, provision
import json
import os
import pwd
import subprocess
import sys
from pathlib import Path

from web import prepare_root, sockets, nginx, account_lock, FPM_BINARIES
from verify import as_user, output, verify

base = Path('/var/lib/hera-lab')
units = Path('/etc/systemd/system')
names = ['hp_aksara_wpa', 'hp_aksara_laravel', 'hp_selaras_wpb']


def run(*args, **opts):
    return subprocess.run(args, check=True, **opts)


def write(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body + '\n')


def account(name):
    home = base / 'homes' / name
    with account_lock:
        try:
            user = pwd.getpwnam(name)
        except KeyError:
            run('useradd', '-U', '-m', '-d', home, '-s', '/usr/sbin/nologin', name)
            user = pwd.getpwnam(name)
    if user.pw_dir != str(home) or user.pw_uid < 1000:
        raise RuntimeError('Unexpected account ' + name)
    return user.pw_uid, user.pw_gid


def native(site, root, limits, version='8.3'):
    name = site['linux_user']
    unit = f'hera-{name}.service'
    fpm_bin = FPM_BINARIES[version]
    write(units / f'hera_{name}.slice', '[Slice]\n' + limits)
    write(units / unit, f"""[Unit]
Description=Hera lab {name}
[Service]
Slice=hera_{name}.slice
User={name}
Group={name}
RootDirectory={root}
MountAPIVFS=yes
BindPaths={site['volume']}:/data
BindPaths={Path(site['socket']).parent}:/run/fpm
BindReadOnlyPaths={Path(site.get('dbsock', endpoint)).parent}:/run/db
ReadWritePaths=/data /run/fpm
ProtectSystem=strict
ProtectHome=yes
ProtectProc=invisible
PrivateTmp=yes
PrivateDevices=yes
PrivateNetwork=yes
NoNewPrivileges=yes
CapabilityBoundingSet=
RestrictNamespaces=yes
RestrictAddressFamilies=AF_UNIX
SystemCallFilter=@system-service
UMask=0077
{limits}
ExecStart={fpm_bin} -c /etc/php.ini -F -y /etc/fpm.conf
Restart=on-failure
[Install]
WantedBy=multi-user.target""")
    run('systemctl', 'daemon-reload')
    run('systemctl', 'enable', unit)
    run('systemctl', 'restart', unit)


def container(site, root, limits, uid, image=None, version='8.3'):
    name = site['linux_user']
    user = as_user(name, uid)
    write(units / f'user-{uid}.slice.d/hera.conf', '[Slice]\n' + limits)
    run('systemctl', 'daemon-reload')
    run('loginctl', 'enable-linger', name)
    run('systemctl', 'start', f'user@{uid}.service')
    if not image:
        archive = subprocess.check_output(['tar', '--mtime=@0', '--sort=name', '-C', root, '-cf', '-', '.'])
        image = run(*user, 'podman', 'import', '-', 'localhost/hera-lab:php',
                    input=archive, stdout=subprocess.PIPE).stdout.decode().strip()
    unit = 'hera-' + name
    write(Path('/etc/containers/systemd/users') / str(uid) / (unit + '.container'), f"""[Container]
Image={image}
ContainerName={name}
UserNS=keep-id
User={uid}:{pwd.getpwnam(name).pw_gid}
Network=none
ReadOnly=true
DropCapability=all
NoNewPrivileges=true
Volume={site['volume']}:/data:rw
Volume={Path(site['socket']).parent}:/run/fpm:rw
Volume={Path(site.get('dbsock', endpoint)).parent}:/run/db:ro
PodmanArgs=--pull=never
Exec={FPM_BINARIES[version]} -c /etc/php.ini -F -y /etc/fpm.conf
[Service]
{limits}
Restart=on-failure
[Install]
WantedBy=default.target""")
    run(*user, 'systemctl', '--user', 'daemon-reload')
    run(*user, 'systemctl', '--user', 'restart', unit + '.service')


def main():
    matrix = json.loads(output(sys.argv[1], 'matrix', 'examples/lab.json'))
    mode = sys.argv[2] if len(sys.argv) > 2 else 'hybrid'
    sites = matrix[mode]['sites']
    if sys.argv[3:] == ['--verify']:
        return verify(sites)
    if len(sys.argv) > 3:
        raise ValueError('Expected --verify')
    if [s['linux_user'] for s in sites] != names:
        raise ValueError('Use the original lab fixture')
    for name in names:
        volume = Path('/srv/hera/sites') / name
        if volume.resolve() != volume:
            raise ValueError('Unexpected symlink in volume path')
        if volume.exists():
            owner = pwd.getpwuid(volume.stat().st_uid)
            if owner.pw_name != name or owner.pw_dir != str(base / 'homes' / name):
                raise ValueError('Volume already in use: ' + name)
    (base / 'homes').mkdir(parents=True, exist_ok=True)
    if [site['database'] for site in sites] != names:
        raise ValueError('Unexpected database mapping')
    provision(names)
    # Stop the previous lab scenario before handing volumes to a new runtime.
    for name in names:
        uid, _ = account(name)
        unit = 'hera-' + name
        if (units / (unit + '.service')).exists():
            run('systemctl', 'disable', '--now', unit + '.service')
        quadlet = Path('/etc/containers/systemd/users') / str(uid) / (unit + '.container')
        if quadlet.exists():
            user = as_user(name, uid)
            run(*user, 'systemctl', '--user', 'stop', unit + '.service')
            quadlet.unlink()
            run(*user, 'systemctl', '--user', 'daemon-reload')
    sockets(sites)
    for site in sites:
        name = site['linux_user']
        root = prepare_root(base, site, names)
        uid, gid = account(name)
        volume = Path('/srv/hera/sites') / name
        if str(volume) != site['volume'] or volume.is_symlink():
            raise ValueError('Unexpected volume')
        volume.mkdir(parents=True, mode=0o700, exist_ok=True)
        volume.chmod(0o700)
        os.chown(volume, uid, gid)
        limits = '\n'.join(f'{k}={v}' for k, v in site['limits'].items())
        if site['backend'] == 'systemd':
            native(site, root, limits)
        else:
            container(site, root, limits, uid)
    nginx(base, units, sites)
    verify(sites)


if __name__ == '__main__':
    main()
