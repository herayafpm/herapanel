"""Per-site PHP-FPM configuration validation and private storage."""
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import phpconfig


def rejected(value):
    try:
        phpconfig.validate(value)
    except ValueError:
        return
    raise AssertionError(f'accepted invalid PHP settings: {value!r}')


assert phpconfig.defaults() == dict(version='8.3', memory_limit=64, upload_max_filesize=8, post_max_size=8, max_execution_time=30)
assert phpconfig.defaults('8.4') == dict(version='8.4', memory_limit=64, upload_max_filesize=8, post_max_size=8, max_execution_time=30)
assert phpconfig.defaults('8.2')['version'] == '8.2' and phpconfig.defaults('8.5')['version'] == '8.5'
assert phpconfig.defaults('9.9')['version'] == '8.3'
db = sqlite3.connect(':memory:')
db.execute('CREATE TABLE php_versions(version TEXT PRIMARY KEY, enabled INTEGER NOT NULL)')
db.execute("INSERT INTO php_versions VALUES('8.2',0),('8.3',1),('8.4',0),('8.5',0)")
assert phpconfig.enabled_versions(db) == ('8.3',)
assert phpconfig.version_enabled(db, '8.3') and not phpconfig.version_enabled(db, '8.4')
assert not phpconfig.version_enabled(db, '8.2') and not phpconfig.version_enabled(db, '8.5')
empty = sqlite3.connect(':memory:')
assert phpconfig.enabled_versions(empty) == phpconfig.VERSIONS
assert phpconfig.version_enabled(empty, '8.4')
good = dict(version='8.3', memory_limit=128, upload_max_filesize=16, post_max_size=20, max_execution_time=60)
assert phpconfig.validate(good) == good
assert phpconfig.validate(dict(good, version='8.4'))['version'] == '8.4'
assert phpconfig.validate(dict(good, version='8.2'))['version'] == '8.2'
assert phpconfig.validate(dict(good, version='8.5'))['version'] == '8.5'
lines = phpconfig.fpm_lines(good)
assert 'php_admin_value[memory_limit] = 128M\n' in lines
assert 'php_admin_value[upload_max_filesize] = 16M\n' in lines
assert 'php_admin_value[post_max_size] = 20M\n' in lines
assert 'php_admin_value[max_execution_time] = 60\n' in lines
for bad in [
    None, {}, dict(good, extra=1), dict(good, version='8.1'), dict(good, version=8.4),
    dict(good, memory_limit=True), dict(good, memory_limit='64'),
    dict(good, memory_limit=31), dict(good, memory_limit=1025),
    dict(good, upload_max_filesize=0), dict(good, upload_max_filesize=513),
    dict(good, post_max_size=0), dict(good, post_max_size=513),
    dict(good, upload_max_filesize=32, post_max_size=16),
    dict(good, max_execution_time=9), dict(good, max_execution_time=301),
    {key: value for key, value in good.items() if key != 'memory_limit'},
]:
    rejected(bad)

with tempfile.TemporaryDirectory() as tmp:
    phpconfig.ROOT = Path(tmp)
    phpconfig.OWNER = os.geteuid()
    name = 'hp_panel_7'
    assert phpconfig.load(name) == phpconfig.defaults()
    assert phpconfig.load(name, '8.4') == phpconfig.defaults('8.4')
    assert phpconfig.save(name, good) == good and phpconfig.load(name) == good
    path = phpconfig.path_for(name)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and path.stat().st_uid == os.geteuid()
    assert json.loads(path.read_text()) == good
    # Defaults remove the override file so a fresh setup and a reset behave the same.
    assert phpconfig.save(name, phpconfig.defaults()) == phpconfig.defaults()
    assert not path.exists() and phpconfig.load(name) == phpconfig.defaults()
    assert phpconfig.save(name, phpconfig.defaults('8.4')) == phpconfig.defaults('8.4')
    assert not path.exists()
    phpconfig.save(name, good)
    path.chmod(0o644)
    try:
        phpconfig.load(name)
    except ValueError:
        pass
    else:
        raise AssertionError('world-readable PHP config was accepted')
    path.chmod(0o600)
    path.write_text('{"memory_limit": 64}')
    try:
        phpconfig.load(name)
    except ValueError:
        pass
    else:
        raise AssertionError('partial PHP config was accepted')
    path.unlink()
    real = Path(tmp) / 'real.json'
    real.write_text(json.dumps(good))
    path.symlink_to(real)
    try:
        phpconfig.load(name)
    except (ValueError, OSError):
        pass
    else:
        raise AssertionError('symlinked PHP config was accepted')
print('phpconfig OK')
