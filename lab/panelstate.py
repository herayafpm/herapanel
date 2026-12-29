"""Encrypted, host-independent backup and restore of HeraPanel control-plane state.

Run as root from the user's maintenance window:

    python3 -B lab/panelstate.py backup
    python3 -B lab/panelstate.py list
    python3 -B lab/panelstate.py restore --snapshot latest --yes

The backup stops Hera services so SQLite, MariaDB datadirs, mail, site volumes stored as ext4
images, TLS/config files and local site backup repositories are mutually consistent. It stores
them in a Restic repository under /var/backups/hera-panel (separate from the site backup tree it
backs up). Restore extracts and validates the snapshot before touching the target, remaps numeric
ownership to the target host's accounts (including files inside each site ext4 image), moves the
previous state to pre-restore-<timestamp>, swaps the snapshot in, and starts the restored services.

Host packages and optional modules must already be installed on the target (same module set as the
source); the panel state repository/key must be copied there separately and kept root-only.
"""
import argparse
import datetime
import fcntl
import glob
import grp
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.request
from contextlib import contextmanager

import sysinfo

FORMAT = 1
TAG = 'hera-panel-state'
PRE_RESTORE_PREFIX = 'pre-restore-'
SELF_UNITS = frozenset(('hera-state-backup.service', 'hera-state-backup.timer'))
LOCK_PATH = '/run/hera-state-backup.lock'
STATUS_PATH = Path('/var/lib/hera-panel/panel-backup-status.json')
OFFSITE_REPO = Path('/etc/hera/herastate.repository')
OFFSITE_PASSWORD = Path('/etc/hera/herastate.password')
TIMER_UNIT = 'hera-state-backup.timer'
TIMER_DROPIN = Path('/etc/systemd/system/hera-state-backup.timer.d/10-schedule.conf')
TIMER_STAMP = Path('/var/lib/systemd/timers') / ('stamp-' + TIMER_UNIT)
DEFAULT_ROOT = Path('/var/backups/hera-panel')
MANIFEST = '/var/lib/hera-panel/panel-state.json'
DB_SOCKET = '/run/hera-db/mariadb.sock'
PANEL_URL = 'http://127.0.0.1:8787/'
STATE_PATHS = (
    '/var/lib/hera-panel',
    '/etc/hera',
    '/var/lib/hera-agent',
    '/var/lib/hera-lab-db',
    '/var/backups/hera',
    '/var/backups/hera-mail',
    '/var/lib/hera-git',
    '/var/lib/hera-mail',
    '/etc/hera-mail',
    '/etc/powerdns',
    '/var/lib/powerdns',
    '/var/lib/hera-phpmyadmin',
    '/etc/hera-phpmyadmin',
    '/etc/letsencrypt',
    '/var/lib/hera-sftp',
    '/root/hera-panel-login',
)
STATE_GLOBS = ('/var/lib/hera-lab-db-*', '/etc/ssh/hera-sftp-*')
ALLOWED = re.compile(
    r'^/(?:var/lib/hera-panel|etc/hera|var/lib/hera-agent|var/lib/hera-lab-db(?:-[0-9]+)?|'
    r'var/backups/hera|var/backups/hera-mail|var/lib/hera-git|var/lib/hera-mail|etc/hera-mail|'
    r'etc/powerdns|var/lib/powerdns|'
    r'var/lib/hera-phpmyadmin|etc/hera-phpmyadmin|etc/letsencrypt|var/lib/hera-sftp|'
    r'etc/ssh/hera-sftp-[A-Za-z0-9_.-]+|root/hera-panel-login)$'
)
SITE_IMAGE = re.compile(r'^hp_panel_([1-9][0-9]{0,11})\.ext4$')
DEDICATED_DB = re.compile(r'^/var/lib/hera-lab-db-([0-9]+)$')
CORE_UNITS = ('hera-db.service', 'hera-sites.service', 'hera-panel.service', 'hera-agent.service', 'hera-monitor.service')
SITE_ARTIFACT_GLOBS = (
    '/etc/systemd/system/hera-hp_panel_*.service',
    '/etc/systemd/system/srv-hera-sites-*.mount',
    '/etc/systemd/system/hera-db-*.service',
    '/etc/systemd/system/*.wants/hera-hp_panel_*.service',
    '/etc/systemd/system/*.wants/srv-hera-sites-*.mount',
    '/etc/systemd/system/*.wants/hera-db-*.service',
    '/etc/tmpfiles.d/hera-db-*.conf',
    '/etc/tmpfiles.d/hera-lab.conf',
    '/etc/containers/systemd/users/*/hera-hp_panel_*.container',
    '/var/lib/hera-lab/php/hp_panel_*',
    '/var/lib/hera-lab/sites.conf',
    '/var/lib/hera-lab/nginx.conf',
)


def fail(message):
    raise ValueError(message)


def require(condition, message):
    if not condition:
        fail(message)


def run(argv, *, check=True, timeout=60, input=None, text=False, env=None):
    result = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=timeout, input=input, text=text, env=env)
    if check and result.returncode != 0:
        err = result.stderr if isinstance(result.stderr, str) else result.stderr.decode(errors='replace')
        fail(f"{' '.join(map(str, argv[:2]))} gagal: {err.strip()[:500]}")
    return result


def systemctl(*args, check=False, timeout=90):
    return run(['systemctl', *args], check=check, timeout=timeout)


def restic_env():
    return dict(os.environ, HOME='/root', GOMAXPROCS=str(sysinfo.restic_threads()))


def offsite_files():
    """Return validated root-only offsite config files, or None when offsite is not configured."""
    exists = [path.exists() or path.is_symlink() for path in (OFFSITE_REPO, OFFSITE_PASSWORD)]
    if not any(exists):
        return None
    require(all(exists), 'Konfigurasi offsite tidak lengkap (perlu herastate.repository dan herastate.password).')
    for path in (OFFSITE_REPO, OFFSITE_PASSWORD):
        require(path.is_file() and not path.is_symlink() and path.stat().st_uid == 0
                and path.stat().st_mode & 0o077 == 0, f'Berkas offsite tidak aman: {path}')
        require(path.stat().st_size > 0, f'Berkas offsite kosong: {path}')
    return OFFSITE_REPO, OFFSITE_PASSWORD


def offsite_cmd(*args, check=True, timeout=1800):
    files = offsite_files()
    require(files is not None, 'Repositori offsite belum dikonfigurasi.')
    repo_file, password_file = files
    return run(['restic', '--repository-file', str(repo_file), '-p', str(password_file), *args],
               check=check, timeout=timeout, env=restic_env())


def offsite_init():
    files = offsite_files()
    require(files is not None, 'Buat herastate.repository dan herastate.password terlebih dahulu.')
    existing = offsite_cmd('snapshots', '--json', check=False, timeout=60)
    if existing.returncode == 0:
        print('Repositori offsite sudah diinisialisasi.')
    else:
        offsite_cmd('init', timeout=120)
        print('Repositori offsite diinisialisasi.')
    return 0


def offsite_copy(repo_root, snapshot, keep=0):
    require(isinstance(snapshot, str) and re.fullmatch(r'[a-f0-9]{64}', snapshot) is not None, 'Snapshot tidak valid.')
    require(type(keep) is int and 0 <= keep <= 100, 'Retensi offsite tidak valid.')
    repo, key = check_repo_root(repo_root)
    offsite_cmd('copy', '--from-repo', str(repo), '--from-password-file', str(key), snapshot, timeout=1800)

    def listed():
        rows = json.loads(offsite_cmd('snapshots', '--json', '--tag', TAG, timeout=120).stdout or b'[]')
        require(isinstance(rows, list), 'Daftar snapshot offsite tidak valid.')
        return [row for row in rows if isinstance(row, dict)]

    def present(rows):
        return any(row.get('id') == snapshot or row.get('original') == snapshot for row in rows)

    require(present(listed()), 'Snapshot tidak ditemukan di repositori offsite setelah copy.')
    if keep:
        offsite_cmd('forget', '--prune', '--tag', TAG, '--keep-last', str(keep), timeout=1800)
        require(present(listed()), 'Snapshot tidak ditemukan di repositori offsite setelah retensi.')
    return {'configured': True, 'ok': True, 'snapshot': snapshot, 'error': None}


def read_status():
    try:
        value = json.loads(STATUS_PATH.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def update_status(*, local_ok, local_error=None, snapshot=None, hostname=None, repo=None, offsite=None):
    """Persist the last backup attempt so the monitoring collector can alert on failures or staleness."""
    previous = read_status()
    previous_offsite = previous.get('offsite') if isinstance(previous.get('offsite'), dict) else {}
    now = int(time.time())
    if offsite is None:
        if previous_offsite:
            offsite = dict(previous_offsite)
            offsite.setdefault('configured', False)
        else:
            offsite = {'configured': False, 'ok': None, 'last_success': None, 'error': None}
    else:
        offsite = dict(offsite)
        if offsite.get('ok'):
            offsite['last_success'] = now
        else:
            offsite['last_success'] = previous_offsite.get('last_success')
    last_success = now if local_ok else previous.get('last_success')
    error = local_error or (offsite.get('error') if offsite.get('configured') and not offsite.get('ok') else None)
    status = {
        'last_attempt': now,
        'last_success': last_success,
        'ok': bool(local_ok and (not offsite.get('configured') or offsite.get('ok'))),
        'error': None if not error else str(error)[:500],
        'local_ok': bool(local_ok),
        'local_error': None if not local_error else str(local_error)[:500],
        'snapshot': snapshot if snapshot is not None else previous.get('snapshot'),
        'hostname': hostname if hostname is not None else previous.get('hostname', socket.gethostname()),
        'repo': repo if repo is not None else previous.get('repo'),
        'offsite': offsite,
    }
    try:
        write_json(STATUS_PATH, status, mode=0o640, gid=status_gid())
    except OSError as exc:
        print('PERINGATAN: status backup state panel gagal ditulis: ' + str(exc), file=sys.stderr)
        return None
    return status


def cmd_status():
    status = read_status()
    if not status:
        print('Belum ada status backup state panel.')
    else:
        print(json.dumps(status, indent=2, sort_keys=True))
    return status


def restic_paths(repo_root):
    return Path(repo_root) / 'repo', Path(repo_root) / 'key'


def check_repo_root(repo_root):
    root = Path(repo_root)
    require(not root.is_symlink(), 'Direktori repositori tidak boleh berupa symlink.')
    require(root.is_dir() and root.stat().st_uid == 0 and root.stat().st_mode & 0o077 == 0,
            'Direktori repositori harus milik root dengan izin 0700.')
    key, repo = restic_paths(root)[1], restic_paths(root)[0]
    require(key.is_file() and not key.is_symlink() and key.stat().st_uid == 0 and key.stat().st_mode & 0o077 == 0,
            'Kunci repositori state panel tidak aman atau tidak ditemukan.')
    require((repo / 'config').is_file() and not repo.is_symlink(),
            'Repositori Restic state panel belum diinisialisasi.')
    return repo, key


def restic(repo_root, *args, timeout=1800, check=True):
    repo, key = check_repo_root(repo_root)
    return run(['restic', '-r', str(repo), '-p', str(key), *args],
               check=check, timeout=timeout, text=False, env=restic_env()).stdout


def init_repo(repo_root):
    root = Path(repo_root)
    require(not root.is_symlink(), 'Direktori repositori tidak boleh berupa symlink.')
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700)
    repo, key = restic_paths(root)
    if key.exists() or key.is_symlink():
        require(key.is_file() and not key.is_symlink() and key.stat().st_uid == 0 and key.stat().st_mode & 0o077 == 0,
                'Kunci repositori state panel tidak aman.')
    else:
        require(not repo.exists() or not any(repo.iterdir()),
                'Repositori ada tanpa kunci; pulihkan kunci sebelum backup.')
        fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as out:
            out.write(secrets.token_hex(32))
            out.flush()
            os.fsync(out.fileno())
    if not repo.exists():
        repo.mkdir(mode=0o700)
    require(repo.is_dir() and not repo.is_symlink(), 'Direktori Restic tidak valid.')
    if not (repo / 'config').is_file():
        run(['restic', '-r', str(repo), '-p', str(key), 'init'], timeout=120)
    check_repo_root(root)


def source_paths():
    """Expand the state roots that exist on this host (no symlinked top-level entries)."""
    paths = []
    for value in STATE_PATHS:
        path = Path(value)
        if path.exists() or path.is_symlink():
            require(not path.is_symlink(), f'Jalur state tidak boleh symlink: {value}')
            paths.append(value)
    for pattern in STATE_GLOBS:
        for value in sorted(glob.glob(pattern)):
            path = Path(value)
            if not (path.exists() or path.is_symlink()):
                continue
            if value.startswith('/var/lib/hera-lab-db-'):
                if not DEDICATED_DB.fullmatch(value):
                    continue
                require(path.is_dir() and not path.is_symlink(), f'Jalur database khusus tidak valid: {value}')
            else:
                # sftpauth keeps /etc/ssh/hera-sftp-authorized-keys as a directory of per-account key files.
                require((path.is_file() or path.is_dir()) and not path.is_symlink(), f'Berkas SFTP tidak valid: {value}')
            paths.append(value)
    return paths


def validate_paths(paths):
    require(isinstance(paths, list) and paths, 'Daftar jalur snapshot tidak valid.')
    require(len(paths) == len(set(paths)), 'Daftar jalur snapshot duplikat.')
    for value in paths:
        require(isinstance(value, str) and ALLOWED.fullmatch(value), f'Jalur snapshot tidak diizinkan: {value!r}')
    return paths


def validate_manifest(manifest):
    require(isinstance(manifest, dict) and manifest.get('format') == FORMAT, 'Format manifest state panel tidak dikenal.')
    validate_paths(manifest.get('paths'))
    for key in ('users', 'groups'):
        value = manifest.get(key)
        require(isinstance(value, dict) and all(isinstance(k, str) and k.isdigit() and isinstance(v, str) and v
                                                 for k, v in value.items()), f'Peta {key} manifest tidak valid.')
    require(isinstance(manifest.get('created'), str) and isinstance(manifest.get('hostname'), str),
            'Metadata manifest tidak lengkap.')
    return manifest


def status_gid():
    """Group allowed to read the backup status (the unprivileged panel runs as hera-panel)."""
    try:
        return grp.getgrnam('hera-panel').gr_gid
    except KeyError:
        return 0


def write_json(path, value, mode=0o600, gid=0):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        os.fchown(fd, 0, gid)
        os.fchmod(fd, mode)
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump(value, out, indent=2, sort_keys=True)
            out.write('\n')
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


@contextmanager
def state_lock():
    """Serialize backup/restore, including timer-triggered runs, with a non-blocking flock."""
    fd = os.open(LOCK_PATH, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fail('Operasi backup/restore state panel lain sedang berjalan.')
        yield
    finally:
        os.close(fd)


def check_idle():
    require(os.geteuid() == 0, 'Jalankan sebagai root.')
    agent = Path('/var/lib/hera-agent')
    if agent.is_dir():
        leftovers = sorted(str(p) for p in agent.glob('hp_panel_*.restore'))
        require(not leftovers, 'Ada jurnal restore situs yang belum selesai: ' + ', '.join(leftovers))
    db = Path('/var/lib/hera-panel/data/hera.db')
    require(db.is_file(), 'Database panel tidak ditemukan.')
    conn = sqlite3.connect('file:' + str(db) + '?mode=ro', uri=True, timeout=10)
    try:
        checks = {
            'operasi': "SELECT count(*) FROM operations WHERE state IN ('queued','running')",
            'deployment': "SELECT count(*) FROM deployments WHERE state IN ('queued','running')",
            'penghapusan': "SELECT count(*) FROM deletions WHERE phase='purging'",
            'database khusus': "SELECT count(*) FROM dbmodes WHERE state='running'",
        }
        busy = []
        for label, query in checks.items():
            try:
                count = conn.execute(query).fetchone()[0]
            except sqlite3.Error:
                continue
            if count:
                busy.append(f'{label}={count}')
        require(not busy, 'Masih ada pekerjaan aktif (' + ', '.join(busy) + '); tunggu selesai atau periksa agen.')
    finally:
        conn.close()


def container_units():
    """All user-level Podman site units known from quadlet files or the panel database."""
    pairs = set()
    for path in glob.glob('/etc/containers/systemd/users/*/hera-hp_panel_*.container'):
        file = Path(path)
        stem = file.stem
        if not re.fullmatch(r'hera-hp_panel_[1-9][0-9]{0,11}', stem):
            continue
        try:
            account = pwd.getpwuid(int(file.parent.name))
        except (KeyError, ValueError):
            continue
        pairs.add((account.pw_name, stem + '.service'))
    db = Path('/var/lib/hera-panel/data/hera.db')
    if db.is_file():
        try:
            conn = sqlite3.connect('file:' + str(db) + '?mode=ro', uri=True, timeout=5)
            try:
                rows = conn.execute("SELECT s.id FROM sites s JOIN deployments d ON d.site=s.id WHERE s.mode='Container'").fetchall()
            finally:
                conn.close()
            for (site_id,) in rows:
                name = f'hp_panel_{site_id}'
                try:
                    pwd.getpwnam(name)
                except KeyError:
                    continue
                pairs.add((name, f'hera-{name}.service'))
        except sqlite3.Error:
            pass
    return sorted(pairs)


def user_systemctl(user, *args, check=False, timeout=90):
    account = pwd.getpwnam(user)
    return run(['runuser', '-u', user, '--', 'env', f'XDG_RUNTIME_DIR=/run/user/{account.pw_uid}',
                f'DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{account.pw_uid}/bus',
                'systemctl', '--user', *args], check=check, timeout=timeout)


def active_container_units():
    return [(user, unit) for user, unit in container_units()
            if user_systemctl(user, 'is-active', '--quiet', unit, timeout=15).returncode == 0]


def stop_container_units():
    units = container_units()
    for user, unit in units:
        if user_systemctl(user, 'is-active', '--quiet', unit, timeout=15).returncode == 0:
            user_systemctl(user, 'stop', unit, timeout=120)
    still = [(user, unit) for user, unit in units
             if user_systemctl(user, 'is-active', '--quiet', unit, timeout=15).returncode == 0]
    require(not still, 'Kontainer situs gagal dihentikan: ' + ', '.join(unit for _, unit in still))


def start_container_units(units):
    failures = []
    for user, unit in units:
        if user_systemctl(user, 'start', unit, timeout=120).returncode != 0:
            failures.append(unit)
    require(not failures, 'Kontainer situs gagal dimulai: ' + ', '.join(failures))


def loaded_units():
    result = run(['systemctl', 'list-units', '--all', '--plain', '--no-legend', '--no-pager'], timeout=30)
    units = []
    for line in result.stdout.decode(errors='replace').splitlines():
        parts = line.split()
        if not parts:
            continue
        name = parts[0]
        if not (name.startswith('hera-') or name.startswith('srv-hera-sites-') or name == 'pdns.service'):
            continue
        if not name.endswith(('.service', '.timer', '.mount', '.socket', '.path')):
            continue
        if name in SELF_UNITS:
            continue
        units.append(name)
    return sorted(set(units))


def unit_active(name):
    return run(['systemctl', 'is-active', '--quiet', name], check=False, timeout=15).returncode == 0


def stop_key(name):
    if name == 'hera-agent.service':
        return (0, name)
    if name == 'hera-panel.service':
        return (1, name)
    if name in ('hera-monitor.service', 'hera-sites.service'):
        return (2, name)
    if name.endswith(('.timer', '.socket')):
        return (3, name)
    if name.startswith('hera-db') and name.endswith('.service'):
        return (6, name)
    if name.endswith('.mount'):
        return (7, name)
    return (4, name)


def stop_all_units():
    """Stop all Hera services, including user-level container sites, in dependency-safe order."""
    units = sorted(loaded_units(), key=stop_key)
    first = [name for name in units if stop_key(name)[0] <= 3]
    rest = [name for name in units if name not in first]
    for name in first:
        if unit_active(name):
            systemctl('stop', name, check=False, timeout=120)
    stop_container_units()
    for name in rest:
        if unit_active(name):
            systemctl('stop', name, check=False, timeout=120)
    still = [name for name in units if unit_active(name)]
    require(not still, 'Layanan gagal dihentikan: ' + ', '.join(still))
    return units


def wait_db(timeout=90):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if subprocess.run(['mariadb', '--no-defaults', '--socket=' + DB_SOCKET, '-uroot', '-N', '-e', 'SELECT 1'],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5).returncode == 0:
            return
        time.sleep(.25)
    fail('MariaDB bersama tidak siap setelah layanan dimulai.')


def start_key(name):
    if re.fullmatch(r'hera-db(?:-[0-9]+)?\.service', name):
        return (0, name)
    if name.endswith('.mount'):
        return (1, name)
    if name.startswith('hera-hp_panel_') and name.endswith('.service'):
        return (2, name)
    if name == 'hera-sites.service':
        return (3, name)
    if name == 'hera-panel.service':
        return (4, name)
    if name in ('hera-agent.service', 'hera-monitor.service'):
        return (5, name)
    if name.endswith('.timer'):
        return (9, name)
    return (6, name)


def start_unit_list(units):
    failures = []
    started_db = False
    for name in sorted(set(units), key=start_key):
        if name.startswith('hera-db') and name.endswith('.service'):
            started_db = True
        result = systemctl('start', name, check=False, timeout=120)
        if result.returncode != 0:
            failures.append(name)
    if started_db:
        wait_db()
    require(not failures, 'Layanan gagal dimulai: ' + ', '.join(failures))


def unit_file_exists(name):
    for base in ('/etc/systemd/system', '/lib/systemd/system', '/usr/lib/systemd/system'):
        if (Path(base) / name).exists() or (Path(base) / name).is_symlink():
            return True
    return False


def enabled_units(extension):
    result = run(['systemctl', 'list-unit-files', '--state=enabled', '--plain', '--no-legend', '--no-pager',
                  'hera-*'], check=False, timeout=30)
    return sorted({line.split()[0] for line in result.stdout.decode(errors='replace').splitlines()
                   if line.split() and line.split()[0].startswith('hera-') and line.split()[0].endswith(extension)})


def wait_panel(timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(PANEL_URL, timeout=3) as response:
                if response.status == 200:
                    return True
        except (OSError, urllib.error.URLError):
            pass
        time.sleep(.5)
    return False


def check_manifest_db(path):
    require(path.is_file() and not path.is_symlink(), 'Database panel tidak ditemukan di snapshot.')
    conn = sqlite3.connect('file:' + str(path) + '?mode=ro', uri=True)
    try:
        result = conn.execute('PRAGMA quick_check').fetchone()
        require(result and result[0] == 'ok', 'Database panel di snapshot tidak lolos quick_check.')
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        require({'users', 'sites', 'deployments'} <= tables, 'Database panel di snapshot tidak lengkap.')
    finally:
        conn.close()


def build_manifest(paths):
    users = {}
    for account in pwd.getpwall():
        users.setdefault(str(account.pw_uid), account.pw_name)
    groups = {}
    for group in grp.getgrall():
        groups.setdefault(str(group.gr_gid), group.gr_name)
    return {'format': FORMAT, 'created': datetime.datetime.now(datetime.timezone.utc).isoformat(),
            'hostname': socket.gethostname(), 'paths': paths, 'users': users, 'groups': groups}


def snapshot_list(repo_root):
    raw = restic(repo_root, 'snapshots', '--json', '--tag', TAG, timeout=120)
    rows = json.loads(raw or b'[]')
    require(isinstance(rows, list), 'Daftar snapshot tidak valid.')
    return sorted(rows, key=lambda row: (row.get('time', ''), row.get('id', '')))


def select_snapshot(repo_root, wanted):
    rows = snapshot_list(repo_root)
    if wanted in (None, '', 'latest'):
        require(rows, 'Belum ada snapshot state panel.')
        return rows[-1]['id']
    matches = [row for row in rows if row.get('id') == wanted or (len(wanted) >= 8 and row.get('id', '').startswith(wanted))]
    require(len(matches) == 1, 'Snapshot tidak ditemukan atau ID terlalu singkat/ambigu.')
    return matches[0]['id']


def prune_snapshots(repo_root, keep, protect):
    require(type(keep) is int and 0 <= keep <= 100, 'Retensi snapshot state panel tidak valid.')
    if keep == 0:
        return []
    rows = snapshot_list(repo_root)
    stale = [row.get('id') for row in rows[:-keep]
             if row.get('id') != protect and isinstance(row.get('id'), str)
             and re.fullmatch(r'[a-f0-9]{64}', row['id'])]
    if not stale:
        return []
    restic(repo_root, 'forget', '--prune', *stale, timeout=1800)
    return stale


def checkpoint_db():
    conn = sqlite3.connect('/var/lib/hera-panel/data/hera.db', timeout=30)
    try:
        conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        result = conn.execute('PRAGMA quick_check').fetchone()
        require(result and result[0] == 'ok', 'Database panel tidak lolos quick_check sebelum backup.')
    finally:
        conn.close()


def backup(repo_root=DEFAULT_ROOT, keep=0):
    require(type(keep) is int and 0 <= keep <= 100, 'Retensi snapshot state panel tidak valid.')
    with state_lock():
        previous = read_status()
        try:
            check_idle()
            init_repo(repo_root)
            active = [name for name in loaded_units() if unit_active(name)]
            active_containers = active_container_units()
            snapshot = None
            try:
                stop_all_units()
                checkpoint_db()
                paths = source_paths()
                require(paths, 'Tidak ada state panel yang dapat dibackup.')
                manifest = build_manifest(paths)
                write_json(MANIFEST, manifest)
                raw = restic(repo_root, 'backup', '--json', '--tag', TAG, '--one-file-system',
                         '--exclude', str(STATUS_PATH), *paths, timeout=3600)
                lines = [line for line in raw.decode(errors='replace').splitlines() if line.strip()]
                require(lines, 'Restic tidak mengembalikan ringkasan backup.')
                summary = json.loads(lines[-1])
                snapshot = summary.get('snapshot_id')
                require(isinstance(snapshot, str) and re.fullmatch(r'[a-f0-9]{64}', snapshot) is not None,
                        'ID snapshot backup tidak valid.')
                info = {'snapshot': snapshot, 'hostname': manifest['hostname'], 'paths': paths,
                        'repo': str(repo_root)}
            finally:
                # Restart only units that were active before the maintenance window.
                try:
                    start_unit_list(active)
                    start_container_units(active_containers)
                    # Stopping site volumes also stops dependent SFTP jail mounts; rebuild them after restart.
                    reapply_host_state()
                except Exception:
                    print('PERINGATAN: backup selesai tetapi sebagian layanan gagal dimulai ulang.', file=sys.stderr)
                    raise
            if keep:
                try:
                    removed = prune_snapshots(repo_root, keep, snapshot)
                    if removed:
                        info['pruned'] = removed
                except Exception as exc:
                    info['warning'] = 'Snapshot tersimpan, tetapi retensi gagal: ' + str(exc)
                    print('PERINGATAN: ' + info['warning'], file=sys.stderr)
            offsite_result = {'configured': False, 'ok': None, 'last_success': None, 'error': None}
            if OFFSITE_REPO.exists() or OFFSITE_REPO.is_symlink() \
                    or OFFSITE_PASSWORD.exists() or OFFSITE_PASSWORD.is_symlink():
                try:
                    offsite_result = offsite_copy(repo_root, snapshot, keep)
                except Exception as exc:
                    offsite_result = {'configured': True, 'ok': False, 'error': str(exc)[:500]}
                    info['warning'] = (info.get('warning', '') + ' ' if info.get('warning') else '') + \
                        'Salinan offsite gagal: ' + str(exc)
                    print('PERINGATAN: ' + info['warning'], file=sys.stderr)
            info['offsite'] = {key: offsite_result.get(key) for key in ('configured', 'ok', 'error', 'last_success')}
            status = update_status(local_ok=True, local_error=None, snapshot=snapshot,
                                   hostname=manifest['hostname'], repo=str(repo_root), offsite=offsite_result)
            if status is not None:
                info['status'] = {'ok': status['ok'], 'error': status['error']}
                info['offsite'] = {key: status['offsite'].get(key) for key in ('configured', 'ok', 'error', 'last_success')}
                info['ok'] = status['ok']
            else:
                info['ok'] = not offsite_result.get('configured') or bool(offsite_result.get('ok'))
            print(json.dumps(info, indent=2))
            return info
        except BaseException as exc:
            update_status(local_ok=False, local_error=str(exc), snapshot=previous.get('snapshot'),
                          hostname=previous.get('hostname'), repo=str(repo_root))
            raise


def cmd_list(repo_root=DEFAULT_ROOT):
    rows = snapshot_list(repo_root)
    for row in rows:
        print(row.get('id', ''), row.get('time', ''), ','.join(row.get('tags') or []), row.get('hostname', ''),
              sep='\t')
    return rows


def remap_mount_tree(mount, uid, gid, chown=None):
    """Chown a mounted site filesystem to the target site account, leaving lost+found to root."""
    chown = chown or os.lchown
    mount = os.fspath(mount)
    for current, dirs, files in os.walk(mount, followlinks=False):
        if current == mount and 'lost+found' in dirs:
            dirs.remove('lost+found')
        chown(current, uid, gid)
        for entry in [*dirs, *files]:
            chown(os.path.join(current, entry), uid, gid)


def remap_ext4(image, uid, gid, mount_parent=None):
    image = Path(image)
    mount = Path(tempfile.mkdtemp(prefix='.hera-mount-', dir=str(mount_parent) if mount_parent else None))
    mounted = False
    try:
        run(['mount', '-o', 'loop,nodev,nosuid,noexec', str(image), str(mount)], timeout=120)
        mounted = True
        os.chown(mount, uid, gid)
        remap_mount_tree(mount, uid, gid)
    finally:
        try:
            if mounted:
                run(['umount', str(mount)], timeout=120)
        finally:
            try:
                mount.rmdir()
            except OSError:
                pass


def ensure_site_account(name):
    home = Path('/var/lib/hera-lab/homes') / name
    try:
        account = pwd.getpwnam(name)
    except KeyError:
        Path('/var/lib/hera-lab/homes').mkdir(parents=True, exist_ok=True)
        run(['useradd', '-U', '-M', '-d', str(home), '-s', '/usr/sbin/nologin', name], timeout=60)
        account = pwd.getpwnam(name)
    require(account.pw_uid != 0 and account.pw_dir == str(home), f'Akun situs {name} tidak sesuai.')
    home.mkdir(parents=True, exist_ok=True)
    os.chown(home, account.pw_uid, account.pw_gid)
    return account


def ensure_dedicated_account(owner, data):
    name = f'hera-db-{owner}'
    try:
        account = pwd.getpwnam(name)
    except KeyError:
        run(['useradd', '-U', '-r', '-M', '-d', str(data), '-s', '/usr/sbin/nologin', name], timeout=60)
        account = pwd.getpwnam(name)
    require(account.pw_uid != 0 and account.pw_dir == str(data), f'Akun database khusus {name} tidak sesuai.')
    return account


WEB_SERVERS = ('nginx', 'openlitespeed')


def read_web_server(root='/'):
    """The target's installation-time web server choice, if it has one."""
    path = Path(root) / 'etc/hera/web_server'
    if path.is_symlink() or not path.is_file():
        return None
    try:
        value = path.read_text(encoding='ascii').strip()
    except (OSError, UnicodeError):
        return None
    return value if value in WEB_SERVERS else None


def read_agent_state(root='/'):
    path = Path(root) / 'var/lib/hera-agent/modules.json'
    if path.is_symlink() or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def snapshot_web_server(root='/'):
    """The web server a snapshot implies: explicit choice first, then the recorded web server module."""
    choice = read_web_server(root)
    if choice:
        return choice
    state = read_agent_state(root)
    modules = state.get('modules') if isinstance(state.get('modules'), dict) else {}
    entry = modules.get('openlitespeed')
    if isinstance(entry, dict) and entry.get('enabled'):
        return 'openlitespeed'
    return 'nginx'


def preserve_target_web_server(stage, choice, target_state):
    """Keep the target's web server choice and module entry in the staged snapshot.

    The web server package is installed on the host and is not carried in snapshots from hosts that used another
    server. Restoring the snapshot's module registry blindly would silently switch the target's selected server.
    Return the web server choice implied by the snapshot before it was adjusted.
    """
    require(choice in WEB_SERVERS, 'Pilihan web server target tidak dikenal.')
    source_choice = snapshot_web_server(stage)
    conf = Path(stage) / 'etc/hera'
    require(conf.is_dir() and not conf.is_symlink(), 'Direktori /etc/hera di snapshot tidak valid.')
    conf_file = conf / 'web_server'
    if conf_file.is_dir() and not conf_file.is_symlink():
        fail('Berkas /etc/hera/web_server di snapshot tidak valid.')
    if conf_file.is_symlink() or conf_file.exists():
        conf_file.unlink()
    conf_file.write_text(choice + '\n', encoding='ascii')
    conf_file.chmod(0o644)
    agent_dir = Path(stage) / 'var/lib/hera-agent'
    require(agent_dir.is_dir() and not agent_dir.is_symlink(), 'Direktori /var/lib/hera-agent di snapshot tidak valid.')
    state_path = agent_dir / 'modules.json'
    if state_path.is_symlink() or (state_path.exists() and not state_path.is_file()):
        fail('Berkas modules.json di snapshot tidak valid.')
    state = read_agent_state(stage)
    modules = state.get('modules')
    if not isinstance(modules, dict):
        modules = {}
        state['modules'] = modules
    target_modules = (target_state.get('modules')
                      if isinstance(target_state, dict) and isinstance(target_state.get('modules'), dict) else {})
    selected, dropped = (('openlitespeed', 'webserver') if choice == 'openlitespeed'
                         else ('webserver', 'openlitespeed'))
    modules.pop(dropped, None)
    entry = target_modules.get(selected)
    if not (isinstance(entry, dict) and entry.get('enabled')):
        entry = dict(enabled=True, version='1', time=int(time.time()))
    modules[selected] = dict(entry)
    state['web_server'] = choice
    fd, temporary = tempfile.mkstemp(prefix='modules.', suffix='.tmp', dir=agent_dir)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump(state, out, indent=1)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, state_path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
    return source_choice


def drop_ephemeral(stage):
    """Drop generated markers so the target agent rebuilds PHP runtime roots with its own profile."""
    agent = stage / 'var/lib/hera-agent'
    if agent.is_dir():
        for path in agent.iterdir():
            if path.name == 'phpmyadmin.ready' or re.fullmatch(
                    r'hp_panel_[1-9][0-9]{0,11}\.(?:v1|v1\.image)', path.name):
                if path.is_file() or path.is_symlink():
                    path.unlink()


def prepare_accounts(stage, manifest):
    """Create target accounts needed by restored site volumes and dedicated databases."""
    images = []
    agent = stage / 'var/lib/hera-agent'
    if agent.is_dir() and '/var/lib/hera-agent' in manifest['paths']:
        for entry in sorted(agent.iterdir()):
            match = SITE_IMAGE.fullmatch(entry.name)
            if match and entry.is_file() and not entry.is_symlink():
                name = 'hp_panel_' + match.group(1)
                account = ensure_site_account(name)
                images.append((name, entry, Path('/var/lib/hera-agent') / entry.name,
                               account.pw_uid, account.pw_gid))
    dedicated = []
    for value in manifest['paths']:
        match = DEDICATED_DB.fullmatch(value)
        if match:
            data = stage / value.lstrip('/')
            require(data.is_dir() and not data.is_symlink(), f'Direktori database khusus hilang: {value}')
            ensure_dedicated_account(match.group(1), Path(value))
            dedicated.append(value)
    return images, dedicated


def remap_mail_users(stage, manifest):
    """Remap numeric uid/gid columns in the mail passwd-file to target accounts.

    Dovecot's passwd-file stores numeric ids: the file owner changes through name-based remapping, but after a
    cross-host restore its content would still name the source host's uid/gid (possibly another account on the
    target), so logins succeed while mailbox access is denied.
    """
    path = Path(stage) / 'etc/hera-mail/users'
    if path.is_symlink() or not path.is_file():
        return
    info = path.stat()
    users = manifest.get('users') if isinstance(manifest.get('users'), dict) else {}
    groups = manifest.get('groups') if isinstance(manifest.get('groups'), dict) else {}
    lines = []
    changed = False
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            lines.append(line)
            continue
        fields = line.split(':', 7)
        require(len(fields) == 8, 'Format berkas pengguna email tidak valid.')
        for index, names, kind in ((2, users, 'pengguna'), (3, groups, 'grup')):
            raw = fields[index]
            if not raw.isdigit() or raw not in names:
                continue
            name = names[raw]
            try:
                target = pwd.getpwnam(name).pw_uid if index == 2 else grp.getgrnam(name).gr_gid
            except KeyError:
                fail(f'Akun sistem di host tujuan belum tersedia: {kind} {name}. '
                     'Pasang modul/paket yang sama di host tujuan lebih dulu.')
            if str(target) != raw:
                fields[index] = str(target)
                changed = True
        lines.append(':'.join(fields))
    if not changed:
        return
    fd, temporary = tempfile.mkstemp(prefix='users.', suffix='.tmp', dir=path.parent)
    try:
        os.fchown(fd, info.st_uid, info.st_gid)
        os.fchmod(fd, stat.S_IMODE(info.st_mode))
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            out.write('\n'.join(lines) + '\n')
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def remap_tree(root, users, groups, lookup_uid, lookup_gid, chown=None):
    """Apply name-based UID/GID mapping to a restored subtree (lchown, never follows symlinks)."""
    chown = chown or os.lchown
    missing = []

    def mapped(raw, names, lookup, kind):
        name = names.get(str(raw))
        if name is None:
            return raw
        try:
            return lookup(name)
        except KeyError:
            missing.append(f'{kind} {name}')
            raise

    root = Path(root)

    def apply(path):
        try:
            info = os.lstat(path)
            uid = mapped(info.st_uid, users, lookup_uid, 'pengguna')
            gid = mapped(info.st_gid, groups, lookup_gid, 'grup')
        except KeyError:
            return
        except FileNotFoundError:
            return
        if uid != info.st_uid or gid != info.st_gid:
            chown(path, uid, gid)

    top = os.lstat(root)
    if not stat.S_ISDIR(top.st_mode) or stat.S_ISLNK(top.st_mode):
        apply(str(root))
    else:
        for current, dirs, files in os.walk(root, followlinks=False):
            # Every real directory is applied once when os.walk visits it as `current`; applying it in its
            # parent too would remap the freshly mapped numeric id a second time when target ids collide with
            # other source account ids. Symlinked directories are never visited as `current`, so map those here.
            apply(current)
            for entry in files:
                apply(os.path.join(current, entry))
            for entry in dirs:
                path = os.path.join(current, entry)
                if os.path.islink(path):
                    apply(path)
    if missing:
        fail('Akun sistem di host tujuan belum tersedia: ' + ', '.join(sorted(set(missing))) +
             '. Pasang modul/paket yang sama di host tujuan lebih dulu.')


def remap_stage(stage, manifest, images):
    users, groups = manifest['users'], manifest['groups']
    for value in manifest['paths']:
        path = stage / value.lstrip('/')
        remap_tree(path, users, groups, lambda n: pwd.getpwnam(n).pw_uid, lambda n: grp.getgrnam(n).gr_gid)
    for name, image, _final, uid, gid in images:
        remap_ext4(image, uid, gid, mount_parent=stage.parent)


def move_path(source, target):
    source, target = Path(source), Path(target)
    require((source.exists() or source.is_symlink()) and not target.exists() and not target.is_symlink(),
            f'Tujuan pemindahan tidak valid: {target}')
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(target))


def remove_path(path):
    path = Path(path)
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def stale_extras():
    values = set()
    for pattern in SITE_ARTIFACT_GLOBS:
        matches = sorted(glob.glob(pattern))
        if pattern == '/var/lib/hera-lab/php/hp_panel_*':
            matches = [p for p in matches if Path(p).is_dir() and not Path(p).is_symlink()]
        values.update(matches)
    return sorted(values)


def swap_state(stage, manifest, pre_root, root='/'):
    """Move previous target state aside and place restored state; roll back on any failure."""
    base = Path(root)

    def local(value):
        return Path(value) if str(base) in ('', '.', '/') else base / value.lstrip('/')

    moved = []
    placed = []
    extras = []
    try:
        target_existing = set(source_paths()) | set(manifest['paths'])
        for value in sorted(target_existing):
            path = local(value)
            if path.exists() or path.is_symlink():
                dst = pre_root / 'state' / value.lstrip('/')
                move_path(path, dst)
                moved.append((path, dst))
        for value in stale_extras():
            path = local(value)
            if not (path.exists() or path.is_symlink()):
                continue
            dst = pre_root / 'extras' / value.lstrip('/')
            move_path(path, dst)
            extras.append((path, dst))
        systemctl('daemon-reload', check=False)
        systemctl('reset-failed', check=False)
        for value in manifest['paths']:
            source = stage / value.lstrip('/')
            require(source.exists() or source.is_symlink(), f'Isi snapshot hilang: {value}')
            target = local(value)
            require(not (target.exists() or target.is_symlink()), f'Jalur tujuan masih ada: {value}')
            move_path(source, target)
            placed.append(target)
    except BaseException:
        # Remove partially placed restored paths, then put every original target path back.
        for target in reversed(placed):
            try:
                remove_path(target)
            except OSError:
                pass
        for original, saved in reversed(moved + extras):
            if saved.exists() or saved.is_symlink():
                try:
                    move_path(saved, original)
                except Exception:
                    pass
        # Remove only leftover empty directory skeletons from the failed pre-restore tree.
        for current, _dirs, files in os.walk(pre_root, topdown=False):
            if not files:
                try:
                    os.rmdir(current)
                except OSError:
                    pass
        try:
            systemctl('daemon-reload', check=False)
        except Exception:
            pass
        raise
    return pre_root


def wait_unit_active(name, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if unit_active(name):
            return True
        time.sleep(.5)
    return unit_active(name)


def start_restored():
    systemctl('daemon-reload', check=False)
    systemctl('reset-failed', check=False)
    require(unit_file_exists('hera-db.service'), 'Unit hera-db.service belum terpasang; jalankan installer di host tujuan.')
    systemctl('start', 'hera-db.service', check=True, timeout=120)
    wait_db()
    failures = []
    # Agent renders the restored Nginx/OpenLiteSpeed config and starts hera-sites itself.
    for name in ('hera-panel.service', 'hera-monitor.service', 'hera-agent.service'):
        if unit_file_exists(name) and systemctl('start', name, check=False, timeout=120).returncode != 0:
            failures.append(name)
    if not wait_unit_active('hera-sites.service', 60):
        if unit_file_exists('hera-sites.service'):
            if systemctl('start', 'hera-sites.service', check=False, timeout=120).returncode != 0:
                failures.append('hera-sites.service')
    if Path('/etc/powerdns').is_dir() and unit_file_exists('pdns.service'):
        if systemctl('start', 'pdns.service', check=False, timeout=120).returncode != 0:
            failures.append('pdns.service')
    # Module services already installed on the target follow the restored config/data.
    mail_ready = Path('/etc/hera-mail').is_dir()
    for name in enabled_units('.service'):
        if name in CORE_UNITS or name in SELF_UNITS or name.startswith(('hera-hp_panel_', 'hera-db-')):
            continue
        if name.startswith(('hera-mail', 'hera-webmail')) and not mail_ready:
            continue
        if name == 'hera-sftp.service' and not Path('/etc/ssh/hera-sftp_config').is_file():
            continue
        if name.startswith('hera-phpmyadmin') and not Path('/etc/hera-phpmyadmin/nginx.conf').is_file():
            continue
        if systemctl('start', name, check=False, timeout=120).returncode != 0:
            failures.append(name)
    for name in enabled_units('.timer'):
        if name.startswith('hera-mail') and not mail_ready:
            continue
        if systemctl('start', name, check=False, timeout=60).returncode != 0:
            failures.append(name)
    require(not failures, 'Layanan hasil restore gagal dimulai: ' + ', '.join(failures))
    if not wait_panel(60):
        print('PERINGATAN: panel belum menjawab HTTP 200; periksa journalctl -u hera-panel -u hera-agent.', file=sys.stderr)


def ensure_sftp_accounts(name, warnings=None):
    """Recreate Linux SFTP accounts for a site with the site UID; return warnings."""
    import sftpauth
    warnings = warnings if warnings is not None else []
    try:
        site = pwd.getpwnam(name)
        suffixes = sftpauth.load(name)
        sftpauth.load_keys(name)
        disabled = sftpauth.load_disabled(name)
    except (KeyError, ValueError) as exc:
        warnings.append(f'Akun SFTP {name}: {exc}')
        return warnings
    for suffix in suffixes:
        username = sftpauth.username_for(name, suffix)
        try:
            existing = pwd.getpwnam(username)
            created = False
        except KeyError:
            try:
                run(['useradd', '-M', '-o', '-u', str(site.pw_uid), '-g', str(site.pw_gid),
                     '-d', '/home', '-s', '/usr/sbin/nologin', username], timeout=60)
                existing = pwd.getpwnam(username)
                created = True
            except (OSError, subprocess.SubprocessError, KeyError, ValueError) as exc:
                warnings.append(f'Akun SFTP {username}: {exc}')
                continue
        if existing.pw_uid != site.pw_uid:
            warnings.append(f'Akun SFTP {username}: UID tidak cocok dengan {name}; periksa manual.')
            continue
        if created or suffix in disabled:
            run(['usermod', '-L', username], check=False, timeout=30)
        if created and suffix not in disabled:
            warnings.append(f'Akun SFTP {username} memakai sandi; atur ulang sandi lewat panel setelah restore.')
    return warnings


def reapply_host_state():
    """Recreate host-level files that live outside the backed-up state paths."""
    warnings = []
    import cron
    import sftpauth
    for path in sorted(Path('/var/lib/hera-agent').glob('hp_panel_*.cron')):
        name = path.name[:-len('.cron')]
        try:
            cron.write_crontab(name, cron.load(name))
        except Exception as exc:
            warnings.append(f'crontab {name}: {exc}')
    sftp_sites = sorted(path.name[:-len('.sftp.json')]
                        for path in Path('/var/lib/hera-agent').glob('hp_panel_*.sftp.json'))
    for name in sftp_sites:
        ensure_sftp_accounts(name, warnings)
    # Moving /var/lib/hera-sftp can detach its bind mounts; wait for agent volume mounts, then rebuild jails.
    for name in sftp_sites:
        deadline = time.time() + 60
        while time.time() < deadline and not Path('/srv/hera/sites', name).is_mount():
            time.sleep(.5)
        if not Path('/srv/hera/sites', name).is_mount():
            warnings.append(f'SFTP jail {name}: volume situs belum terpasang; sinkronkan ulang akun SFTP.')
            continue
        try:
            sftpauth.ensure_jail(name)
        except Exception as exc:
            warnings.append(f'SFTP jail {name}: {exc}')
    if sftp_sites or Path('/etc/ssh/hera-sftp_config').is_file():
        try:
            sftpauth.sync_sshd()
        except Exception as exc:
            warnings.append(f'SFTP: {exc}')
    for warning in warnings:
        print('PERINGATAN: ' + warning, file=sys.stderr)
    return warnings


def prune_pre_restore(repo_root, keep, protect=None):
    """Keep only the newest N pre-restore copies (0 = keep all), always preserving `protect`."""
    require(type(keep) is int and 0 <= keep <= 100, 'Retensi pre-restore tidak valid.')
    if keep == 0:
        return []
    root = Path(repo_root)
    if not root.is_dir():
        return []
    folders = sorted((path for path in root.iterdir()
                      if path.name.startswith(PRE_RESTORE_PREFIX) and path.is_dir() and not path.is_symlink()),
                     key=lambda path: path.name)
    keep_paths = set(folders[-keep:]) if folders else set()
    if protect is not None:
        protected = Path(protect)
        if protected in folders:
            keep_paths.add(protected)
    removed = []
    for path in folders:
        if path in keep_paths:
            continue
        shutil.rmtree(path)
        removed.append(path.name)
    return removed


def rollback_swapped(manifest, pre_root, previous_paths, previous_extras, root='/'):
    """Undo a completed swap when restored services fail to start, putting the previous state back."""
    base = Path(root)

    def local(value):
        return Path(value) if str(base) in ('', '.', '/') else base / value.lstrip('/')

    failed = pre_root / 'failed'
    moved = []
    restored = []
    try:
        current_paths = sorted(set(source_paths()) | set(manifest['paths']))
        for value in current_paths:
            path = local(value)
            if not (path.exists() or path.is_symlink()):
                continue
            target = failed / 'state' / value.lstrip('/')
            move_path(path, target)
            moved.append((path, target))
        for value in stale_extras():
            path = local(value)
            if not (path.exists() or path.is_symlink()):
                continue
            target = failed / 'extras' / value.lstrip('/')
            move_path(path, target)
            moved.append((path, target))
        for kind, values in (('state', previous_paths), ('extras', previous_extras)):
            for value in values:
                saved = pre_root / kind / value.lstrip('/')
                if not (saved.exists() or saved.is_symlink()):
                    continue
                path = local(value)
                move_path(saved, path)
                restored.append((path, saved))
        systemctl('daemon-reload', check=False)
        systemctl('reset-failed', check=False)
    except BaseException:
        for path, saved in reversed(restored):
            try:
                move_path(path, saved)
            except Exception:
                pass
        for path, target in reversed(moved):
            try:
                if target.exists() or target.is_symlink():
                    move_path(target, path)
            except Exception:
                pass
        raise


def restore(repo_root=DEFAULT_ROOT, snapshot='latest', assume_yes=False, keep_pre=1):
    require(os.geteuid() == 0, 'Jalankan sebagai root.')
    with state_lock():
        check_repo_root(repo_root)
        check_idle()
        snap = select_snapshot(repo_root, snapshot)
        if not assume_yes:
            if not sys.stdin.isatty():
                fail('Restore non-interaktif memerlukan --yes.')
            if input(f'Restore state panel dari snapshot {snap}? Ketik RESTORE: ') != 'RESTORE':
                fail('Restore dibatalkan.')
        info = [row for row in snapshot_list(repo_root) if row.get('id') == snap]
        require(len(info) == 1, 'Snapshot tidak ditemukan.')
        require(TAG in (info[0].get('tags') or []), 'Snapshot bukan snapshot state panel.')
        stats = json.loads(restic(repo_root, 'stats', snap, '--mode', 'restore-size', '--json', timeout=300))
        total = int(stats.get('total_size', 0))
        free = shutil.disk_usage(repo_root).free
        require(free >= total + 128 * 1024**2, 'Ruang disk host tidak cukup untuk restore state panel.')
        stage = Path(repo_root) / f'.stage-{secrets.token_hex(6)}'
        stage.mkdir(mode=0o700)
        try:
            restic(repo_root, 'restore', snap, '--verify', '--sparse', '--target', str(stage), timeout=3600)
            manifest_path = stage / MANIFEST.lstrip('/')
            require(manifest_path.is_file() and not manifest_path.is_symlink(), 'Manifest state panel tidak ditemukan di snapshot.')
            manifest = validate_manifest(json.loads(manifest_path.read_text(encoding='utf-8')))
            require('/var/lib/hera-panel' in manifest['paths'] and '/etc/hera' in manifest['paths'],
                    'Snapshot tidak memuat state inti panel.')
            for value in manifest['paths']:
                restored = stage / value.lstrip('/')
                require(restored.exists() or restored.is_symlink(), f'Jalur snapshot tidak dipulihkan: {value}')
            check_manifest_db(stage / 'var/lib/hera-panel/data/hera.db')
            drop_ephemeral(stage)
            target_web = read_web_server('/')
            target_web_state = read_agent_state('/') if target_web else {}
            images, _dedicated = prepare_accounts(stage, manifest)
            remap_stage(stage, manifest, images)
            remap_mail_users(stage, manifest)
            web_warning = None
            if target_web:
                source_web = preserve_target_web_server(stage, target_web, target_web_state)
                if source_web != target_web:
                    web_warning = (f'Pilihan web server target dipertahankan: {target_web} '
                                   f'(snapshot memakai {source_web}).')
            # Everything has been validated; only now put the target into maintenance.
            active_units = [name for name in loaded_units() if unit_active(name)]
            active_containers = active_container_units()
            try:
                stop_all_units()
            except BaseException as stop_error:
                print('PERINGATAN: gagal menghentikan layanan sebelum restore; memulihkan layanan lama: '
                      + str(stop_error), file=sys.stderr)
                try:
                    start_unit_list(active_units)
                    start_container_units(active_containers)
                    reapply_host_state()
                except Exception as recover_error:
                    print('PERINGATAN: pemulihan layanan lama setelah gagal stop juga gagal: '
                          + str(recover_error), file=sys.stderr)
                    traceback.print_exc()
                raise
            pre_root = Path(repo_root) / ('pre-restore-' + datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
            if pre_root.exists():
                pre_root = pre_root.with_name(pre_root.name + '-' + secrets.token_hex(3))
            pre_root.mkdir(mode=0o700)
            saved_status = (STATUS_PATH.read_bytes()
                            if STATUS_PATH.is_file() and not STATUS_PATH.is_symlink() else None)
            previous_paths = sorted(value for value in (set(source_paths()) | set(manifest['paths']))
                                    if Path(value).exists() or Path(value).is_symlink())
            previous_extras = [value for value in stale_extras()
                               if Path(value).exists() or Path(value).is_symlink()]
            try:
                swap_state(stage, manifest, pre_root)
                # Status describes backup runs on this host, not state inside the restored snapshot.
                try:
                    if saved_status is None:
                        STATUS_PATH.unlink(missing_ok=True)
                    else:
                        STATUS_PATH.write_bytes(saved_status)
                        os.chown(STATUS_PATH, 0, status_gid())
                        os.chmod(STATUS_PATH, 0o640)
                except OSError as exc:
                    print('PERINGATAN: status backup host gagal dipertahankan setelah restore: ' + str(exc), file=sys.stderr)
            except BaseException:
                # The rolled-back target still has its old state; bring its services back before failing.
                try:
                    start_restored()
                    reapply_host_state()
                except Exception as restart_error:
                    print('PERINGATAN: state lama sudah dikembalikan, tetapi layanan gagal dimulai ulang: '
                          + str(restart_error), file=sys.stderr)
                    traceback.print_exc()
                raise
            try:
                start_restored()
                warnings = reapply_host_state()
                if web_warning:
                    warnings.append(web_warning)
            except BaseException as start_error:
                print('PERINGATAN: restore gagal setelah penukaran state; mengembalikan state lama: '
                      + str(start_error), file=sys.stderr)
                try:
                    try:
                        stop_all_units()
                    except Exception as stop_error:
                        print('PERINGATAN: layanan hasil restore gagal dihentikan saat rollback: '
                              + str(stop_error), file=sys.stderr)
                    rollback_swapped(manifest, pre_root, previous_paths, previous_extras)
                    start_restored()
                    reapply_host_state()
                except Exception as rollback_error:
                    print('PERINGATAN: rollback state lama setelah restore gagal juga gagal: '
                          + str(rollback_error), file=sys.stderr)
                    traceback.print_exc()
                raise
            pruned_pre = []
            try:
                pruned_pre = prune_pre_restore(repo_root, keep_pre, pre_root)
            except Exception as exc:
                warnings.append(f'Retensi pre-restore gagal: {exc}')
                print('PERINGATAN: ' + warnings[-1], file=sys.stderr)
            result = {'snapshot': snap, 'restored': manifest['paths'],
                      'pre_restore': str(pre_root), 'pre_restore_pruned': pruned_pre,
                      'warnings': warnings, 'hostname': manifest.get('hostname', '')}
            print(json.dumps(result, indent=2))
            return result
        finally:
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True)


def timer_dropin_text(at, delay_minutes):
    require(isinstance(at, str) and re.fullmatch(r'(?:[01]?\d|2[0-3]):[0-5]\d', at) is not None,
            'Waktu harus format HH:MM UTC.')
    require(type(delay_minutes) is int and 0 <= delay_minutes <= 60, 'Delay harus 0-60 menit.')
    hour, minute = (int(part) for part in at.split(':'))
    return (f'[Timer]\nOnCalendar=\nOnCalendar=*-*-* {hour:02d}:{minute:02d}:00 UTC\n'
            f'RandomizedDelaySec={delay_minutes}m\n')


def touch_timer_stamp():
    """Mark the timer as freshly triggered so Persistent=true does not catch up a newly chosen earlier time today."""
    try:
        TIMER_STAMP.parent.mkdir(parents=True, exist_ok=True)
        TIMER_STAMP.touch()
    except OSError as exc:
        print('PERINGATAN: gagal memperbarui stempel timer backup: ' + str(exc), file=sys.stderr)


def cmd_schedule(at=None, delay_minutes=None, reset=False):
    require(os.geteuid() == 0, 'Jalankan sebagai root.')
    existing = ''
    if TIMER_DROPIN.is_file() and not TIMER_DROPIN.is_symlink():
        existing = TIMER_DROPIN.read_text(encoding='utf-8')
    if reset:
        previous = TIMER_DROPIN.read_bytes() if TIMER_DROPIN.exists() else None
        if TIMER_DROPIN.exists() and not TIMER_DROPIN.is_file():
            fail('Drop-in jadwal timer bukan berkas biasa.')
        was_active = unit_active(TIMER_UNIT)
        if was_active:
            systemctl('stop', TIMER_UNIT, check=True, timeout=60)
        try:
            if TIMER_DROPIN.is_symlink() or TIMER_DROPIN.is_file():
                TIMER_DROPIN.unlink()
            touch_timer_stamp()
            systemctl('daemon-reload', check=True, timeout=60)
            if was_active:
                systemctl('start', TIMER_UNIT, check=True, timeout=60)
        except BaseException:
            if previous is not None:
                TIMER_DROPIN.parent.mkdir(parents=True, exist_ok=True)
                TIMER_DROPIN.write_bytes(previous)
                TIMER_DROPIN.chmod(0o644)
            touch_timer_stamp()
            systemctl('daemon-reload', check=False, timeout=60)
            if was_active:
                systemctl('start', TIMER_UNIT, check=False, timeout=60)
            raise
        result = {'reset': True, 'dropin': str(TIMER_DROPIN), 'active': unit_active(TIMER_UNIT)}
        print(json.dumps(result, indent=2))
        return result
    if at is None and delay_minutes is None:
        show = run(['systemctl', 'show', TIMER_UNIT, '-p', 'ActiveState', '-p', 'TimersCalendar',
                    '-p', 'RandomizedDelaySec', '-p', 'NextElapseUSecRealtime'], check=False, timeout=30)
        result = {'dropin': str(TIMER_DROPIN), 'dropin_text': existing,
                  'systemd': show.stdout.decode(errors='replace').strip().splitlines()}
        print(json.dumps(result, indent=2))
        return result
    if at is None:
        match = re.search(r'OnCalendar=\*-\*-\* (\d{2}):(\d{2}):00 UTC', existing)
        require(match is not None, 'Jadwal saat ini tidak terbaca; sertakan --at HH:MM.')
        at = match.group(1) + ':' + match.group(2)
    if delay_minutes is None:
        match = re.search(r'RandomizedDelaySec=(\d+)m', existing)
        delay_minutes = int(match.group(1)) if match else 5
    text = timer_dropin_text(at, delay_minutes)
    previous = TIMER_DROPIN.read_bytes() if TIMER_DROPIN.exists() else None
    if TIMER_DROPIN.is_symlink() or (TIMER_DROPIN.exists() and not TIMER_DROPIN.is_file()):
        fail('Drop-in jadwal timer bukan berkas biasa.')
    TIMER_DROPIN.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(TIMER_DROPIN.parent, 0o755)
    was_active = unit_active(TIMER_UNIT)
    if was_active:
        systemctl('stop', TIMER_UNIT, check=True, timeout=60)
    fd, temporary = tempfile.mkstemp(prefix='.schedule-', dir=TIMER_DROPIN.parent)
    try:
        os.fchmod(fd, 0o644)
        os.fchown(fd, 0, 0)
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, TIMER_DROPIN)
        try:
            touch_timer_stamp()
            systemctl('daemon-reload', check=True, timeout=60)
            if was_active:
                systemctl('start', TIMER_UNIT, check=True, timeout=60)
        except BaseException:
            if previous is None:
                TIMER_DROPIN.unlink(missing_ok=True)
            else:
                TIMER_DROPIN.write_bytes(previous)
                TIMER_DROPIN.chmod(0o644)
            touch_timer_stamp()
            systemctl('daemon-reload', check=False, timeout=60)
            if was_active:
                systemctl('start', TIMER_UNIT, check=False, timeout=60)
            raise
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
    result = {'at': at, 'delay_minutes': delay_minutes, 'dropin': str(TIMER_DROPIN),
              'active': unit_active(TIMER_UNIT), 'next': run(
                  ['systemctl', 'show', TIMER_UNIT, '-p', 'NextElapseUSecRealtime'], check=False, timeout=30
              ).stdout.decode(errors='replace').strip()}
    print(json.dumps(result, indent=2))
    return result


def cmd_trigger():
    require(os.geteuid() == 0, 'Jalankan sebagai root.')
    result = run(['systemctl', 'start', 'hera-state-backup.service'], check=False, timeout=7200)
    details = run(['systemctl', 'show', 'hera-state-backup.service', '-p', 'Result', '-p', 'ExecMainStatus',
                   '-p', 'ExecMainExitTimestamp'], check=False, timeout=30).stdout.decode(errors='replace').strip().splitlines()
    print(json.dumps({'service': 'hera-state-backup.service', 'returncode': result.returncode, 'details': details}, indent=2))
    require(result.returncode == 0, 'Layanan backup state gagal dijalankan.')


def cmd_offsite_copy(repo_root=DEFAULT_ROOT, snapshot='latest', keep=0):
    with state_lock():
        check_repo_root(repo_root)
        snap = select_snapshot(repo_root, snapshot)
        result = offsite_copy(repo_root, snap, keep)
        status = read_status()
        if status:
            previous = read_status()
            local_ok = bool(previous.get('local_ok', previous.get('ok', False)))
            local_error = previous.get('local_error')
            if local_ok:
                local_error = None
            update_status(local_ok=local_ok, local_error=local_error,
                          snapshot=snap, hostname=previous.get('hostname'), repo=str(repo_root), offsite=result)
        print(json.dumps(result, indent=2))
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description='Backup/restore state panel HeraPanel')
    parser.add_argument('--repo', default=str(DEFAULT_ROOT), help='direktori repositori state panel (default: %(default)s)')
    sub = parser.add_subparsers(dest='command', required=True)
    backup_parser = sub.add_parser('backup', help='hentikan layanan, buat snapshot Restic, lalu mulai ulang layanan')
    backup_parser.add_argument('--keep', type=int, default=0,
                               help='simpan N snapshot terbaru setelah backup (0 = semua)')
    sub.add_parser('list', help='tampilkan snapshot state panel')
    sub.add_parser('status', help='tampilkan status backup state panel terakhir')
    sub.add_parser('offsite-init', help='inisialisasi repositori Restic offsite dari konfigurasi /etc/hera')
    copy_parser = sub.add_parser('offsite-copy', help='salin satu snapshot lokal ke repositori offsite')
    copy_parser.add_argument('--snapshot', default='latest', help='ID snapshot atau latest')
    copy_parser.add_argument('--keep', type=int, default=0,
                             help='sisakan N snapshot terbaru di repositori offsite (0 = semua)')
    schedule_parser = sub.add_parser('schedule', help='tampilkan atau atur jadwal harian timer backup state (UTC)')
    schedule_parser.add_argument('--at', help='waktu harian UTC format HH:MM')
    schedule_parser.add_argument('--delay-minutes', type=int, help='delay acak 0-60 menit')
    schedule_parser.add_argument('--reset', action='store_true', help='hapus override dan kembali ke jadwal bawaan')
    sub.add_parser('trigger', help='jalankan hera-state-backup.service sekarang')
    restore_parser = sub.add_parser('restore', help='pulihkan state panel ke host ini (layanan dihentikan sementara)')
    restore_parser.add_argument('--snapshot', default='latest', help='ID snapshot atau latest')
    restore_parser.add_argument('--yes', action='store_true', help='lewati konfirmasi interaktif')
    restore_parser.add_argument('--keep-pre', type=int, default=1,
                                help='simpan N folder pre-restore terbaru setelah restore sukses (0 = semua)')
    args = parser.parse_args(argv)
    try:
        if args.command == 'backup':
            info = backup(args.repo, args.keep)
            if info.get('ok') is False:
                return 1
        elif args.command == 'list':
            cmd_list(args.repo)
        elif args.command == 'status':
            cmd_status()
        elif args.command == 'offsite-init':
            offsite_init()
        elif args.command == 'offsite-copy':
            cmd_offsite_copy(args.repo, args.snapshot, args.keep)
        elif args.command == 'schedule':
            cmd_schedule(args.at, args.delay_minutes, args.reset)
        elif args.command == 'trigger':
            cmd_trigger()
        else:
            restore(args.repo, args.snapshot, args.yes, args.keep_pre)
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        print(f'GALAT: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
