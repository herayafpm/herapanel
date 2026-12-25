"""Additional per-site database state validation and SQL lifecycle."""
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import dbextra

dbextra.OWNER = os.geteuid()


def rejected(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise AssertionError(f'accepted invalid arguments: {args!r}')


site = {'linux_user': 'hp_panel_7', 'database': 'hp_panel_7', 'dbsock': '/tmp/test.sock'}
assert dbextra.database_name(site) == 'hp_panel_7'
rejected(dbextra.database_name, {'linux_user': 'hp_panel_7', 'database': 'other'})
rejected(dbextra.database_name, None)
assert dbextra.full_name('hp_panel_7', 'shop') == 'hp_panel_7_shop'
assert dbextra.suffix_of('hp_panel_7', 'hp_panel_7_shop') == 'shop'
for bad in ['', 'Bad', '1app', 'a-b', 'a' * 13, None]:
    rejected(dbextra.validate_suffix, bad)
for bad_name in ['hp_panel_0', '../x', None]:
    rejected(dbextra.path_for, bad_name)
rejected(dbextra.suffix_of, 'hp_panel_7', 'hp_panel_8_shop')
rejected(dbextra.validate_state, ['app', 'app'])
rejected(dbextra.validate_state, ['Bad'])
rejected(dbextra.validate_state, ['a'] * 6)
assert dbextra.validate_state(['b', 'a']) == ['a', 'b']

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    dbextra.ROOT = root
    name = 'hp_panel_7'
    assert dbextra.load(name) == [] and dbextra.names(name) == []
    assert dbextra.list_databases(site) == []
    calls = []
    import dbusers
    original_sql = dbextra.sql
    original_dbusers_query = dbusers.query
    dbextra.sql = lambda statement, sock: calls.append((statement, sock)) or []
    dbusers.query = lambda statement, sock: []
    try:
        created = dbextra.create(site, {'suffix': 'shop'})
        assert created == [{'suffix': 'shop', 'name': 'hp_panel_7_shop'}], created
        path = dbextra.path_for(name)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600 and path.stat().st_uid == os.geteuid()
        assert 'CREATE DATABASE `hp_panel_7_shop`' in calls[-1][0] and "GRANT ALL PRIVILEGES ON `hp_panel_7_shop`.* TO 'hp_panel_7'@'localhost'" in calls[-1][0]
        rejected(dbextra.create, site, {'suffix': 'shop'})
        rejected(dbextra.create, site, {'suffix': 'Bad'})
        rejected(dbextra.create, site, {'suffix': 'shop', 'extra': 1})
        for suffix in ('two', 'three', 'four', 'five'):
            dbextra.create(site, {'suffix': suffix})
        assert len(dbextra.list_databases(site)) == 5
        rejected(dbextra.create, site, {'suffix': 'six'})
        removed = dbextra.delete(site, {'suffix': 'shop'})
        assert len(removed) == 4 and 'DROP DATABASE IF EXISTS `hp_panel_7_shop`' in calls[-1][0]
        rejected(dbextra.delete, site, {'suffix': 'shop'})
        # A failed DROP restores the state file so the panel can retry.
        before = dbextra.load(name)
        backup_sql = dbextra.sql
        def failing(statement, sock):
            if statement.startswith('DROP DATABASE'):
                raise ValueError('db down')
            return []
        dbextra.sql = failing
        rejected(dbextra.delete, site, {'suffix': 'two'})
        assert dbextra.load(name) == before
        dbextra.sql = backup_sql
        assert dbextra.drop_all(site, '/tmp/test.sock') == 4
        assert all('DROP DATABASE IF EXISTS' in stmt for stmt, _ in calls[-1:])
        assert dbextra.drop_all(name, '/tmp/test.sock') == 4
        assert dbextra.grant('hp_panel_7', 'hp_panel_7_two', '/tmp/test.sock') is None
        rejected(dbextra.grant, 'hp_panel_7', 'hp_panel_8_two', '/tmp/test.sock')
    finally:
        dbextra.sql = original_sql
        dbusers.query = original_dbusers_query
    dbextra.write_state(name, ['app'])
    path = dbextra.path_for(name)
    path.chmod(0o644)
    rejected(dbextra.load, name)
    path.chmod(0o600)
    path.write_text(json.dumps(['Bad']))
    rejected(dbextra.load, name)
    path.write_text('[]')
    real = root / 'real.json'
    real.write_text(json.dumps(['app']))
    path.unlink()
    path.symlink_to(real)
    rejected(dbextra.load, name)
    path.unlink()
    assert dbextra.write_state(name, []) == [] and not path.exists()
print('dbextra OK')
