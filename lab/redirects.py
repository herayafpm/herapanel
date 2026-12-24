"""Validated exact-path redirects for panel sites, stored root-only for the frontend."""
import json
import os
import re
import stat
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path('/etc/hera')
OWNER = 0
MAX_RULES = 50
NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')
PATH_CHARS = re.compile(r'(?:[A-Za-z0-9._~-]|%[0-9A-Fa-f]{2}|/)+')
TARGET_CHARS = re.compile(r'[A-Za-z0-9._~:/?#\[\]@!&()*+,=%-]+')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def path_for(name):
    require(isinstance(name, str) and NAME.fullmatch(name), 'Identitas situs tidak valid.')
    return ROOT / (name + '.redirects')


def valid_path(value, allow_root=False):
    if not isinstance(value, str) or len(value) > 200 or not value.startswith('/'):
        return False
    if value == '/':
        return allow_root
    return (not value.startswith('//') and PATH_CHARS.fullmatch(value) is not None
            and all(part not in ('', '.', '..') for part in value.split('/')[1:]))


def validate(rules):
    require(isinstance(rules, list) and len(rules) <= MAX_RULES,
            f'Maksimal {MAX_RULES} aturan pengalihan.')
    seen, out = set(), []
    for item in rules:
        require(isinstance(item, dict) and set(item) == {'from', 'to', 'status'},
                'Aturan pengalihan tidak valid.')
        source = item.get('from')
        require(isinstance(source, str) and len(source) <= 200 and source.startswith('/'),
                'Jalur sumber pengalihan tidak valid.')
        prefix = source.endswith('/*')
        if prefix:
            base = source[:-2]
            require(valid_path(base) and base != '/', 'Prefiks pengalihan tidak valid.')
            source = base + '/*'
        else:
            source = source if source == '/' else source.rstrip('/')
            require(valid_path(source), 'Jalur sumber pengalihan tidak valid.')
        target = item.get('to')
        require(isinstance(target, str) and 1 <= len(target) <= 500 and TARGET_CHARS.fullmatch(target) is not None,
                'Tujuan pengalihan tidak valid.')
        if prefix:
            require('?' not in target and '#' not in target,
                    'Tujuan prefiks tidak boleh memuat query atau fragmen.')
            if target.startswith('/'):
                require(valid_path(target.rstrip('/') or '/', allow_root=True), 'Tujuan pengalihan tidak valid.')
            else:
                require(target.startswith(('http://', 'https://')), 'Tujuan pengalihan tidak valid.')
                parsed = urlsplit(target)
                require(parsed.scheme in ('http', 'https') and bool(parsed.netloc)
                        and not parsed.username and not parsed.password, 'Tujuan pengalihan tidak valid.')
        elif target.startswith('/'):
            path = target.split('?', 1)[0].split('#', 1)[0]
            require(valid_path(path, allow_root=True), 'Tujuan pengalihan tidak valid.')
        else:
            require(target.startswith(('http://', 'https://')), 'Tujuan pengalihan tidak valid.')
            parsed = urlsplit(target)
            require(parsed.scheme in ('http', 'https') and bool(parsed.netloc)
                    and not parsed.username and not parsed.password, 'Tujuan pengalihan tidak valid.')
        require(type(item.get('status')) is int and item['status'] in (301, 302),
                'Status pengalihan harus 301 atau 302.')
        require(source not in seen, 'Jalur sumber pengalihan duplikat.')
        seen.add(source)
        out.append({'from': source, 'to': target, 'status': item['status']})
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
                    'Berkas pengalihan tidak aman.')
            raw = source.read(65537)
        require(len(raw) <= 65536, 'Berkas pengalihan terlalu besar.')
        return validate(json.loads(raw))
    except (ValueError, json.JSONDecodeError):
        raise ValueError('Berkas pengalihan tidak valid.') from None


def save(name, rules):
    path = path_for(name)
    rules = validate(rules)
    ROOT.mkdir(mode=0o755, parents=True, exist_ok=True)
    if not rules:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    else:
        fd, temporary = tempfile.mkstemp(prefix=name + '.', suffix='.tmp', dir=ROOT)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as out:
                json.dump(rules, out, ensure_ascii=False)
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
    return rules
