"""Integration test for uploading a manual PEM certificate to a lab site."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import stat
import subprocess
import tempfile
import time

from hera_bind import HOST, PORT

TLS = Path('/etc/hera/tls/hp_panel_3')
DOMAIN = 'selaras.example'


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
            return reply['result']
        time.sleep(.25)
    raise AssertionError('operation timeout')


def generate(directory, prefix, domain, aliases=()):
    key = directory / (prefix + '.key')
    cert = directory / (prefix + '.crt')
    san = ','.join('DNS:' + item for item in (domain, *aliases))
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', str(key),
                    '-out', str(cert), '-days', '2', '-subj', '/CN=' + domain,
                    '-addext', 'subjectAltName=' + san], check=True, capture_output=True)
    return cert.read_text(), key.read_text()


def peer_matches(host):
    context = ssl._create_unverified_context()
    with socket.create_connection(('127.0.0.1', 18443), timeout=10) as raw:
        with context.wrap_socket(raw, server_hostname=host) as client:
            pem = ssl.DER_cert_to_PEM_cert(client.getpeercert(binary_form=True))
            checked = subprocess.run(['openssl', 'x509', '-noout', '-checkhost', host], input=pem, text=True,
                                     capture_output=True, check=True)
            matched = 'does match certificate' in (checked.stdout + checked.stderr)
            client.sendall(f'GET / HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n'.encode())
            return matched, client.recv(4096)


def https_peer():
    context = ssl._create_unverified_context()
    with socket.create_connection(('127.0.0.1', 18443), timeout=10) as raw:
        with context.wrap_socket(raw, server_hostname=DOMAIN) as client:
            pem = ssl.DER_cert_to_PEM_cert(client.getpeercert(binary_form=True))
            subject = subprocess.run(['openssl', 'x509', '-noout', '-subject'], input=pem, text=True,
                                     capture_output=True, check=True).stdout.strip()
            client.sendall(f'GET / HTTP/1.1\r\nHost: {DOMAIN}\r\nConnection: close\r\n\r\n'.encode())
            data = client.recv(4096)
            return subject, data


def matches_domain(subject):
    return 'CN = ' + DOMAIN in subject or 'CN=' + DOMAIN in subject


def main():
    admin, owner, other = login('admin'), login('selaras'), login('aksara')
    backup = {name: (TLS / name).read_bytes() if (TLS / name).is_file() else None
              for name in ('fullchain.pem', 'privkey.pem')}
    temp = Path(tempfile.mkdtemp(prefix='hera-cert-test-'))
    try:
        certificate, key = generate(temp, 'site', DOMAIN)
        wrong_cert, other_key = generate(temp, 'other', 'other.example')
        _, wrong_key = generate(temp, 'wrong', DOMAIN)
        api('POST', 'ops', dict(site=3, kind='cert_upload', payload={'certificate': certificate}), owner, expected=400)
        api('POST', 'ops', dict(site=3, kind='cert_upload', payload={'certificate': certificate, 'private_key': key}), other, expected=403)
        mismatch = op(owner, 3, 'cert_upload', {'certificate': certificate, 'private_key': wrong_key})
        assert 'error' in mismatch and 'tidak cocok' in mismatch['error'], mismatch
        domain_mismatch = op(owner, 3, 'cert_upload', {'certificate': wrong_cert, 'private_key': other_key})
        assert 'error' in domain_mismatch and 'domain' in domain_mismatch['error'], domain_mismatch
        result = op(owner, 3, 'cert_upload', {'certificate': certificate, 'private_key': key})
        assert result.get('message') == 'Sertifikat manual terpasang.', result
        fullchain, privkey = TLS / 'fullchain.pem', TLS / 'privkey.pem'
        assert fullchain.read_text() == certificate and privkey.read_text() == key
        for path in (fullchain, privkey):
            info = path.stat()
            assert stat.S_IMODE(info.st_mode) == 0o640 and info.st_uid == 0
        peer, response = https_peer()
        assert matches_domain(peer), peer
        assert b' 200 ' in response, response[:120]
        # A failed replacement leaves the active certificate and listener untouched.
        assert 'error' in op(owner, 3, 'cert_upload', {'certificate': wrong_cert, 'private_key': wrong_key})
        assert fullchain.read_text() == certificate
        peer, _ = https_peer()
        assert matches_domain(peer), peer
        # Adding an alias requires a certificate covering that alias too.
        alias = 'www.selaras.example'
        assert op(owner, 3, 'aliases', {'aliases': [alias]})['aliases'] == [alias]
        missing_alias = op(owner, 3, 'cert_upload', {'certificate': certificate, 'private_key': key})
        assert 'error' in missing_alias and 'domain' in missing_alias['error'], missing_alias
        assert fullchain.read_text() == certificate
        alias_cert, alias_key = generate(temp, 'alias', DOMAIN, [alias])
        assert op(owner, 3, 'cert_upload', {'certificate': alias_cert, 'private_key': alias_key})['message'] == 'Sertifikat manual terpasang.'
        assert fullchain.read_text() == alias_cert
        for host in (DOMAIN, alias):
            matched, response = peer_matches(host)
            assert matched and b' 200 ' in response, (host, matched, response[:120])
        print('PASS manual certificate upload: owner scoping, key/domain/alias/SAN checks, atomic install and HTTPS reload', flush=True)
    finally:
        try:
            op(admin, 3, 'aliases', {'aliases': []})
        except Exception as error:
            print('certificate alias cleanup error', error)
        if all(value is not None for value in backup.values()):
            folder = temp / 'restore'
            folder.mkdir(exist_ok=True)
            for name, value in backup.items():
                (folder / name).write_bytes(value)
            for name in backup:
                subprocess.run(['install', '-m640', '-g', 'hera-nginx', str(folder / name), str(TLS / name)], check=True)
        else:
            for name in backup:
                (TLS / name).unlink(missing_ok=True)
        op(admin, 3, 'redirect', {'rules': []})
        for cookie in (admin, owner, other):
            api('POST', 'logout', {}, cookie, 204)
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == '__main__':
    main()
