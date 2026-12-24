"""Integration test for per-site database users through the panel and real lab MariaDB."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import time

from hera_bind import HOST, PORT

SOCK = '/run/hera-db/mariadb.sock'
ROW = 900000003


def api(method, endpoint, body=None, cookie='', expected=200):
    conn = HTTPConnection(HOST, PORT, timeout=20)
    try:
        conn.request(method, '/api/' + endpoint, json.dumps(body) if body is not None else None,
                     {'X-Hera': '1', 'Content-Type': 'application/json', 'Cookie': cookie})
        response = conn.getresponse()
        data = response.read()
        assert response.status == expected, (endpoint, response.status, data[:200])
        if endpoint == 'login':
            return response.getheader('Set-Cookie').split(';')[0]
        if response.status == 200 and data:
            return json.loads(data)
    finally:
        conn.close()


def login(name):
    passwords = dict(line.split() for line in Path('/root/hera-panel-login').read_text().splitlines())
    return api('POST', 'login', {'name': name, 'password': passwords[name]}, expected=204)


def op(cookie, kind, payload, expected_error=False):
    jobs = api('POST', 'ops', dict(site=3, kind=kind, payload=payload), cookie)
    job = jobs['job']
    for _ in range(200):
        reply = api('POST', 'ops', dict(site=3, kind=kind, job=job), cookie)
        if reply['state'] in ('done', 'error'):
            result = reply['result']
            assert ('error' in result) == expected_error, result
            return result
        time.sleep(.25)
    raise AssertionError('operation timeout')


def client(user, password, sql, check=True):
    env = dict(os.environ, MYSQL_PWD=password) if password is not None else dict(os.environ)
    args = ['mariadb', '--no-defaults', '--socket=' + SOCK, '-u', user, '--batch', '--skip-column-names', '-e', sql]
    return subprocess.run(args, env=env, capture_output=True, text=True, check=check)


def root(sql):
    return subprocess.run(['mariadb', '--no-defaults', '--socket=' + SOCK, '-uroot', '--batch', '--skip-column-names',
                           '-e', sql], capture_output=True, text=True, check=True)


def main():
    suffix = secrets.token_hex(3)
    names = ['app' + suffix, 'ro' + suffix, 'u1' + suffix, 'u2' + suffix, 'u3' + suffix, 'ex' + suffix]
    full = lambda suffix_name: 'hp_panel_3_' + suffix_name
    try:
        admin, owner, other = login('admin'), login('selaras'), login('aksara')
        api('POST', 'ops', dict(site=3, kind='db_users', payload={}), other, expected=403)
        api('POST', 'ops', dict(site=3, kind='bandwidth', payload={}), other, expected=403)
        bandwidth = op(owner, 'bandwidth', {})
        assert bandwidth['requests'] >= 0 and bandwidth['bytes'] >= 0 and bandwidth['errors'] >= 0, bandwidth
        assert isinstance(bandwidth['history'], list) and all(re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', item['month']) for item in bandwidth['history']), bandwidth
        assert op(admin, 'db_users', {}) == {'users': []}
        assert op(owner, 'db_users', {}) == {'users': []}
        # Rust shape checks reject malformed requests before queueing.
        for payload in [{'suffix': 'a' * 17, 'password': 'Sandi-Db-123!', 'privilege': 'write'},
                        {'suffix': 'valid', 'password': 'Sandi-Db-123!', 'privilege': 'admin'},
                        {'suffix': 'valid', 'password': 'Sandi-Db-123!', 'privilege': 'read', 'extra': 1}]:
            api('POST', 'ops', dict(site=3, kind='db_user_save', payload=payload), owner, expected=400)
        assert 'error' in op(owner, 'db_user_save', {'suffix': 'Bad', 'password': 'Sandi-Db-123!', 'privilege': 'write'}, True)
        assert 'error' in op(owner, 'db_user_save', {'suffix': names[0], 'password': 'pendek', 'privilege': 'write'}, True)
        assert 'error' in op(owner, 'db_user_save', {'suffix': names[0], 'password': '', 'privilege': 'write'}, True)

        created = op(owner, 'db_user_save', {'suffix': names[0], 'password': 'Sandi-Db-123!', 'privilege': 'write'})
        assert created['users'] == [dict(name=full(names[0]), suffix=names[0], privilege='write')], created
        assert 'hash' not in json.dumps(created) and 'Sandi-Db-123!' not in json.dumps(created)
        created = op(owner, 'db_user_save', {'suffix': names[1], 'password': 'Sandi-Db-456!', 'privilege': 'read'})
        assert created['users'] == [
            dict(name=full(names[0]), suffix=names[0], privilege='write'),
            dict(name=full(names[1]), suffix=names[1], privilege='read'),
        ], created
        assert op(admin, 'db_users', {})['users'] == created['users']

        # The write user can read and change rows; the read-only user can read but not write.
        client(full(names[0]), 'Sandi-Db-123!', f"DELETE FROM hp_panel_3.lab_check WHERE id={ROW}; "
               f"INSERT INTO hp_panel_3.lab_check(id, marker) VALUES({ROW}, 'dbusers')")
        row = client(full(names[0]), 'Sandi-Db-123!', f"SELECT marker FROM hp_panel_3.lab_check WHERE id={ROW}")
        assert row.stdout.strip() == 'dbusers', row.stdout
        assert client(full(names[1]), 'Sandi-Db-456!', 'SELECT COUNT(*) FROM hp_panel_3.lab_check').returncode == 0
        denied = client(full(names[1]), 'Sandi-Db-456!',
                        f"INSERT INTO hp_panel_3.lab_check(id, marker) VALUES({ROW + 1}, 'x')", check=False)
        assert denied.returncode != 0 and 'denied' in denied.stderr.lower(), denied.stderr
        wrong = client(full(names[0]), 'Sandi-Salah-123!', 'SELECT 1', check=False)
        assert wrong.returncode != 0, wrong

        # Editing the privilege without a password keeps the old password; rotation replaces it.
        changed = op(owner, 'db_user_save', {'suffix': names[0], 'password': '', 'privilege': 'read'})
        assert next(user for user in changed['users'] if user['suffix'] == names[0])['privilege'] == 'read'
        assert client(full(names[0]), 'Sandi-Db-123!', 'SELECT COUNT(*) FROM hp_panel_3.lab_check').returncode == 0
        denied = client(full(names[0]), 'Sandi-Db-123!',
                        f"UPDATE hp_panel_3.lab_check SET marker=marker WHERE id={ROW}", check=False)
        assert denied.returncode != 0 and 'denied' in denied.stderr.lower(), denied.stderr
        rotated = op(owner, 'db_user_save', {'suffix': names[0], 'password': 'Sandi-Baru-789!', 'privilege': 'write'})
        assert next(user for user in rotated['users'] if user['suffix'] == names[0])['privilege'] == 'write'
        assert client(full(names[0]), 'Sandi-Db-123!', 'SELECT 1', check=False).returncode != 0
        assert client(full(names[0]), 'Sandi-Baru-789!', 'SELECT 1').returncode == 0

        # Five users is the limit; a sixth is rejected and cleanup still works.
        for index in (2, 3, 4):
            op(owner, 'db_user_save', {'suffix': names[index], 'password': 'Sandi-Db-789!', 'privilege': 'read'})
        assert len(op(owner, 'db_users', {})['users']) == 5
        assert 'Maksimal 5' in op(owner, 'db_user_save', {'suffix': names[5], 'password': 'Sandi-Db-789!', 'privilege': 'read'}, True)['error']
        for index in (2, 3, 4, 1):
            result = op(owner, 'db_user_delete', {'suffix': names[index]})
            assert all(user['suffix'] != names[index] for user in result['users'])
        assert 'Pengguna database tidak ditemukan' in op(owner, 'db_user_delete', {'suffix': names[1]}, True)['error']
        removed = op(owner, 'db_user_delete', {'suffix': names[0]})
        assert removed['users'] == [] and client(full(names[0]), 'Sandi-Baru-789!', 'SELECT 1', check=False).returncode != 0
        print('PASS per-site database users: scoped access, read/write grants, rotation, limit and cleanup', flush=True)
        for cookie in (admin, owner, other):
            api('POST', 'logout', {}, cookie, 204)
    finally:
        drop = ''.join(f"DROP USER IF EXISTS '{full(name)}'@'localhost';" for name in names)
        root(drop)
        root(f"DELETE FROM hp_panel_3.lab_check WHERE id IN ({ROW}, {ROW + 1})")


if __name__ == '__main__':
    main()
