"""Integration test for application inventory and core repair on the lab's installed applications."""
from http.client import HTTPConnection
import base64
import json
from pathlib import Path
import secrets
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
    suffix = secrets.token_hex(4)
    admin, aksara, selaras = login('admin'), login('aksara'), login('selaras')
    marker = f'www/wp-content/hera-app-test-{suffix}.txt'
    try:
        api('POST', 'ops', dict(site=1, kind='app_info', payload={}), selaras, expected=403)
        api('POST', 'ops', dict(site=1, kind='app_repair', payload={}), selaras, expected=403)
        api('POST', 'ops', dict(site=1, kind='app_scan', payload={}), selaras, expected=403)
        api('POST', 'ops', dict(site=1, kind='app_info', payload={'extra': 1}), admin, expected=400)
        api('POST', 'ops', dict(site=1, kind='app_scan', payload={'extra': 1}), admin, expected=400)
        scanned = op(admin, 1, 'app_scan', {})
        assert any(item['id'] == 'wordpress' and item['version'] for item in scanned['findings']), scanned
        assert scanned['entries'] > 0, scanned
        assert scanned['truncated'] in (True, False), scanned
        empty = op(admin, 3, 'app_scan', {})
        assert [item['id'] for item in empty['findings']] == ['empty'] and empty['entries'] == 0, empty
        wordpress = op(aksara, 1, 'app_info', {})
        assert wordpress['app'] == 'WordPress' and wordpress['managed'] and wordpress['installed'], wordpress
        assert wordpress['version'] and wordpress['release_version'], wordpress
        laravel = op(admin, 2, 'app_info', {})
        assert laravel['app'] == 'Laravel' and laravel['managed'] and laravel['installed'], laravel
        assert laravel['version'] and laravel['release_version'], laravel
        php = op(admin, 3, 'app_info', {})
        assert php['app'] == 'PHP' and php['managed'] is False and php['installed'] is False, php
        created = op(admin, 1, 'write', {'path': marker, 'content': base64.b64encode(b'preserve-me').decode()})
        assert 'version' in created
        repaired = op(aksara, 1, 'app_repair', {})
        assert repaired['snapshot'] and len(repaired['snapshot']) == 64, repaired
        assert repaired['info']['installed'] and repaired['info']['missing'] == [], repaired
        assert repaired['info']['version'] == wordpress['release_version'], repaired
        assert repaired['info']['update_available'] is False, repaired
        assert op(admin, 1, 'read', {'path': marker})['content'] == base64.b64encode(b'preserve-me').decode()
        print('PASS application inventory and core repair preserves configuration/content')
    finally:
        try:
            op(admin, 1, 'file_trash', {'path': marker})
        except Exception as error:
            print('apps cleanup error', error)
        for cookie in (admin, aksara, selaras):
            api('POST', 'logout', {}, cookie, 204)

if __name__ == '__main__':
    main()
