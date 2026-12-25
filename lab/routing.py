"""Per-site fallback routing for the generic PHP front controller.

The fallback is either `404` (no fallback) or a safe .php path relative to the
site's document root, defaulting to `index.php`. It is stored root-only under
/etc/hera so the site user cannot change panel rendering.
"""
import json
import os
import re
import stat
import tempfile
from pathlib import Path

ROOT = Path('/etc/hera')
OWNER = 0
DEFAULT = 'index.php'
NONE = '404'
NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')
PART = re.compile(r'[A-Za-z0-9_@+-][A-Za-z0-9._@+-]{0,179}')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def validate(value):
    require(isinstance(value, str) and 1 <= len(value) <= 200, 'Fallback routing tidak valid.')
    if value == NONE:
        return value
    require(value == value.strip() and not value.startswith('/') and '\\' not in value
            and not value.startswith('.') and '..' not in value, 'Fallback routing tidak valid.')
    parts = value.split('/')
    require(all(PART.fullmatch(part) for part in parts), 'Fallback routing tidak valid.')
    require(parts[-1].lower().endswith('.php'), 'Fallback harus berkas .php relatif atau 404.')
    return value


def check_name(name):
    require(isinstance(name, str) and NAME.fullmatch(name), 'Identitas situs tidak valid.')
    return name


def path_for(name):
    return ROOT / (check_name(name) + '.routing')


def load(name):
    path = path_for(name)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return DEFAULT
    try:
        with os.fdopen(fd, 'r', encoding='utf-8') as source:
            info = os.fstat(source.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_uid == OWNER and not info.st_mode & 0o077,
                    'Berkas fallback routing tidak aman.')
            raw = source.read(4097)
        require(len(raw) <= 4096, 'Berkas fallback routing terlalu besar.')
        data = json.loads(raw)
        require(isinstance(data, dict) and set(data) == {'fallback'}, 'Berkas fallback routing tidak valid.')
        return validate(data['fallback'])
    except (ValueError, json.JSONDecodeError):
        raise ValueError('Berkas fallback routing tidak valid.') from None


def save(name, value):
    value = validate(value)
    path = path_for(name)
    if value == DEFAULT:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    else:
        ROOT.mkdir(mode=0o755, parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=name + '.', suffix='.tmp', dir=ROOT)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as out:
                json.dump({'fallback': value}, out, ensure_ascii=False)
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
    return value
