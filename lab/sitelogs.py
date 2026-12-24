"""Bounded tails of per-site access, error and PHP logs for admin diagnostics."""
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


def read(site, kind):
    result = tail(path_for(site, kind))
    return dict(kind=kind, **result)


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
