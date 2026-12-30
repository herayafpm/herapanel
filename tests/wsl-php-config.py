"""Integration test for per-site PHP-FPM configuration on Native and Container sites."""
from http.client import HTTPConnection
import json
import os
import pwd
from pathlib import Path
import secrets
import stat
import time

from hera_bind import HOST, PORT

DEFAULTS = dict(version='8.3', memory_limit=64, upload_max_filesize=8, post_max_size=8, max_execution_time=30)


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


def op(cookie, site, kind, payload):
    job = api('POST', 'ops', dict(site=site, kind=kind, payload=payload), cookie)['job']
    for _ in range(300):
        reply = api('POST', 'ops', dict(site=site, kind=kind, job=job), cookie)
        if reply['state'] in ('done', 'error'):
            result = reply['result']
            assert 'error' not in result, result
            return result
        time.sleep(.25)
    raise AssertionError('operation timeout')


def http_ok(domain, version=None, path='/'):
    conn = HTTPConnection('127.0.0.1', 18788, timeout=10)
    try:
        conn.request('GET', path, headers={'Host': domain + ':18788'})
        response = conn.getresponse()
        body = response.read()
        assert response.status == 200 and body, (response.status, body[:120])
        if version is not None:
            actual = json.loads(body).get('php', '')
            assert actual.startswith(version + '.'), (actual, version)
    finally:
        conn.close()


def pool(name):
    return Path('/var/lib/hera-lab/php') / name / 'etc/fpm.conf'


def main():
    admin = login('admin')
    probe = Path('/srv/hera/sites/hp_panel_3/www') / ('php-version-' + secrets.token_hex(4) + '.php')
    probe.write_text("<?php header('Content-Type: application/json'); echo json_encode(['php' => PHP_VERSION]);")
    owner = pwd.getpwnam('hp_panel_3')
    os.chown(probe, owner.pw_uid, owner.pw_gid)
    probe.chmod(0o644)
    try:
        assert op(admin, 3, 'info', {})['php'] == DEFAULTS
        settings = dict(version='8.3', memory_limit=96, upload_max_filesize=12, post_max_size=16, max_execution_time=45)
        result = op(admin, 3, 'php_config', settings)
        assert result['php'] == settings, result
        assert op(admin, 3, 'info', {})['php'] == settings
        text = pool('hp_panel_3').read_text()
        for line in ('php_admin_value[memory_limit] = 96M', 'php_admin_value[upload_max_filesize] = 12M',
                     'php_admin_value[post_max_size] = 16M', 'php_admin_value[max_execution_time] = 45'):
            assert line in text, (line, text)
        state = Path('/var/lib/hera-agent/hp_panel_3.php.json')
        assert stat.S_IMODE(state.stat().st_mode) == 0o600 and state.stat().st_uid == 0
        http_ok('selaras.example', '8.3', '/' + probe.name)
        for bad in [dict(settings, post_max_size=4), dict(settings, memory_limit=16),
                    dict(settings, upload_max_filesize=1.5), dict(settings, version='8.1'),
                    {key: value for key, value in settings.items() if key != 'max_execution_time'}]:
            api('POST', 'ops', dict(site=3, kind='php_config', payload=bad), admin, expected=400)
        # Versi 8.4 mengganti biner dan ekstensi di root situs lalu me-restart layanan Native.
        upgraded = dict(settings, version='8.4')
        assert op(admin, 3, 'php_config', upgraded)['php'] == upgraded
        assert op(admin, 3, 'info', {})['php'] == upgraded
        assert (Path('/var/lib/hera-lab/php/hp_panel_3/usr/sbin/php-fpm8.4')).is_file()
        http_ok('selaras.example', '8.4', '/' + probe.name)
        assert op(admin, 3, 'php_config', DEFAULTS)['php'] == DEFAULTS
        assert not state.exists()
        assert 'php_admin_value[memory_limit] = 64M' in pool('hp_panel_3').read_text()
        assert 'php_admin_value[post_max_size] = 8M' in pool('hp_panel_3').read_text()
        http_ok('selaras.example', '8.3', '/' + probe.name)

        # Container mode rebuilds the per-site image from the updated root filesystem, including PHP 8.4.
        assert op(admin, 1, 'info', {})['php'] == DEFAULTS
        container = dict(version='8.4', memory_limit=80, upload_max_filesize=10, post_max_size=12, max_execution_time=40)
        result = op(admin, 1, 'php_config', container)
        assert result['php'] == container, result
        text = pool('hp_panel_1').read_text()
        assert 'php_admin_value[memory_limit] = 80M' in text and 'php_admin_value[post_max_size] = 12M' in text
        assert Path('/var/lib/hera-lab/php/hp_panel_1/usr/sbin/php-fpm8.4').is_file()
        http_ok('aksara.example')
        image = Path('/var/lib/hera-agent/hp_panel_1.v1.image').read_text().strip()
        assert image and len(image) >= 12, image
        print('PASS per-site PHP configuration: Native/Container, version 8.3/8.4 switch, validation and reset', flush=True)
    finally:
        for site in (1, 3):
            try:
                op(admin, site, 'php_config', DEFAULTS)
            except Exception as error:
                print('cleanup failed for site', site, error)
        probe.unlink(missing_ok=True)
        api('POST', 'logout', {}, admin, 204)


if __name__ == '__main__':
    main()
