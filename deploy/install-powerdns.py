#!/usr/bin/env python3
"""Configure the loopback PowerDNS instance after its Ubuntu packages are installed.

Idempotent: keeps an existing SQLite database and API key, creates missing schema/config, and verifies the
local API answers before returning success. Called by the Module Manager when `powerdns` is installed.
"""
import grp
import os
import pwd
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

CONFIG = Path('/etc/powerdns/pdns.conf')
INCLUDE_DIR = Path('/etc/powerdns/pdns.d')
CONFIG_LOCAL = INCLUDE_DIR / 'hera.conf'
STATE = Path('/var/lib/powerdns')
DATABASE = STATE / 'pdns.sqlite3'
SCHEMAS = (
    Path('/usr/share/pdns-backend-sqlite3/schema/schema.sqlite3.sql'),
    Path('/usr/share/doc/pdns-backend-sqlite3/schema.sqlite3.sql'),
)


def run(argv, **kwargs):
    return subprocess.run(argv, check=True, timeout=60, **kwargs)


def atomic_write(path, text, mode, gid):
    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        os.fchown(fd, 0, gid)
        os.fchmod(fd, mode)
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def main():
    if os.geteuid() != 0:
        raise SystemExit('Jalankan sebagai root.')
    if not shutil.which('pdns_server'):
        raise SystemExit('Paket pdns-server belum terpasang.')
    account = pwd.getpwnam('pdns')
    group = grp.getgrnam('pdns')
    STATE.mkdir(mode=0o755, parents=True, exist_ok=True)
    os.chown(STATE, account.pw_uid, group.gr_gid)
    STATE.chmod(0o755)
    if not DATABASE.exists():
        schema = next((path for path in SCHEMAS if path.is_file()), None)
        if schema is None:
            raise SystemExit('Skema SQLite PowerDNS tidak ditemukan.')
        conn = sqlite3.connect(str(DATABASE))
        try:
            conn.executescript(schema.read_text(encoding='utf-8'))
            conn.commit()
        finally:
            conn.close()
    os.chown(DATABASE, account.pw_uid, group.gr_gid)
    DATABASE.chmod(0o640)

    if not CONFIG.is_file():
        raise SystemExit('Konfigurasi /etc/powerdns/pdns.conf tidak ditemukan.')
    base = CONFIG.read_text(encoding='utf-8')
    if 'include-dir=/etc/powerdns/pdns.d' not in base and 'include-dir = /etc/powerdns/pdns.d' not in base:
        atomic_write(CONFIG, base.rstrip() + '\ninclude-dir=/etc/powerdns/pdns.d\n', 0o640, group.gr_gid)
    if not CONFIG_LOCAL.is_file():
        key = secrets.token_hex(20)
        atomic_write(CONFIG_LOCAL, (
            'launch=gsqlite3\n'
            f'gsqlite3-database={DATABASE}\n'
            'api=yes\n'
            f'api-key={key}\n'
            'webserver=yes\n'
            'webserver-address=127.0.0.1\n'
            'webserver-port=8081\n'
            'webserver-allow-from=127.0.0.1\n'
            'local-address=127.0.0.1\n'
            'local-port=53\n'
        ), 0o640, group.gr_gid)
    key = ''
    for line in CONFIG_LOCAL.read_text(encoding='utf-8').splitlines():
        if line.startswith('api-key='):
            key = line.split('=', 1)[1].strip()
            break
    if not key:
        raise SystemExit('api-key PowerDNS kosong.')

    run(['systemctl', 'enable', 'pdns.service'])
    run(['systemctl', 'restart', 'pdns.service'])
    deadline = time.time() + 20
    while time.time() < deadline:
        check = subprocess.run(['systemctl', 'is-active', '--quiet', 'pdns.service'], timeout=10)
        if check.returncode == 0:
            break
        time.sleep(0.5)
    else:
        raise SystemExit('pdns.service tidak aktif setelah dikonfigurasi.')
    request = urllib.request.Request('http://127.0.0.1:8081/api/v1/servers/localhost',
                                     headers={'X-API-Key': key})
    last = None
    for _ in range(20):
        try:
            with urllib.request.urlopen(request, timeout=4) as response:
                if response.status == 200:
                    print('PowerDNS loopback siap: /var/lib/powerdns/pdns.sqlite3, API 127.0.0.1:8081')
                    return
        except (OSError, urllib.error.HTTPError) as error:
            last = error
            time.sleep(0.5)
    raise SystemExit(f'API PowerDNS tidak merespons: {last}')


if __name__ == '__main__':
    main()
