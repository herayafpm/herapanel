"""Integration test for per-site chrooted SFTP accounts over real OpenSSH in the lab."""
from http.client import HTTPConnection
import base64
import json
import os
from pathlib import Path
import pwd
import secrets
import shutil
import subprocess
import tempfile
import time

from hera_bind import HOST, PORT

SITE = 3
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
    for _ in range(400):
        reply = api('POST', 'ops', dict(site=site, kind=kind, job=job), cookie)
        if reply['state'] in ('done', 'error'):
            return reply['result']
        time.sleep(.25)
    raise AssertionError('operation timeout')


def sftp_run(username, password, commands, folder, expected=0):
    result = subprocess.run(['sshpass', '-p', password, 'sftp', '-P', '2222',
                             '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
                             '-o', 'PreferredAuthentications=password', '-o', 'PubkeyAuthentication=no',
                             '-o', 'ConnectTimeout=8', f'{username}@127.0.0.1'],
                            cwd=folder, input='\n'.join(commands) + '\n',
                            capture_output=True, text=True, timeout=30)
    if (expected == 0 and result.returncode != 0) or (expected != 0 and result.returncode == 0):
        raise AssertionError((result.returncode, result.stdout[-400:], result.stderr[-400:]))
    return result


def main():
    suffix = secrets.token_hex(3)
    base = 'a' + suffix
    names = [base]
    other_suffixes = [base + str(index) for index in range(1, 6)]
    admin, owner, other = login('admin'), login('selaras'), login('aksara')
    password = 'Sandi-Sftp-123!'
    username = 'hs_3_' + base
    folder = Path(tempfile.mkdtemp(prefix='hera-sftp-test-'))
    (folder / 'up.txt').write_text('upload-via-sftp')
    test_name = 'sftp-' + suffix + '.txt'
    put_name = 'sftp-put-' + suffix + '.txt'
    try:
        api('POST', 'ops', dict(site=SITE, kind='sftp_accounts', payload={}), other, expected=403)
        assert op(owner, SITE, 'sftp_accounts', {}) == {'accounts': []}
        api('POST', 'ops', dict(site=SITE, kind='sftp_save', payload={'suffix': base}), owner, expected=400)
        api('POST', 'ops', dict(site=SITE, kind='sftp_save', payload={'suffix': 'a' * 13, 'password': password}), owner, expected=400)
        api('POST', 'ops', dict(site=SITE, kind='sftp_delete', payload={'suffix': 'x', 'extra': 1}), owner, expected=400)
        assert 'error' in op(owner, SITE, 'sftp_save', {'suffix': 'Bad', 'password': password})
        assert 'error' in op(owner, SITE, 'sftp_save', {'suffix': base, 'password': 'pendek'})
        assert 'error' in op(owner, SITE, 'sftp_save', {'suffix': base, 'password': ''})

        # A panel file created by the site is visible through SFTP (the account shares the site UID).
        existing = suffix + '-existing.txt'
        content = base64.b64encode(b'site-content').decode()
        assert 'version' in op(admin, SITE, 'write', {'path': existing, 'content': content})
        created = op(owner, SITE, 'sftp_save', {'suffix': base, 'password': password})
        assert created['accounts'] == [{'username': username, 'suffix': base}], created
        site_user = pwd.getpwnam('hp_panel_3')
        assert pwd.getpwnam(username).pw_uid == site_user.pw_uid
        assert os.path.ismount('/var/lib/hera-sftp/hp_panel_3/home')
        assert username in Path('/etc/ssh/hera-sftp_config').read_text()

        sftp_run(username, password, [f'get {existing} got.txt', f'put {folder / "up.txt"} {put_name}',
                                     'pwd'], folder)
        assert (folder / 'got.txt').read_text() == 'site-content'
        assert op(admin, SITE, 'read', {'path': put_name})['content'] == base64.b64encode(b'upload-via-sftp').decode()
        # The chroot hides host files, and the forced command refuses shell commands.
        escaped = sftp_run(username, password, ['get /etc/passwd escaped.txt'], folder, expected=0)
        assert not (folder / 'escaped.txt').exists()
        shell = subprocess.run(['sshpass', '-p', password, 'ssh', '-p', '2222',
                                '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
                                '-o', 'PreferredAuthentications=password', '-o', 'PubkeyAuthentication=no',
                                f'{username}@127.0.0.1', 'id'], capture_output=True, text=True, timeout=20)
        assert shell.returncode != 0 and 'uid=' not in shell.stdout, (shell.stdout, shell.stderr)
        # Empty password update keeps the old password; a new password replaces it.
        op(owner, SITE, 'sftp_save', {'suffix': base, 'password': ''})
        sftp_run(username, password, ['pwd'], folder)
        new_password = 'Sandi-Baru-456!'
        op(owner, SITE, 'sftp_save', {'suffix': base, 'password': new_password})
        sftp_run(username, password, ['pwd'], folder, expected=1)
        sftp_run(username, new_password, ['pwd'], folder)
        # Five accounts is the limit.
        for item in other_suffixes:
            op(owner, SITE, 'sftp_save', {'suffix': item, 'password': 'Sandi-Sftp-789!'})
        assert len(op(owner, SITE, 'sftp_accounts', {})['accounts']) == 5
        assert 'Maksimal 5' in op(owner, SITE, 'sftp_save', {'suffix': 'z' + suffix, 'password': 'Sandi-Sftp-789!'})['error']
        for item in other_suffixes:
            op(owner, SITE, 'sftp_delete', {'suffix': item})
        removed = op(owner, SITE, 'sftp_delete', {'suffix': base})
        assert removed['accounts'] == []
        assert not os.path.ismount('/var/lib/hera-sftp/hp_panel_3/home')
        assert not Path('/etc/ssh/hera-sftp_config').read_text().count('Match User hs_3_')
        sftp_run(username, new_password, ['pwd'], folder, expected=1)
        print('PASS SFTP accounts: chroot, shared UID, no shell, password rotation, limit and cleanup', flush=True)
    finally:
        try:
            for account in op(admin, SITE, 'sftp_accounts', {})['accounts']:
                op(admin, SITE, 'sftp_delete', {'suffix': account['suffix']})
        except Exception as error:
            print('sftp cleanup account error', error)
        for name in (existing, put_name):
            try:
                op(admin, SITE, 'file_trash', {'path': name})
            except Exception:
                pass
        shutil.rmtree(folder, ignore_errors=True)
        for cookie in (admin, owner, other):
            api('POST', 'logout', {}, cookie, 204)


if __name__ == '__main__':
    main()
