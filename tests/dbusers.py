"""Validation and SQL statements for per-site MariaDB users, with the database faked."""
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import dbusers


def rejected(fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except ValueError:
        return
    raise AssertionError(f'accepted invalid arguments: {args!r}')


site = {'linux_user': 'hp_panel_7', 'database': 'hp_panel_7', 'dbsock': '/run/hera-db/mariadb.sock'}
rejected(dbusers.database_name, {'linux_user': 'hp_panel_7', 'database': 'other'})
rejected(dbusers.database_name, {'linux_user': '../x'})
for bad in ['', 'App', '1app', 'a b', 'a-b', 'a' * 17, None, 5]:
    rejected(dbusers.validate_suffix, bad)
assert dbusers.validate_suffix('app_1') == 'app_1'
assert dbusers.full_name('hp_panel_7', 'app') == 'hp_panel_7_app'
assert dbusers.escaped_password("rahasia'\\123", True) == "rahasia\\'\\\\123"
assert dbusers.escaped_password('', False) is None
rejected(dbusers.escaped_password, '', True)
rejected(dbusers.escaped_password, 'pendek', True)
rejected(dbusers.escaped_password, 'baris\nbaru123', True)

state = {}
calls = []


def fake_query(statement, sock):
    calls.append(statement)
    if statement.startswith('SELECT User, Password'):
        return [f"{user['name']}\t{user['hash']}" for user in state.get(sock, {}).values()]
    if statement.startswith('SELECT User FROM'):
        return [user['name'] for user in state.get(sock, {}).values()]
    grants = __import__('re').fullmatch(r"SHOW GRANTS FOR '([^']+)'@'localhost'", statement)
    if grants:
        user = state[sock][grants[1]]
        rights = 'SELECT' if user['privilege'] == 'read' else 'SELECT, INSERT, UPDATE, DELETE'
        return [f"GRANT {rights} ON `{user.get('db', 'hp_panel_7')}`.* TO `{user['name']}`@`localhost`"]
    for line in statement.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith('CREATE USER '):
            name = line.split("'")[1]
            password_hash = '*OLDHASH' if 'IDENTIFIED BY PASSWORD' in line else '*HASH'
            if 'IDENTIFIED BY PASSWORD' in line:
                password_hash = line.split("IDENTIFIED BY PASSWORD '", 1)[1].split("'", 1)[0]
            else:
                password_hash = '*' + 'A' * 40
            state.setdefault(sock, {})[name] = {'name': name, 'hash': password_hash, 'privilege': 'read'}
        elif line.startswith('GRANT '):
            rights, rest = line[6:].split(' ON ', 1)
            name = rest.split("TO '")[1].split("'")[0]
            target = sock if line.endswith(';') else sock
            user = state.setdefault(sock, {}).get(name)
            if user:
                user['privilege'] = 'write' if 'INSERT' in rights else 'read'
        elif line.startswith('DROP USER IF EXISTS '):
            name = line.split("'")[1]
            state.get(sock, {}).pop(name, None)
    return []


dbusers.query = fake_query
other = 'hp_panel_7_manual'
state['/run/hera-db/mariadb.sock'] = {
    'hp_panel_7': {'name': 'hp_panel_7', 'hash': '', 'privilege': 'read'},
    'hp_panel_70_x': {'name': 'hp_panel_70_x', 'hash': '', 'privilege': 'read'},
    other: {'name': other, 'hash': '*BAD', 'privilege': 'write'},
}
assert dbusers.list_users(site) == [dict(name=other, suffix='manual', privilege='write')]
assert dbusers.list_users({'linux_user': 'hp_panel_7', 'database': 'hp_panel_7'})[0]['name'] == other

created = dbusers.save(site, dict(suffix='app', password="rahasia'123456", privilege='write'))
assert created == [dict(name='hp_panel_7_app', suffix='app', privilege='write'),
                   dict(name=other, suffix='manual', privilege='write')]
created_sql = next(statement for statement in reversed(calls) if 'CREATE USER' in statement)
assert "IDENTIFIED BY 'rahasia\\'123456'" in created_sql
assert "GRANT SELECT, INSERT, UPDATE, DELETE ON `hp_panel_7`.* TO 'hp_panel_7_app'@'localhost';" in created_sql

# Updating without a password keeps the hash; changing privilege only updates grants.
updated = dbusers.save(site, dict(suffix='app', password='', privilege='read'))
assert any(item == dict(name='hp_panel_7_app', suffix='app', privilege='read') for item in updated)
update_sql = next(statement for statement in reversed(calls) if 'REVOKE' in statement)
assert 'ALTER USER' not in update_sql and 'GRANT SELECT ON' in update_sql
dbusers.save(site, dict(suffix='app', password='SandiBaru123!', privilege='read'))
assert "ALTER USER 'hp_panel_7_app'@'localhost' IDENTIFIED BY 'SandiBaru123!';" in next(
    statement for statement in reversed(calls) if 'ALTER USER' in statement)
rejected(dbusers.save, site, dict(suffix='baru', password='', privilege='read'))
rejected(dbusers.save, site, dict(suffix='baru', privilege='read'))
rejected(dbusers.save, site, dict(suffix='baru', password='SandiBaru123!', privilege='admin'))
rejected(dbusers.save, site, dict(suffix='baru', password='SandiBaru123!', privilege='read', extra=1))

for index in range(3):
    dbusers.save(site, dict(suffix=f'u{index}', password='SandiBaru123!', privilege='read'))
assert len(dbusers.list_users(site)) == 5
rejected(dbusers.save, site, dict(suffix='extra', password='SandiBaru123!', privilege='read'))

deleted = dbusers.delete(site, dict(suffix='u0'))
assert not any(item['suffix'] == 'u0' for item in deleted)
rejected(dbusers.delete, site, dict(suffix='missing'))
rejected(dbusers.delete, site, dict(suffix='u1', extra=1))

# Copying to another instance preserves password hashes and privileges, then cleanup drops only ours.
dedicated = '/run/hera-db-7/mariadb.sock'
state[dedicated] = {'hp_panel_7_app': {'name': 'hp_panel_7_app', 'hash': '*OLD', 'privilege': 'write'}}
state['/run/hera-db/mariadb.sock'][other]['hash'] = '*ABCDEF0123456789ABCDEF0123456789ABCDEF01'
copied = dbusers.copy_users('hp_panel_7', '/run/hera-db/mariadb.sock', dedicated)
assert copied >= 2
assert all(item['name'] != 'hp_panel_7' and item['name'] != 'hp_panel_70_x' for item in state[dedicated].values())
assert state[dedicated]['hp_panel_7_manual']['hash'] == '*ABCDEF0123456789ABCDEF0123456789ABCDEF01'
assert state[dedicated]['hp_panel_7_manual']['privilege'] == 'write'
assert dbusers.drop_all('hp_panel_7', dedicated) == copied and state[dedicated] == {}
assert dbusers.drop_all('hp_panel_7', dedicated) == 0
assert dbusers.copy_users('hp_panel_7', dedicated, dedicated) == 0
state['/run/hera-db/mariadb.sock'][other]['hash'] = 'not-a-hash'
rejected(dbusers.copy_users, 'hp_panel_7', '/run/hera-db/mariadb.sock', dedicated)
assert state[dedicated] == {}
rejected(dbusers.drop_all, '../x', dedicated)
print('dbusers OK')
