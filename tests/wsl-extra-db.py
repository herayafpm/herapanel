"""Integration test for additional per-site databases through the panel and real MariaDB."""
from http.client import HTTPConnection
import json
from pathlib import Path
import secrets
import subprocess
import time

from hera_bind import HOST, PORT

SITE = 3
SOCK = '/run/hera-db/mariadb.sock'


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


def op(cookie, site, kind, payload, expected=200):
    job = api('POST', 'ops', dict(site=site, kind=kind, payload=payload), cookie)['job']
    for _ in range(200):
        reply = api('POST', 'ops', dict(site=site, kind=kind, job=job), cookie)
        if reply['state'] in ('done', 'error'):
            return reply['result']
        time.sleep(.25)
    raise AssertionError('operation timeout')


def root_sql(statement):
    result = subprocess.run(['mariadb', '--no-defaults', '--socket=' + SOCK, '-uroot', '-N', '-B', '-e', statement],
                            capture_output=True, text=True, check=True)
    return result.stdout.strip()


def main():
    suffix = secrets.token_hex(3)
    names = ['x' + suffix + str(index) for index in range(6)]
    full = lambda name: f'hp_panel_3_{name}'
    admin, owner, other = login('admin'), login('selaras'), login('aksara')
    try:
        api('POST', 'ops', dict(site=SITE, kind='db_extras', payload={}), other, expected=403)
        api('POST', 'ops', dict(site=SITE, kind='db_extra_create', payload={'suffix': names[0]}), other, expected=403)
        assert op(owner, SITE, 'db_extras', {}) == {'databases': []}
        api('POST', 'ops', dict(site=SITE, kind='db_extra_create', payload={'suffix': 'x' * 13}), owner, expected=400)
        api('POST', 'ops', dict(site=SITE, kind='db_extra_create', payload={'suffix': names[0], 'extra': 1}), owner, expected=400)
        api('POST', 'ops', dict(site=SITE, kind='db_extra_delete', payload={'suffix': 'x' * 13}), owner, expected=400)
        assert 'error' in op(owner, SITE, 'db_extra_create', {'suffix': 'Bad'})
        assert 'error' in op(owner, SITE, 'db_extra_delete', {'suffix': names[0]})
        created = op(owner, SITE, 'db_extra_create', {'suffix': names[0]})
        assert created['databases'] == [{'suffix': names[0], 'name': full(names[0])}], created
        assert root_sql(f"SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='{full(names[0])}'") == full(names[0])
        assert 'error' in op(owner, SITE, 'db_extra_create', {'suffix': names[0]})
        # The site Linux account can create and read tables through its unix_socket MariaDB user.
        subprocess.run(['runuser', '-u', 'hp_panel_3', '--', 'mariadb', '--no-defaults', '--socket=' + SOCK,
                        '-e', f"CREATE TABLE `{full(names[0])}`.notes (id INT PRIMARY KEY, body VARCHAR(32)); "
                              f"INSERT INTO `{full(names[0])}`.notes VALUES (1, 'hello');"], check=True, timeout=15)
        assert root_sql(f"SELECT body FROM `{full(names[0])}`.notes") == 'hello'
        # Five extra databases is the limit.
        for name in names[1:5]:
            op(owner, SITE, 'db_extra_create', {'suffix': name})
        assert len(op(owner, SITE, 'db_extras', {})['databases']) == 5
        assert 'Maksimal 5' in op(owner, SITE, 'db_extra_create', {'suffix': names[5]})['error']
        assert root_sql(f"SELECT COUNT(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME LIKE 'hp_panel_3\\_%'") == '5'
        for name in names[1:5]:
            op(owner, SITE, 'db_extra_delete', {'suffix': name})
        removed = op(owner, SITE, 'db_extra_delete', {'suffix': names[0]})
        assert removed['databases'] == []
        assert root_sql(f"SELECT COUNT(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='{full(names[0])}'") == '0'
        assert 'error' in op(owner, SITE, 'db_extra_delete', {'suffix': names[0]})
        print('PASS additional databases: owner scope, create/use/list, limit, drop and cleanup')
    finally:
        try:
            for item in op(admin, SITE, 'db_extras', {})['databases']:
                op(admin, SITE, 'db_extra_delete', {'suffix': item['suffix']})
        except Exception as error:
            print('extra db cleanup error', error)
        for cookie in (admin, owner, other):
            api('POST', 'logout', {}, cookie, 204)


if __name__ == '__main__':
    main()
