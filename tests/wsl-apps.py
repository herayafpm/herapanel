"""Integration test for the read-only, bounded application scanner in the lab."""
from http.client import HTTPConnection
import json
from pathlib import Path
import time

from hera_bind import HOST, PORT


def api(method, endpoint, body=None, cookie='', expected=200):
    conn = HTTPConnection(HOST, PORT, timeout=30)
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


def op(cookie, site, kind, payload):
    job = api('POST', 'ops', dict(site=site, kind=kind, payload=payload), cookie)['job']
    for _ in range(1200):
        reply = api('POST', 'ops', dict(site=site, kind=kind, job=job), cookie)
        if reply['state'] in ('done', 'error'):
            return reply['result']
        time.sleep(.25)
    raise AssertionError('operation timeout')


def main():
    admin, selaras = login('admin'), login('selaras')
    try:
        api('POST', 'ops', dict(site=1, kind='app_scan', payload={}), selaras, expected=403)
        api('POST', 'ops', dict(site=1, kind='app_scan', payload={'extra': 1}), admin, expected=400)
        wordpress = op(admin, 1, 'app_scan', {})
        assert any(item['id'] == 'wordpress' and item['version'] for item in wordpress['findings']), wordpress
        assert wordpress['entries'] > 0, wordpress
        assert isinstance(wordpress['truncated'], bool), wordpress
        laravel = op(admin, 2, 'app_scan', {})
        assert any(item['id'] == 'laravel' and item['version'] for item in laravel['findings']), laravel
        generic = op(admin, 3, 'app_scan', {})
        assert any(item['id'] == 'php' for item in generic['findings']), generic
        assert generic['entries'] > 0, generic
        print('PASS application scanner: WordPress/Laravel/PHP evidence, bounds and access')
    finally:
        for cookie in (admin, selaras):
            api('POST', 'logout', {}, cookie, 204)


if __name__ == '__main__':
    main()
