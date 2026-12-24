"""Per-site subdomain aliases under the site's own domain, stored root-only and rendered by both frontends."""
import json
import os
import re
import stat
import tempfile
from pathlib import Path

ROOT = Path('/etc/hera')
OWNER = 0
MAX_ALIASES = 10
NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')
HOST = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?')
DOMAIN = re.compile(r'[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?')
ERROR_REQUEST = 'Permintaan alias domain tidak valid.'
ERROR_STAGING = 'Alias domain belum didukung pada situs staging.'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_name(name):
    require(isinstance(name, str) and NAME.fullmatch(name) is not None, 'Identitas situs tidak valid.')
    return name


def path_for(name):
    return ROOT / (check_name(name) + '.domains.json')


def valid_alias(value, domain):
    if not isinstance(value, str) or not 3 <= len(value) <= 253 or value != value.lower():
        return False
    if not value.endswith('.' + domain) or value == domain:
        return False
    return all(HOST.fullmatch(label) is not None for label in value.split('.'))


def validate(domain, values):
    require(isinstance(domain, str) and DOMAIN.fullmatch(domain) is not None, 'Identitas situs tidak valid.')
    require(isinstance(values, list) and len(values) <= MAX_ALIASES, 'Maksimal 10 alias domain per situs.')
    out = []
    for value in values:
        require(valid_alias(value, domain),
                'Hostname alias harus berupa subdomain dari domain situs (huruf kecil, angka, titik, atau tanda hubung).')
        out.append(value)
    require(len(set(out)) == len(out), 'Alias domain duplikat.')
    return sorted(out)


def load(name, domain):
    path = path_for(name)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return []
    except OSError:
        raise ValueError('Berkas alias domain tidak aman.') from None
    try:
        with os.fdopen(fd, 'r', encoding='utf-8') as source:
            info = os.fstat(source.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_uid == OWNER and not info.st_mode & 0o077,
                    'Berkas alias domain tidak aman.')
            raw = source.read(65537)
        require(len(raw) <= 65536, 'Berkas alias domain terlalu besar.')
        return validate(domain, json.loads(raw))
    except (ValueError, json.JSONDecodeError, UnicodeError):
        raise ValueError('Berkas alias domain tidak valid.') from None


def save(name, domain, values):
    path = path_for(name)
    values = validate(domain, values)
    if not values:
        path.unlink(missing_ok=True)
        return []
    ROOT.mkdir(mode=0o755, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=ROOT)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump(values, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
    return values


def remove(name):
    path_for(name).unlink(missing_ok=True)
