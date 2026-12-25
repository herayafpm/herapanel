"""Integration test for enabling/disabling installed PHP versions on the lab panel."""
from http.client import HTTPConnection
import json
from pathlib import Path
import time

from hera_bind import HOST, PORT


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
        return data.decode(errors='replace')
    finally:
        conn.close()


def login(name):
    passwords = dict(line.split() for line in Path('/root/hera-panel-login').read_text().splitlines())
    return api('POST', 'login', {'name': name, 'password': passwords[name]}, expected=204)


def op(cookie, site, kind, payload):
    job = api('POST', 'ops', dict(site=site, kind=kind, payload=payload), cookie)['job']
    for _ in range(600):
        reply = api('POST', 'ops', dict(site=site, kind=kind, job=job), cookie)
        if reply['state'] in ('done', 'error'):
            return reply['result']
        time.sleep(.25)
    raise AssertionError('operation timeout')


def default(version):
    return dict(version=version, memory_limit=64, upload_max_filesize=8, post_max_size=8, max_execution_time=30)


def main():
    admin = login('admin')
    try:
        versions = api('POST', 'php_versions', {'action': 'get'}, admin)['versions']
        assert [(v['version'], v['enabled']) for v in versions] == [('8.5', True), ('8.4', True), ('8.3', True), ('8.2', True)], versions
        api('POST', 'php_versions', {'action': 'get'}, login('aksara'), expected=403)
        api('POST', 'php_versions', {'action': 'set', 'version': '8.1', 'enabled': False}, admin, expected=400)

        # 8.4 has no sites on the lab yet, so it can be disabled and refuses new site configuration.
        versions = api('POST', 'php_versions', {'action': 'set', 'version': '8.4', 'enabled': False}, admin)['versions']
        assert next(v for v in versions if v['version'] == '8.4')['enabled'] is False
        disabled = op(admin, 3, 'php_config', default('8.4'))
        assert 'error' in disabled and 'dinonaktifkan' in disabled['error'], disabled
        blocked = api('POST', 'php_versions', {'action': 'set', 'version': '8.3', 'enabled': False}, admin, expected=409)
        assert 'Masih ada situs' in blocked, blocked
        api('POST', 'php_versions', {'action': 'set', 'version': '8.4', 'enabled': True}, admin)

        # Moving one site to 8.4 updates usage and blocks disabling while the site still uses it.
        assert op(admin, 3, 'php_config', default('8.4'))['php']['version'] == '8.4'
        assert op(admin, 3, 'info', {})['php_versions'] == ['8.2', '8.3', '8.4', '8.5']
        versions = api('POST', 'php_versions', {'action': 'get'}, admin)['versions']
        assert next(v for v in versions if v['version'] == '8.4')['sites'] >= 1, versions
        blocked = api('POST', 'php_versions', {'action': 'set', 'version': '8.4', 'enabled': False}, admin, expected=409)
        assert 'Masih ada situs' in blocked, blocked
        assert op(admin, 3, 'php_config', default('8.3'))['php']['version'] == '8.3'

        # With no site on 8.4 again, disabling and re-enabling works and restores the initial state.
        versions = api('POST', 'php_versions', {'action': 'set', 'version': '8.4', 'enabled': False}, admin)['versions']
        assert next(v for v in versions if v['version'] == '8.4')['enabled'] is False
        versions = api('POST', 'php_versions', {'action': 'set', 'version': '8.4', 'enabled': True}, admin)['versions']
        assert next(v for v in versions if v['version'] == '8.4')['enabled'] is True
        print('PASS multi-PHP version switches: disable, site guard, usage and reset')
    finally:
        try:
            api('POST', 'php_versions', {'action': 'set', 'version': '8.4', 'enabled': True}, admin)
            for version in ('8.2', '8.3', '8.4', '8.5'):
                api('POST', 'php_versions', {'action': 'set', 'version': version, 'enabled': True}, admin)
            op(admin, 3, 'php_config', default('8.3'))
        except Exception as error:
            print('php versions cleanup error', error)
        api('POST', 'logout', {}, admin, 204)


if __name__ == '__main__':
    main()
