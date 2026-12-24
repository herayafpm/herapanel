"""Per-site IP block list rendered as Nginx deny rules or OpenLiteSpeed accessControl entries."""
import ipaddress
import json
import os
import re
import stat
import tempfile
from pathlib import Path

ROOT = Path('/etc/hera')
OWNER = 0
MAX_RULES = 50
NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def path_for(name):
    require(isinstance(name, str) and NAME.fullmatch(name), 'Identitas situs tidak valid.')
    return ROOT / (name + '.ips')


def validate(entries):
    require(isinstance(entries, list) and len(entries) <= MAX_RULES,
            f'Maksimal {MAX_RULES} aturan alamat IP per situs.')
    out = []
    for value in entries:
        require(isinstance(value, str) and 1 <= len(value.strip()) <= 64, 'Alamat IP atau CIDR tidak valid.')
        value = value.strip()
        require('%' not in value and ' ' not in value, 'Alamat IP atau CIDR tidak valid.')
        try:
            network = ipaddress.ip_network(value, strict=False)
        except ValueError:
            raise ValueError('Alamat IP atau CIDR tidak valid.') from None
        require(network.version in (4, 6), 'Alamat IP atau CIDR tidak valid.')
        probe = ipaddress.ip_address('127.0.0.1' if network.version == 4 else '::1')
        require(probe not in network,
                'Alamat 127.0.0.1 dan ::1 tidak dapat diblokir karena dipakai probe agen.')
        out.append(str(network))
    require(len(set(out)) == len(out), 'Aturan alamat IP duplikat.')
    return out


def load(name):
    path = path_for(name)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return []
    try:
        with os.fdopen(fd, 'r', encoding='utf-8') as source:
            info = os.fstat(source.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_uid == OWNER and not info.st_mode & 0o077,
                    'Berkas aturan IP tidak aman.')
            raw = source.read(65537)
        require(len(raw) <= 65536, 'Berkas aturan IP terlalu besar.')
        return validate(json.loads(raw))
    except (ValueError, json.JSONDecodeError):
        raise ValueError('Berkas aturan IP tidak valid.') from None


def save(name, entries):
    path = path_for(name)
    entries = validate(entries)
    if not entries:
        path.unlink(missing_ok=True)
    else:
        ROOT.mkdir(mode=0o755, parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=ROOT)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as out:
                json.dump(entries, out)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, path)
        except BaseException:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise
    directory = os.open(ROOT, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return entries


def remove(name):
    path_for(name).unlink(missing_ok=True)
