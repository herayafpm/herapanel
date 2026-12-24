"""Password protection for site directories (rendered for Nginx and OpenLiteSpeed).

Rules and hashed users live in a root-only file. A root:hera-nginx htpasswd derived from it is read by the frontend
(Nginx `auth_basic` or OpenLiteSpeed `realm`). Plain passwords are never stored; an existing user keeps its hash
when the form leaves the password blank.
"""
import json
import os
import re
import stat
import tempfile
from pathlib import Path

import stagingauth

ROOT = Path('/etc/hera')
OWNER = 0
MAX_PATHS = 30
MAX_USERS = 20
NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')
USER = re.compile(r'[a-z0-9][a-z0-9._-]{0,31}')
SEGMENT = re.compile(r'[A-Za-z0-9._~-]+')
HASH = re.compile(r'\$6\$[A-Za-z0-9./]{1,16}\$[A-Za-z0-9./]{20,120}')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_name(name):
    require(isinstance(name, str) and NAME.fullmatch(name), 'Identitas situs tidak valid.')
    return name


def path_for(name):
    return ROOT / (check_name(name) + '.protect')


def htpasswd(name):
    return stagingauth.ROOT / (check_name(name) + '.protect.htpasswd')


def valid_path(value, allow_root=True):
    if not isinstance(value, str) or not 1 <= len(value) <= 200 or not value.startswith('/'):
        return False
    if value == '/':
        return allow_root
    if '//' in value or value.endswith('/') or value.startswith('//'):
        return False
    return all(SEGMENT.fullmatch(part) and part not in ('.', '..') for part in value.split('/')[1:])


def validate_paths(paths):
    require(isinstance(paths, list) and len(paths) <= MAX_PATHS,
            f'Maksimal {MAX_PATHS} folder terlindungi per situs.')
    out = []
    for value in paths:
        require(isinstance(value, str), 'Jalur folder harus diawali / tanpa spasi atau ..')
        value = value.strip()
        if value != '/':
            value = value.rstrip('/')
        require(valid_path(value), 'Jalur folder harus diawali / tanpa spasi atau ..')
        out.append(value)
    require(len(set(out)) == len(out), 'Jalur folder duplikat.')
    return sorted(out)


def validate_users(users):
    require(isinstance(users, list) and len(users) <= MAX_USERS,
            f'Maksimal {MAX_USERS} pengguna per situs.')
    out, seen = [], set()
    for item in users:
        require(isinstance(item, dict) and set(item) == {'name', 'hash'}, 'Data pengguna tidak valid.')
        name, digest = item['name'], item['hash']
        require(isinstance(name, str) and USER.fullmatch(name), 'Nama pengguna 1–32 huruf kecil, angka, titik, - atau _.')
        require(name not in seen, 'Nama pengguna duplikat.')
        require(isinstance(digest, str) and len(digest) <= 160 and HASH.fullmatch(digest) is not None,
                'Hash kata sandi pengguna tidak valid.')
        seen.add(name)
        out.append(dict(name=name, hash=digest))
    return sorted(out, key=lambda item: item['name'])


def validate(config):
    require(isinstance(config, dict) and set(config) == {'paths', 'users'}, 'Data perlindungan folder tidak valid.')
    return dict(paths=validate_paths(config['paths']), users=validate_users(config['users']))


def empty():
    return dict(paths=[], users=[])


def load(name):
    path = path_for(name)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return empty()
    try:
        with os.fdopen(fd, 'r', encoding='utf-8') as source:
            info = os.fstat(source.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_uid == OWNER and not info.st_mode & 0o077,
                    'Berkas perlindungan folder tidak aman.')
            raw = source.read(65537)
        require(len(raw) <= 65536, 'Berkas perlindungan folder terlalu besar.')
        return validate(json.loads(raw))
    except (ValueError, json.JSONDecodeError):
        raise ValueError('Berkas perlindungan folder tidak valid.') from None


def public(config):
    return dict(paths=config['paths'], users=[item['name'] for item in config['users']])


def build(payload, previous):
    require(isinstance(payload, dict) and set(payload) == {'paths', 'users'},
            'Permintaan perlindungan folder tidak valid.')
    paths = validate_paths(payload['paths'])
    require(isinstance(payload['users'], list) and len(payload['users']) <= MAX_USERS,
            f'Maksimal {MAX_USERS} pengguna per situs.')
    existing = {item['name']: item['hash'] for item in previous['users']}
    users, seen = [], set()
    for item in payload['users']:
        require(isinstance(item, dict) and 'name' in item and set(item) <= {'name', 'password'},
                'Data pengguna tidak valid.')
        name, password = item['name'], item.get('password')
        require(isinstance(name, str) and USER.fullmatch(name),
                'Nama pengguna 1–32 huruf kecil, angka, titik, - atau _.')
        require(name not in seen, 'Nama pengguna duplikat.')
        seen.add(name)
        if password is None or password == '':
            require(name in existing, 'Kata sandi wajib untuk pengguna baru.')
            digest = existing[name]
        else:
            require(isinstance(password, str) and 8 <= len(password.encode('utf-8')) <= 128
                    and all(ord(char) >= 32 and ord(char) != 127 for char in password),
                    'Kata sandi 8–128 byte tanpa karakter kontrol.')
            digest = stagingauth.hash_password(password)
        users.append(dict(name=name, hash=digest))
    require(not paths or users, 'Tambahkan minimal satu pengguna untuk folder terlindungi.')
    return validate(dict(paths=paths, users=users))


def _write_config(path, config):
    if not config['paths'] and not config['users']:
        path.unlink(missing_ok=True)
        return
    ROOT.mkdir(mode=0o755, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=ROOT)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump(config, out, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def save(name, config):
    config = validate(config)
    path = path_for(name)
    target = htpasswd(name)
    _write_config(path, config)
    if config['users']:
        body = ''.join(f"{item['name']}:{item['hash']}\n" for item in config['users'])
        stagingauth.write_private(target, body)
    else:
        target.unlink(missing_ok=True)
    directory = os.open(ROOT, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return config


def remove(name):
    path_for(name).unlink(missing_ok=True)
    htpasswd(name).unlink(missing_ok=True)
