"""Bounded tails and bandwidth summaries of per-site logs for admin diagnostics."""
import gzip
import grp
import os
import pwd
import re
import stat
import subprocess
import tempfile
from pathlib import Path

ROOT = Path('/var/log/hera-sites')
SITES = Path('/srv/hera/sites')
ROTATE = Path('/etc/logrotate.d/hera-sites')
FRONTEND = 'hera-nginx'
MAX_BYTES = 65536
NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')
KINDS = ('access', 'error', 'php')
SUMMARY_FILES = 6
SUMMARY_BYTES = 32 * 1024 * 1024
SUMMARY_LINES = 200000
ACCESS_LINE = re.compile(rb'^\S+ \S+ \S+ \[[^\]]+\] ".*" ([0-9]{3}) ([0-9]+)(?: |\r?$)')
STAMP = re.compile(rb'^\S+ \S+ \S+ \[\d{2}/([A-Za-z]{3})/(\d{4}):')
MONTHS = {name: f'{index:02d}' for index, name in enumerate(
    (b'Jan', b'Feb', b'Mar', b'Apr', b'May', b'Jun', b'Jul', b'Aug', b'Sep', b'Oct', b'Nov', b'Dec'), 1)}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def path_for(site, kind):
    name = site.get('linux_user') if isinstance(site, dict) else None
    require(isinstance(name, str) and NAME.fullmatch(name) is not None, 'Identitas situs tidak valid.')
    require(kind in KINDS, 'Jenis log tidak valid.')
    if kind == 'php':
        require(site.get('volume') == str(SITES / name), 'Volume situs tidak valid.')
        return Path(site['volume']) / 'php-errors.log'
    return ROOT / (name + ('.access.log' if kind == 'access' else '.error.log'))


def tail(path, limit=MAX_BYTES):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return dict(text='', size=0, truncated=False)
    except OSError:
        raise ValueError('Log situs tidak dapat dibaca.') from None
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode), 'Log situs harus berupa berkas biasa.')
        size = info.st_size
        start = max(0, size - limit)
        os.lseek(fd, start, os.SEEK_SET)
        remaining, chunks = size - start, []
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw, truncated = b''.join(chunks), start > 0
        if truncated:
            newline = raw.find(b'\n')
            if newline >= 0:
                raw = raw[newline + 1:]
        return dict(text=raw.decode('utf-8', 'replace'), size=size, truncated=truncated)
    finally:
        os.close(fd)


def _rotation(name, prefix):
    rest = name[len(prefix):]
    if rest == '':
        return 0
    match = re.fullmatch(r'\.([1-9][0-9]?)(?:\.gz)?', rest)
    return int(match[1]) if match else None


def summary(name):
    """Count requests, sent bytes and error responses in the saved access logs (current and rotated)."""
    require(isinstance(name, str) and NAME.fullmatch(name) is not None, 'Identitas situs tidak valid.')
    prefix = name + '.access.log'
    files = []
    for path in ROOT.glob(prefix + '*'):
        rotation = _rotation(path.name, prefix)
        if rotation is not None:
            files.append((rotation, path))
    totals = dict(requests=0, bytes=0, errors=0, truncated=False)
    consumed = seen = 0
    for _, path in sorted(files)[:SUMMARY_FILES]:
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            continue
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                os.close(fd)
                continue
            with os.fdopen(fd, 'rb') as raw:
                stream = gzip.GzipFile(fileobj=raw) if path.name.endswith('.gz') else raw
                try:
                    for line in stream:
                        consumed += len(line)
                        seen += 1
                        match = ACCESS_LINE.match(line)
                        if match:
                            status, sent = int(match[1]), int(match[2])
                            totals['requests'] += 1
                            totals['bytes'] += sent
                            if status >= 400:
                                totals['errors'] += 1
                        if seen >= SUMMARY_LINES or consumed >= SUMMARY_BYTES:
                            totals['truncated'] = True
                            break
                finally:
                    if stream is not raw:
                        stream.close()
        except (OSError, EOFError):
            continue
        if totals['truncated']:
            break
    return totals


def monthly(name):
    """Requests, sent bytes and errors grouped by YYYY-MM from the saved access logs, with the same bounds."""
    require(isinstance(name, str) and NAME.fullmatch(name) is not None, 'Identitas situs tidak valid.')
    prefix = name + '.access.log'
    files = []
    for path in ROOT.glob(prefix + '*'):
        rotation = _rotation(path.name, prefix)
        if rotation is not None:
            files.append((rotation, path))
    totals, consumed, seen, truncated = {}, 0, 0, False
    for _, path in sorted(files)[:SUMMARY_FILES]:
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            continue
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                os.close(fd)
                continue
            with os.fdopen(fd, 'rb') as raw:
                stream = gzip.GzipFile(fileobj=raw) if path.name.endswith('.gz') else raw
                try:
                    for line in stream:
                        consumed += len(line)
                        seen += 1
                        match = ACCESS_LINE.match(line)
                        stamp = STAMP.match(line)
                        month = MONTHS.get(stamp[1]) if stamp else None
                        if match and month is not None:
                            key = stamp[2].decode('ascii') + '-' + month
                            bucket = totals.setdefault(key, dict(requests=0, bytes=0, errors=0))
                            status, sent = int(match[1]), int(match[2])
                            bucket['requests'] += 1
                            bucket['bytes'] += sent
                            if status >= 400:
                                bucket['errors'] += 1
                        if seen >= SUMMARY_LINES or consumed >= SUMMARY_BYTES:
                            truncated = True
                            break
                finally:
                    if stream is not raw:
                        stream.close()
        except (OSError, EOFError):
            continue
        if truncated:
            break
    return totals, truncated


def read(site, kind):
    result = dict(kind=kind, **tail(path_for(site, kind)))
    if kind == 'access':
        result['summary'] = summary(site['linux_user'])
    return result


def remove(name):
    require(isinstance(name, str) and NAME.fullmatch(name) is not None, 'Identitas situs tidak valid.')
    for suffix in ('.access.log', '.error.log'):
        for path in ROOT.glob(name + suffix + '*'):
            if path.is_file() and not path.is_symlink():
                path.unlink(missing_ok=True)


def prepare():
    """Create the log directory and rotation policy owned by the Nginx frontend."""
    try:
        account = pwd.getpwnam(FRONTEND)
        group = grp.getgrgid(account.pw_gid)
    except KeyError:
        return False
    if account.pw_uid == 0:
        raise ValueError('Akun frontend tidak valid.')
    subprocess.run(['install', '-d', '-o', str(account.pw_uid), '-g', str(group.gr_gid),
                    '-m', '0750', str(ROOT)], check=True)
    config = f"""{ROOT}/*.log {{
    size 5M
    rotate 4
    missingok
    notifempty
    compress
    delaycompress
    copytruncate
    su {account.pw_name} {group.gr_name}
}}
"""
    if not ROTATE.exists() or ROTATE.read_text() != config:
        fd, temporary = tempfile.mkstemp(prefix='hera-sites.', suffix='.tmp', dir=ROTATE.parent)
        try:
            os.fchmod(fd, 0o644)
            with os.fdopen(fd, 'w', encoding='utf-8') as out:
                out.write(config)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, ROTATE)
        except BaseException:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise
    return True
