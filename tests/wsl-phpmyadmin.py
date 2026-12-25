"""Integration test for the optional loopback phpMyAdmin service and panel link."""
from http.client import HTTPConnection
from http.cookiejar import CookieJar
from html.parser import HTMLParser
import json
from pathlib import Path
import secrets
import subprocess
import time
from urllib.parse import urlencode, urljoin
from urllib.request import HTTPCookieProcessor, Request, build_opener


class Inputs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.values = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'input' and attrs.get('name') and attrs.get('type') in ('hidden', None):
            self.values[attrs['name']] = attrs.get('value', '')


def api(method, endpoint, body=None, cookie='', expected=200):
    from hera_bind import HOST, PORT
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
            return reply['result']
        time.sleep(.25)
    raise AssertionError('operation timeout')


def modules(*args):
    result = subprocess.run(['python3', '-B', '/opt/hera/lab/modules.py', *args], capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, (args, result.stdout, result.stderr)
    return result.stdout


def main():
    url = 'http://127.0.0.1:19444/'
    admin, owner = login('admin'), login('selaras')
    modules('detect')
    me = api('GET', 'me', cookie=owner)
    assert me['phpmyadmin'] == url, me['phpmyadmin']
    suffix = 'pma' + secrets.token_hex(2)
    password = 'Sandi-Pma-123!'
    username = 'hp_panel_3_' + suffix
    disabled = False
    try:
        # Module disable stops the service and hides the link; re-enabling restores it without data loss.
        modules('apply', '--remove', 'phpmyadmin')
        disabled = True
        assert not api('GET', 'me', cookie=owner)['phpmyadmin']
        modules('apply', '--add', 'phpmyadmin')
        disabled = False
        assert api('GET', 'me', cookie=owner)['phpmyadmin'] == url
        created = op(owner, 3, 'db_user_save', {'suffix': suffix, 'password': password, 'privilege': 'read'})
        assert any(user['suffix'] == suffix for user in created['users'])
        opener = build_opener(HTTPCookieProcessor(CookieJar()))
        login_url = urljoin(url, 'index.php?route=/&lang=en')
        with opener.open(url, timeout=10) as response:
            page = response.read().decode()
        assert 'phpMyAdmin' in page and 'pma_username' in page
        fields = Inputs()
        fields.feed(page)
        fields.values.update(pma_username=username, pma_password=password, server='1')
        request = Request(login_url, data=urlencode(fields.values).encode(),
                          headers={'Referer': url, 'Origin': url.rstrip('/')})
        with opener.open(request, timeout=15) as response:
            home = response.read().decode()
            final = response.geturl()
        assert 'pma_username' not in home or 'logout' in home.lower(), home[:300]
        assert 'hp_panel_3' in home, 'database list missing for logged-in user'
        # A wrong password must not establish a session.
        bad = build_opener(HTTPCookieProcessor(CookieJar()))
        with bad.open(url, timeout=10) as response:
            page = response.read().decode()
        fields = Inputs()
        fields.feed(page)
        fields.values.update(pma_username=username, pma_password='Sandi-Salah-999!', server='1')
        with bad.open(Request(login_url, data=urlencode(fields.values).encode(),
                              headers={'Referer': url, 'Origin': url.rstrip('/')}), timeout=15) as response:
            denied = response.read().decode()
        assert 'pma_username' in denied and ('Access denied' in denied or 'Cannot log in' in denied), denied[:500]
        print('PASS phpMyAdmin loopback: module toggle, cookie login, database access and wrong-password rejection', flush=True)
    finally:
        try:
            if disabled:
                modules('apply', '--add', 'phpmyadmin')
            op(admin, 3, 'db_user_delete', {'suffix': suffix})
        except Exception as error:
            print('cleanup failed', error)
        api('POST', 'logout', {}, owner, 204)
        api('POST', 'logout', {}, admin, 204)


if __name__ == '__main__':
    main()
