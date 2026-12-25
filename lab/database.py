"""MariaDB instances of the lab. One shared instance serves every account; an account may get a dedicated one.
Only the instance's socket directory enters each sandbox, always as /run/db."""
import pwd
import shutil
import subprocess
import time
from pathlib import Path

import sysinfo

data = Path('/var/lib/hera-lab-db')
endpoint = '/run/hera-db/mariadb.sock'
LIB = Path('/var/lib')
UNITS = Path('/etc/systemd/system')
TMPFILES = Path('/etc/tmpfiles.d')


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def provision(names):
    try:
        user = pwd.getpwnam('hera-db')
    except KeyError:
        run('useradd', '-U', '-r', '-M', '-d', data, '-s', '/usr/sbin/nologin', 'hera-db')
        user = pwd.getpwnam('hera-db')
    if user.pw_dir != str(data) or user.pw_uid == 0 or data.resolve() != data:
        raise ValueError('Unexpected database identity or directory')
    if not data.exists():
        run('install', '-d', '-m700', '-o', 'hera-db', '-g', 'hera-db', data)
        run('mariadb-install-db', '--no-defaults', '--user=hera-db', '--datadir=' + str(data),
            '--skip-test-db', '--auth-root-authentication-method=socket')
    if data.stat().st_uid != user.pw_uid:
        raise ValueError('Unexpected database owner')
    rules = Path('/etc/tmpfiles.d/hera-db.conf')
    rules.write_text('d /run/hera-db 0711 hera-db hera-db -\n')
    run('systemd-tmpfiles', '--create', rules)
    unit = Path('/etc/systemd/system/hera-db.service')
    settings = sysinfo.mariadb_settings()
    unit.write_text(f"""[Unit]
Description=Hera lab shared MariaDB
After=systemd-tmpfiles-setup.service
[Service]
User=hera-db
Group=hera-db
ExecStart=/usr/sbin/mariadbd --no-defaults --datadir={data} --socket={endpoint} --pid-file={data}/db.pid --skip-networking --skip-name-resolve --local-infile=0 --performance-schema=OFF --max-connections={settings['max_connections']} --innodb-buffer-pool-size={settings['buffer_pool_mb']}M
PrivateNetwork=yes
PrivateTmp=yes
ProtectHome=yes
ProtectSystem=strict
ReadWritePaths={data} /run/hera-db
NoNewPrivileges=yes
CapabilityBoundingSet=
Restart=on-failure
[Install]
WantedBy=multi-user.target
""")
    run('systemctl', 'daemon-reload')
    run('systemctl', 'enable', '--now', unit.name)
    client = ['mariadb', '--no-defaults', '--socket=' + endpoint, '-uroot', '-N']
    for _ in range(60):
        if subprocess.run(client + ['-e', 'SELECT 1'], capture_output=True).returncode == 0:
            break
        time.sleep(.25)
    grant_sites(names)


def grant_sites(names, sock=endpoint):
    client = ['mariadb', '--no-defaults', '--socket=' + sock, '-uroot', '-N']
    for name in names:
        # MariaDB database-level grants treat underscores as wildcards.
        grant = name.replace('_', r'\_')
        run(*client, input=f"""
CREATE DATABASE IF NOT EXISTS `{name}` CHARACTER SET utf8mb4;
CREATE TABLE IF NOT EXISTS `{name}`.lab_check (id INT PRIMARY KEY, marker VARCHAR(64));
CREATE USER IF NOT EXISTS '{name}'@'localhost' IDENTIFIED VIA unix_socket;
ALTER USER '{name}'@'localhost' IDENTIFIED VIA unix_socket WITH MAX_USER_CONNECTIONS 4;
REVOKE ALL PRIVILEGES, GRANT OPTION FROM '{name}'@'localhost';
GRANT SELECT, INSERT, UPDATE, DELETE ON `{grant}`.* TO '{name}'@'localhost';
""", text=True)


# ---- dedicated instance, one per hosting account (owner is the panel's user id) ----

def check_owner(owner):
    if type(owner) is not int or not 0 < owner < 10**9:
        raise ValueError('Invalid account')
    return owner


def sock_for(mode, owner):
    """Socket the sites of an account use for the given database mode."""
    if mode == 'Shared':
        return endpoint
    if mode != 'Dedicated':
        raise ValueError('Invalid database mode')
    return f'/run/hera-db-{check_owner(owner)}/mariadb.sock'


def dedicated(owner):
    owner = check_owner(owner)
    return dict(owner=owner, user=f'hera-db-{owner}', data=LIB / f'hera-lab-db-{owner}',
                run=Path(f'/run/hera-db-{owner}'), unit=f'hera-db-{owner}.service',
                rules=TMPFILES / f'hera-db-{owner}.conf', sock=sock_for('Dedicated', owner))


def unit_text(inst, ram):
    """The instance is a cgroup of its own: RAM is capped by systemd, the buffer pool takes a quarter of it."""
    if type(ram) is not int or not 128 <= ram <= 2048:
        raise ValueError('Invalid database memory')
    pool = max(16, ram // 4)
    return f"""[Unit]
Description=Hera lab dedicated MariaDB account {inst['owner']}
After=systemd-tmpfiles-setup.service
[Service]
User={inst['user']}
Group={inst['user']}
ExecStart=/usr/sbin/mariadbd --no-defaults --datadir={inst['data']} --socket={inst['sock']} --pid-file={inst['data']}/db.pid --skip-networking --skip-name-resolve --local-infile=0 --performance-schema=OFF --max-connections={sysinfo.mariadb_settings()['max_connections']} --innodb-buffer-pool-size={pool}M
MemoryMax={ram}M
PrivateNetwork=yes
PrivateTmp=yes
ProtectHome=yes
ProtectSystem=strict
ReadWritePaths={inst['data']} {inst['run']}
NoNewPrivileges=yes
CapabilityBoundingSet=
Restart=on-failure
[Install]
WantedBy=multi-user.target
"""


def wait_ready(sock):
    client = ['mariadb', '--no-defaults', '--socket=' + sock, '-uroot', '-N']
    for _ in range(120):
        if subprocess.run(client + ['-e', 'SELECT 1'], capture_output=True).returncode == 0:
            return
        time.sleep(.25)
    raise RuntimeError('MariaDB tidak siap: ' + sock)


def ensure_dedicated(owner, ram):
    """Create and start the account's instance. Safe to call before every site setup."""
    inst = dedicated(owner)
    name = inst['user']
    try:
        user = pwd.getpwnam(name)
    except KeyError:
        run('useradd', '-U', '-r', '-M', '-d', inst['data'], '-s', '/usr/sbin/nologin', name)
        user = pwd.getpwnam(name)
    data = inst['data']
    if user.pw_dir != str(data) or user.pw_uid == 0 or data.resolve() != data or data.is_symlink():
        raise ValueError('Unexpected database identity or directory')
    if not data.exists():
        run('install', '-d', '-m700', '-o', name, '-g', name, data)
        run('mariadb-install-db', '--no-defaults', '--user=' + name, '--datadir=' + str(data),
            '--skip-test-db', '--auth-root-authentication-method=socket')
    if data.stat().st_uid != user.pw_uid:
        raise ValueError('Unexpected database owner')
    inst['rules'].write_text(f"d {inst['run']} 0711 {name} {name} -\n")
    run('systemd-tmpfiles', '--create', inst['rules'])
    unit = UNITS / inst['unit']
    text = unit_text(inst, ram)
    changed = not unit.exists() or unit.read_text() != text
    if changed:
        unit.write_text(text)
        run('systemctl', 'daemon-reload')
    run('systemctl', 'enable', inst['unit'])
    if changed:
        run('systemctl', 'restart', inst['unit'])
    else:
        run('systemctl', 'start', inst['unit'])
    wait_ready(inst['sock'])
    return inst['sock']


def retire_dedicated(owner):
    """Stop the instance but keep its data: it is the old copy until an admin discards it."""
    inst = dedicated(owner)
    if (UNITS / inst['unit']).exists():
        run('systemctl', 'disable', '--now', inst['unit'])


def remove_dedicated(owner):
    """Delete a stopped instance with its data. Refuses to touch anything that is not its own directory."""
    inst = dedicated(owner)
    data = inst['data']
    if data.is_symlink() or data.resolve() != data or data.parent != LIB or not data.name.startswith('hera-lab-db-'):
        raise ValueError('Unexpected database directory')
    retire_dedicated(owner)
    (UNITS / inst['unit']).unlink(missing_ok=True)
    inst['rules'].unlink(missing_ok=True)
    run('systemctl', 'daemon-reload')
    if data.exists():
        shutil.rmtree(data)
    try:
        pwd.getpwnam(inst['user'])
    except KeyError:
        return
    run('userdel', inst['user'])
