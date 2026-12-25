"""Per-site PHP-FPM limits, stored root-only and applied to the site's runtime pool."""
import json
import os
import re
import sqlite3
import stat
import tempfile
from pathlib import Path

ROOT = Path('/var/lib/hera-agent')
OWNER = 0
NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')
FIELDS = {
    'memory_limit': (32, 1024),
    'upload_max_filesize': (1, 512),
    'post_max_size': (1, 512),
    'max_execution_time': (10, 300),
}
VERSIONS = ('8.2', '8.3', '8.4', '8.5')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def defaults(version='8.3'):
    version = version if version in VERSIONS else '8.3'
    return dict(version=version, memory_limit=64, upload_max_filesize=8, post_max_size=8, max_execution_time=30)


def enabled_versions(db=None):
    if db is not None:
        try:
            rows = db.execute("SELECT version FROM php_versions WHERE enabled=1 ORDER BY version").fetchall()
            found = tuple(row[0] for row in rows if row[0] in VERSIONS)
            if found:
                return found
        except sqlite3.Error:
            pass
    return VERSIONS


def version_enabled(db, version):
    if version not in VERSIONS:
        return False
    try:
        row = db.execute("SELECT enabled FROM php_versions WHERE version=?", (version,)).fetchone()
    except sqlite3.Error:
        return True
    return True if row is None else bool(row[0])


def validate(settings):
    require(isinstance(settings, dict) and set(settings) == set(FIELDS) | {'version'}, 'Konfigurasi PHP tidak valid.')
    require(settings['version'] in VERSIONS, 'Versi PHP tidak didukung.')
    out = {'version': settings['version']}
    for key, (low, high) in FIELDS.items():
        value = settings[key]
        require(type(value) is int and low <= value <= high, f'Nilai {key} harus {low}–{high}.')
        out[key] = value
    require(out['post_max_size'] >= out['upload_max_filesize'],
            'post_max_size harus sama atau lebih besar dari upload_max_filesize.')
    return out


def path_for(name):
    require(isinstance(name, str) and NAME.fullmatch(name) is not None, 'Identitas situs tidak valid.')
    return ROOT / (name + '.php.json')


def load(name, fallback_version='8.3'):
    path = path_for(name)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return defaults(fallback_version)
    try:
        with os.fdopen(fd, 'r', encoding='utf-8') as source:
            info = os.fstat(source.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_uid == OWNER and not info.st_mode & 0o077,
                    'Berkas konfigurasi PHP tidak aman.')
            raw = source.read(65537)
        require(len(raw) <= 65536, 'Berkas konfigurasi PHP terlalu besar.')
        return validate(json.loads(raw))
    except (ValueError, json.JSONDecodeError):
        raise ValueError('Berkas konfigurasi PHP tidak valid.') from None


def save(name, settings):
    path = path_for(name)
    settings = validate(settings)
    if settings == defaults(settings['version']):
        path.unlink(missing_ok=True)
    else:
        ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=name + '.', suffix='.php.tmp', dir=ROOT)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as out:
                json.dump(settings, out)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, path)
        except BaseException:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise
    return settings


def fpm_lines(settings):
    settings = validate(settings)
    return (f"php_admin_value[memory_limit] = {settings['memory_limit']}M\n"
            f"php_admin_value[upload_max_filesize] = {settings['upload_max_filesize']}M\n"
            f"php_admin_value[post_max_size] = {settings['post_max_size']}M\n"
            f"php_admin_value[max_execution_time] = {settings['max_execution_time']}\n")
