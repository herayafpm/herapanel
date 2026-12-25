"""Integration test for the generic PHP front controller through the real Nginx frontend."""
import base64
import http.client
from http.client import HTTPConnection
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
    for _ in range(900):
        reply = api('POST', 'ops', dict(site=site, kind=kind, job=job), cookie)
        if reply['state'] in ('done', 'error'):
            return reply['result']
        time.sleep(.25)
    raise AssertionError('operation timeout')


def request(path, method='GET', host='selaras.example', body=None):
    conn = HTTPConnection('127.0.0.1', 18788, timeout=10)
    try:
        conn.request(method, path, body=body, headers={'Host': host + ':18788'})
        response = conn.getresponse()
        data = response.read()
        return response.status, response.getheader('Content-Type', ''), response.getheader('Content-Length'), data
    finally:
        conn.close()


def content(text):
    return base64.b64encode(text.encode()).decode()


def main():
    admin = login('admin')
    tag = secrets.token_hex(5)
    txt = f'www/gw-{tag}.txt'
    php = f'www/gw-{tag}.php'
    hidden = f'www/.hidden-{tag}.txt'
    source = f'www/source-{tag}.php.bak'
    phtml = f'www/template-{tag}.phtml'
    folder = f'public-{tag}'
    public = f'www/{folder}'
    fallback = f'{folder}/index.php'
    created = []
    try:
        # Fallback is readable and changeable through the panel API.
        assert op(admin, 3, 'info', {})['routing'] == 'index.php'
        assert 'error' in op(admin, 3, 'routing', {'fallback': '../index.php'})
        assert 'error' in op(admin, 3, 'routing', {'fallback': 'index.html'})

        assert 'version' in op(admin, 3, 'write', {'path': txt, 'content': content('static-' + tag)})
        created.append(txt)
        assert 'version' in op(admin, 3, 'write', {'path': php, 'content': content(
            "<?php header('Content-Type: application/json'); echo json_encode(["
            "'uri' => $_SERVER['REQUEST_URI'] ?? '', 'script' => $_SERVER['SCRIPT_NAME'] ?? '',"
            "'method' => $_SERVER['REQUEST_METHOD'] ?? '', 'root' => $_SERVER['DOCUMENT_ROOT'] ?? '',"
            "'site' => getenv('HERA_SITE')]);")})
        created.append(php)
        assert 'error' not in op(admin, 3, 'mkdir', {'path': public})
        for path, text in ((hidden, 'secret'), (source, '<?php echo "source";'), (phtml, '<?php echo "phtml";'),
                           (public + '/index.php', "<?php echo 'fallback:' . ($_SERVER['REQUEST_URI'] ?? '');")):
            assert 'version' in op(admin, 3, 'write', {'path': path, 'content': content(text)})
            created.append(path)

        status, kind, length, body = request('/' + txt[4:])
        assert status == 200 and body == ('static-' + tag).encode(), (status, kind, length, body)
        assert 'text/plain' in kind and int(length) == len('static-' + tag), (kind, length)
        status, kind, length, body = request('/' + txt[4:], method='HEAD')
        assert status == 200 and body == b'' and int(length) == len('static-' + tag), (status, length, body)
        status, _, _, _ = request('/' + txt[4:], method='POST', body=b'x')
        assert status == 405, status

        status, kind, _, body = request('/' + php[4:] + '?x=1')
        data = json.loads(body)
        assert status == 200 and data['uri'] == '/' + php[4:] + '?x=1' and data['script'] == '/' + php[4:], data
        assert data['method'] == 'GET' and data['root'] == '/data/www' and data['site'] == 'selaras.example', data
        assert 'application/json' in kind, kind

        # Default fallback: unknown routes reach www/index.php; missing static files are not 404.
        status, _, _, body = request('/missing-' + tag)
        assert status == 200 and b'HeraPanel' in body, (status, body[:200])
        for path in (hidden, source, phtml):
            status, _, _, body = request('/' + path[4:])
            assert status == 404, (path, status, body[:120])

        assert op(admin, 3, 'routing', {'fallback': '404'})['routing'] == '404'
        assert op(admin, 3, 'info', {})['routing'] == '404'
        status, _, _, _ = request('/missing-' + tag)
        assert status == 404, status
        for path in (txt, php):
            assert request('/' + path[4:])[0] == 200, path
        status, _, _, body = request('/')
        assert status == 200 and b'HeraPanel' in body, (status, body[:120])

        assert op(admin, 3, 'routing', {'fallback': fallback})['routing'] == fallback
        status, _, _, body = request('/missing-' + tag)
        assert status == 200 and body == ('fallback:/missing-' + tag).encode(), (status, body[:200])
        status, _, _, body = request('/' + public[4:] + '/')
        assert status == 200 and body == ('fallback:/' + public[4:] + '/').encode(), (status, body[:200])
        status, _, _, body = request('/')
        assert status == 200 and b'HeraPanel' in body, (status, body[:120])
        print('PASS generic PHP frontend: static, PHP, fallback modes, security and routing changes')
    finally:
        try:
            op(admin, 3, 'routing', {'fallback': 'index.php'})
        except Exception as error:
            print('gateway routing cleanup error', error)
        for path in reversed(created):
            try:
                op(admin, 3, 'file_trash', {'path': path})
            except Exception as error:
                print('gateway cleanup error', path, error)
        if created:
            try:
                op(admin, 3, 'file_trash', {'path': public})
            except Exception:
                pass
        api('POST', 'logout', {}, admin, 204)


if __name__ == '__main__':
    main()
