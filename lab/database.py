"""Shared lab instance. Only the site socket directory enters each sandbox."""
import pwd
import subprocess
import time
from pathlib import Path

data = Path('/var/lib/hera-lab-db')
endpoint = '/run/hera-db/mariadb.sock'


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
    unit.write_text(f"""[Unit]
Description=Hera lab shared MariaDB
After=systemd-tmpfiles-setup.service
[Service]
User=hera-db
Group=hera-db
ExecStart=/usr/sbin/mariadbd --no-defaults --datadir={data} --socket={endpoint} --pid-file={data}/db.pid --skip-networking --skip-name-resolve --local-infile=0 --max-connections=24 --innodb-buffer-pool-size=64M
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


def grant_sites(names):
    client = ['mariadb', '--no-defaults', '--socket=' + endpoint, '-uroot', '-N']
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
