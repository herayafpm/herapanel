"""Validation and SQL statements for per-site MariaDB users, with the database faked."""
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import dbextra
import dbusers

root = Path(tempfile.mkdtemp())
dbextra.ROOT = root
dbextra.OWNER = os.geteuid()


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
    grants = re.fullmatch(r"SHOW GRANTS FOR '([^']+)'@'localhost'", statement)
    if grants:
        user = state[sock][grants[1]]
        rows = [f"GRANT USAGE ON *.* TO `{user['name']}`@`localhost`"]
        for schema, mode in sorted(user['grants'].items()):
            rights = 'SELECT' if mode == 'read' else 'SELECT, INSERT, UPDATE, DELETE'
            rows.append(f"GRANT {rights} ON `{schema}`.* TO `{user['name']}`@`localhost`")
        return rows
    for line in statement.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith('CREATE USER '):
            name = line.split("'")[1]
            if 'IDENTIFIED BY PASSWORD' in line:
                password_hash = line.split("IDENTIFIED BY PASSWORD '", 1)[1].split("'", 1)[0]
            else:
                password_hash = '*' + 'A' * 40
            state.setdefault(sock, {})[name] = {'name': name, 'hash': password_hash, 'grants': {}}
        elif line.startswith('ALTER USER '):
            pass
        elif line.startswith('REVOKE ALL PRIVILEGES, GRANT OPTION FROM '):
            name = line.split("'")[1]
            state[sock][name]['grants'] = {}
        elif line.startswith('REVOKE ALL PRIVILEGES ON '):
            schema = line.split('`')[1]
            name = line.split("FROM '")[1].split("'")[0]
            state[sock][name]['grants'].pop(schema, None)
        elif line.startswith('GRANT '):
            rights, rest = line[6:].split(' ON ', 1)
            schema = rest.split('`', 2)[1]
            name = rest.split("TO '")[1].split("'", 1)[0]
            user = state[sock][name]
            user['grants'][schema] = 'write' if re.search(r'\b(INSERT|ALL)\b', rights) else 'read'
        elif line.startswith('DROP USER IF EXISTS '):
            name = line.split("'")[1]
            state.get(sock, {}).pop(name, None)
    return []


dbusers.query = fake_query
dbextra.write_state('hp_panel_7', ['extra', 'logs'])
other = 'hp_panel_7_manual'
state['/run/hera-db/mariadb.sock'] = {
    'hp_panel_7': {'name': 'hp_panel_7', 'hash': '', 'grants': {'hp_panel_7': 'read'}},
    'hp_panel_70_x': {'name': 'hp_panel_70_x', 'hash': '', 'grants': {'hp_panel_70': 'read'}},
    other: {'name': other, 'hash': '*BAD', 'grants': {'hp_panel_7': 'write'}},
}
assert dbusers.list_users(site) == [dict(name=other, suffix='manual', privilege='write', extras=[])]
assert dbusers.list_users({'linux_user': 'hp_panel_7', 'database': 'hp_panel_7'})[0]['name'] == other

for bad in ['extra', [{'suffix': 'missing', 'privilege': 'read'}],
            [{'suffix': 'Bad', 'privilege': 'read'}], [{'suffix': 'extra', 'privilege': 'admin'}],
            [{'suffix': 'extra', 'privilege': 'read', 'extra': 1}],
            [{'suffix': 'extra', 'privilege': 'read'}] * 2, [{'suffix': 'extra'}]]:
    rejected(dbusers.validate_extra_grants, 'hp_panel_7', bad)
assert dbusers.validate_extra_grants('hp_panel_7', []) == []
assert dbusers.validate_extra_grants('hp_panel_7', [{'suffix': 'logs', 'privilege': 'read'},
                                                   {'suffix': 'extra', 'privilege': 'write'}]) == [
    {'suffix': 'extra', 'privilege': 'write'}, {'suffix': 'logs', 'privilege': 'read'}]

created = dbusers.save(site, dict(suffix='app', password="rahasia'123456", privilege='write',
                                  extras=[{'suffix': 'extra', 'privilege': 'read'}]))
assert created == [
    dict(name='hp_panel_7_app', suffix='app', privilege='write', extras=[{'suffix': 'extra', 'privilege': 'read'}]),
    dict(name=other, suffix='manual', privilege='write', extras=[])], created
created_sql = next(statement for statement in reversed(calls) if 'CREATE USER' in statement)
assert "IDENTIFIED BY 'rahasia\\'123456'" in created_sql
assert "GRANT SELECT, INSERT, UPDATE, DELETE ON `hp_panel_7`.* TO 'hp_panel_7_app'@'localhost';" in created_sql
assert "GRANT SELECT ON `hp_panel_7_extra`.* TO 'hp_panel_7_app'@'localhost';" in created_sql

# Updating without a password keeps the hash and can change extra grants.
updated = dbusers.save(site, dict(suffix='app', password='', privilege='read',
                                  extras=[{'suffix': 'extra', 'privilege': 'write'},
                                          {'suffix': 'logs', 'privilege': 'read'}]))
app = next(item for item in updated if item['suffix'] == 'app')
assert app == dict(name='hp_panel_7_app', suffix='app', privilege='read', extras=[
    {'suffix': 'extra', 'privilege': 'write'}, {'suffix': 'logs', 'privilege': 'read'}]), app
update_sql = next(statement for statement in reversed(calls) if 'REVOKE' in statement)
assert 'ALTER USER' not in update_sql and 'GRANT SELECT ON `hp_panel_7`.*' in update_sql
assert "GRANT SELECT, INSERT, UPDATE, DELETE ON `hp_panel_7_extra`.*" in update_sql
# Omitting extras replaces them with an empty list.
cleared = dbusers.save(site, dict(suffix='app', password='', privilege='read'))
assert next(item for item in cleared if item['suffix'] == 'app')['extras'] == []
dbusers.save(site, dict(suffix='app', password='SandiBaru123!', privilege='read'))
assert "ALTER USER 'hp_panel_7_app'@'localhost' IDENTIFIED BY 'SandiBaru123!';" in next(
    statement for statement in reversed(calls) if 'ALTER USER' in statement)
rejected(dbusers.save, site, dict(suffix='baru', password='', privilege='read'))
rejected(dbusers.save, site, dict(suffix='baru', privilege='read'))
rejected(dbusers.save, site, dict(suffix='baru', password='SandiBaru123!', privilege='admin'))
rejected(dbusers.save, site, dict(suffix='baru', password='SandiBaru123!', privilege='read', extra=1))
rejected(dbusers.save, site, dict(suffix='baru', password='SandiBaru123!', privilege='read',
                                  extras=[{'suffix': 'missing', 'privilege': 'read'}]))

# Revoking one additional database removes grants from every user and can be rolled back.
dbusers.save(site, dict(suffix='app', password='', privilege='read',
                        extras=[{'suffix': 'extra', 'privilege': 'read'}]))
revoked = dbusers.revoke_schema('hp_panel_7', 'hp_panel_7_extra', '/run/hera-db/mariadb.sock')
assert revoked == [('hp_panel_7_app', 'read')], revoked
assert next(item for item in dbusers.list_users(site) if item['suffix'] == 'app')['extras'] == []
dbusers.grant_schema(revoked, 'hp_panel_7_extra', '/run/hera-db/mariadb.sock')
assert next(item for item in dbusers.list_users(site) if item['suffix'] == 'app')['extras'] == [
    {'suffix': 'extra', 'privilege': 'read'}]
rejected(dbusers.revoke_schema, 'hp_panel_7', 'hp_panel_8_extra', '/run/hera-db/mariadb.sock')
rejected(dbusers.grant_schema, [('bad', 'read')], 'hp_panel_7_extra', '/run/hera-db/mariadb.sock')

for index in range(3):
    dbusers.save(site, dict(suffix=f'u{index}', password='SandiBaru123!', privilege='read'))
assert len(dbusers.list_users(site)) == 5
rejected(dbusers.save, site, dict(suffix='extra', password='SandiBaru123!', privilege='read'))

deleted = dbusers.delete(site, dict(suffix='u0'))
assert not any(item['suffix'] == 'u0' for item in deleted)
rejected(dbusers.delete, site, dict(suffix='missing'))
rejected(dbusers.delete, site, dict(suffix='u1', extra=1))

# Copying to another instance preserves password hashes, main and extra database grants, then cleanup drops only ours.
dedicated = '/run/hera-db-7/mariadb.sock'
state[dedicated] = {'hp_panel_7_app': {'name': 'hp_panel_7_app', 'hash': '*OLD', 'grants': {}}}
state['/run/hera-db/mariadb.sock'][other]['hash'] = '*ABCDEF0123456789ABCDEF0123456789ABCDEF01'
state['/run/hera-db/mariadb.sock'][other]['grants']['hp_panel_7_logs'] = 'read'
copied = dbusers.copy_users('hp_panel_7', '/run/hera-db/mariadb.sock', dedicated)
assert copied >= 2
assert all(item['name'] != 'hp_panel_7' and item['name'] != 'hp_panel_70_x' for item in state[dedicated].values())
assert state[dedicated]['hp_panel_7_manual']['hash'] == '*ABCDEF0123456789ABCDEF0123456789ABCDEF01'
assert state[dedicated]['hp_panel_7_manual']['grants'] == {'hp_panel_7': 'write', 'hp_panel_7_logs': 'read'}
assert state[dedicated]['hp_panel_7_app']['grants'] == {'hp_panel_7': 'read', 'hp_panel_7_extra': 'read'}
assert dbusers.drop_all('hp_panel_7', dedicated) == copied and state[dedicated] == {}
assert dbusers.drop_all('hp_panel_7', dedicated) == 0
assert dbusers.copy_users('hp_panel_7', dedicated, dedicated) == 0
state['/run/hera-db/mariadb.sock'][other]['hash'] = 'not-a-hash'
rejected(dbusers.copy_users, 'hp_panel_7', '/run/hera-db/mariadb.sock', dedicated)
assert state[dedicated] == {}
rejected(dbusers.drop_all, '../x', dedicated)
shutil.rmtree(root, ignore_errors=True)
print('dbusers OK')
