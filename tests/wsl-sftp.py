"""Integration test for per-site chrooted SFTP accounts over real OpenSSH in the lab."""
from http.client import HTTPConnection
import base64
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import time

from hera_bind import HOST, PORT

SITE = 3
DOMAIN = 'selaras.example'
AUTHORIZED = Path('/etc/ssh/hera-sftp-authorized-keys')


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


def sftp_key_run(username, key_file, commands, folder, expected=0):
    result = subprocess.run(['sftp', '-i', str(key_file), '-P', '2222',
                             '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes',
                             '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
                             '-o', 'PreferredAuthentications=publickey', '-o', 'PasswordAuthentication=no',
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
    key_file = folder / 'id_ed25519'
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'lab sftp', '-f', str(key_file)], check=True)
    public_line = Path(str(key_file) + '.pub').read_text().strip()
    (folder / 'up.txt').write_text('upload-via-sftp')
    test_name = 'sftp-' + suffix + '.txt'
    put_name = 'sftp-put-' + suffix + '.txt'
    key_put_name = 'sftp-key-put-' + suffix + '.txt'
    try:
        api('POST', 'ops', dict(site=SITE, kind='sftp_accounts', payload={}), other, expected=403)
        api('POST', 'ops', dict(site=SITE, kind='sftp_key_add', payload={'suffix': base, 'key': 'x'}), other, expected=403)
        api('POST', 'ops', dict(site=SITE, kind='sftp_key_delete', payload={'suffix': base, 'fingerprint': 'x'}), other, expected=403)
        api('POST', 'ops', dict(site=SITE, kind='sftp_host_rotate', payload={}), owner, expected=403)
        api('POST', 'ops', dict(site=SITE, kind='sftp_host_rotate', payload={'extra': 1}), admin, expected=400)
        assert op(owner, SITE, 'sftp_accounts', {})['accounts'] == []
        api('POST', 'ops', dict(site=SITE, kind='sftp_save', payload={'suffix': base}), owner, expected=400)
        api('POST', 'ops', dict(site=SITE, kind='sftp_save', payload={'suffix': 'a' * 13, 'password': password}), owner, expected=400)
        api('POST', 'ops', dict(site=SITE, kind='sftp_save', payload={'suffix': base, 'password': '', 'password_disabled': True, 'key': 'x' * 4097}), owner, expected=400)
        api('POST', 'ops', dict(site=SITE, kind='sftp_save', payload={'suffix': base, 'password': password, 'read_only': 'yes'}), owner, expected=400)
        api('POST', 'ops', dict(site=SITE, kind='sftp_delete', payload={'suffix': 'x', 'extra': 1}), owner, expected=400)
        api('POST', 'ops', dict(site=SITE, kind='sftp_key_add', payload={'suffix': base, 'key': 'x' * 4097}), owner, expected=400)
        api('POST', 'ops', dict(site=SITE, kind='sftp_key_add', payload={'suffix': base, 'key': 'x', 'extra': 1}), owner, expected=400)
        api('POST', 'ops', dict(site=SITE, kind='sftp_key_delete', payload={'suffix': base, 'fingerprint': 'A' * 101}), owner, expected=400)
        assert 'error' in op(owner, SITE, 'sftp_save', {'suffix': 'Bad', 'password': password})
        assert 'error' in op(owner, SITE, 'sftp_save', {'suffix': base, 'password': 'pendek'})
        assert 'error' in op(owner, SITE, 'sftp_save', {'suffix': base, 'password': ''})

        # A panel file created by the site is visible through SFTP (the account shares the site UID).
        existing = suffix + '-existing.txt'
        content = base64.b64encode(b'site-content').decode()
        assert 'version' in op(admin, SITE, 'write', {'path': existing, 'content': content})
        created = op(owner, SITE, 'sftp_save', {'suffix': base, 'password': password})
        assert created['accounts'] == [{'username': username, 'suffix': base, 'password': True, 'read_only': False, 'keys': []}], created
        baseline_host_fp = created['host_key']['fingerprint']
        assert re.fullmatch(r'SHA256:[A-Za-z0-9+/]{43}', baseline_host_fp) and created['host_key']['type'] == 'ssh-ed25519'
        host_key = Path('/etc/ssh/hera-sftp_host_ed25519_key')
        host_pub = Path('/etc/ssh/hera-sftp_host_ed25519_key.pub')
        assert host_key.is_file() and host_pub.is_file()
        assert stat.S_IMODE(host_key.stat().st_mode) == 0o600 and host_key.stat().st_uid == 0
        assert stat.S_IMODE(host_pub.stat().st_mode) == 0o644 and host_pub.stat().st_uid == 0
        site_user = pwd.getpwnam('hp_panel_3')
        assert pwd.getpwnam(username).pw_uid == site_user.pw_uid
        assert os.path.ismount('/var/lib/hera-sftp/hp_panel_3/home')
        assert username in Path('/etc/ssh/hera-sftp_config').read_text()

        assert 'error' in op(owner, SITE, 'sftp_key_add', {'suffix': base, 'key': 'bukan-kunci'})
        assert 'error' in op(owner, SITE, 'sftp_key_add', {'suffix': 'tidakada', 'key': public_line})
        added = op(owner, SITE, 'sftp_key_add', {'suffix': base, 'key': '  ' + public_line + '  '})
        assert len(added['accounts'][0]['keys']) == 1, added
        key_info = added['accounts'][0]['keys'][0]
        assert re.fullmatch(r'SHA256:[A-Za-z0-9+/]{43}', key_info['fingerprint']) and key_info['type'] == 'ssh-ed25519' and key_info['comment'] == 'lab sftp', key_info
        auth_file = AUTHORIZED / username
        assert auth_file.read_text() == public_line + '\n'
        assert stat.S_IMODE(auth_file.stat().st_mode) == 0o644 and auth_file.stat().st_uid == 0
        assert 'error' in op(owner, SITE, 'sftp_key_add', {'suffix': base, 'key': public_line})

        sftp_run(username, password, [f'get {existing} got.txt', f'put {folder / "up.txt"} {put_name}',
                                     'pwd'], folder)
        assert (folder / 'got.txt').read_text() == 'site-content'
        assert op(admin, SITE, 'read', {'path': put_name})['content'] == base64.b64encode(b'upload-via-sftp').decode()
        # An added SSH key logs in over SFTP only; removing it revokes access immediately.
        sftp_key_run(username, key_file, [f'get {existing} got-key.txt', f'put {folder / "up.txt"} {key_put_name}', 'pwd'], folder)
        assert (folder / 'got-key.txt').read_text() == 'site-content'
        assert op(admin, SITE, 'read', {'path': key_put_name})['content'] == base64.b64encode(b'upload-via-sftp').decode()
        key_shell = subprocess.run(['ssh', '-i', str(key_file), '-p', '2222',
                                    '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes',
                                    '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
                                    '-o', 'PreferredAuthentications=publickey', '-o', 'PasswordAuthentication=no',
                                    f'{username}@127.0.0.1', 'id'], capture_output=True, text=True, timeout=20)
        assert key_shell.returncode != 0 and 'uid=' not in key_shell.stdout, (key_shell.stdout, key_shell.stderr)
        removed_key = op(owner, SITE, 'sftp_key_delete', {'suffix': base, 'fingerprint': key_info['fingerprint']})
        assert removed_key['accounts'][0]['keys'] == [] and not auth_file.exists()
        sftp_key_run(username, key_file, ['pwd'], folder, expected=1)
        assert 'error' in op(owner, SITE, 'sftp_key_delete', {'suffix': base, 'fingerprint': key_info['fingerprint']})
        # Password authentication can be disabled only while a key exists, and then re-enabled.
        assert 'error' in op(owner, SITE, 'sftp_save', {'suffix': base, 'password': '', 'password_disabled': True})
        readded = op(owner, SITE, 'sftp_key_add', {'suffix': base, 'key': public_line})
        assert len(readded['accounts'][0]['keys']) == 1
        disabled = op(owner, SITE, 'sftp_save', {'suffix': base, 'password': '', 'password_disabled': True})
        assert disabled['accounts'][0]['password'] is False
        sftp_run(username, password, ['pwd'], folder, expected=1)
        sftp_key_run(username, key_file, ['pwd'], folder)
        assert 'error' in op(owner, SITE, 'sftp_key_delete', {'suffix': base, 'fingerprint': key_info['fingerprint']})
        enabled = op(owner, SITE, 'sftp_save', {'suffix': base, 'password': password, 'password_disabled': False})
        assert enabled['accounts'][0]['password'] is True
        sftp_run(username, password, ['pwd'], folder)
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
        # Five accounts is the limit; the first is created key-only with a public key.
        for index, item in enumerate(other_suffixes):
            if index == 0:
                payload = {'suffix': item, 'password': '', 'password_disabled': True, 'key': public_line, 'read_only': True}
                saved = op(owner, SITE, 'sftp_save', payload)
                limited = next(account for account in saved['accounts'] if account['suffix'] == item)
                assert limited['password'] is False and limited['read_only'] is True and limited['keys']
                sftp_key_run('hs_3_' + item, key_file, ['pwd'], folder)
                sftp_key_run('hs_3_' + item, key_file, [f'get {existing} ro-got.txt'], folder)
                assert (folder / 'ro-got.txt').read_text() == 'site-content'
                ro_put = 'sftp-readonly-' + suffix + '.txt'
                denied = sftp_key_run('hs_3_' + item, key_file, [f'put {folder / "up.txt"} {ro_put}'], folder)
                assert 'Permission denied' in denied.stderr, denied.stderr
                assert 'error' in op(admin, SITE, 'read', {'path': ro_put})
                writable = op(owner, SITE, 'sftp_save', {'suffix': item, 'password': '', 'password_disabled': True, 'read_only': False})
                assert next(account for account in writable['accounts'] if account['suffix'] == item)['read_only'] is False
                sftp_key_run('hs_3_' + item, key_file, [f'put {folder / "up.txt"} {ro_put}'], folder)
                assert op(admin, SITE, 'read', {'path': ro_put})['content'] == base64.b64encode(b'upload-via-sftp').decode()
                op(admin, SITE, 'file_trash', {'path': ro_put})
            else:
                op(owner, SITE, 'sftp_save', {'suffix': item, 'password': 'Sandi-Sftp-789!'})
        assert len(op(owner, SITE, 'sftp_accounts', {})['accounts']) == 5
        assert 'Maksimal 5' in op(owner, SITE, 'sftp_save', {'suffix': 'z' + suffix, 'password': 'Sandi-Sftp-789!'})['error']
        for item in other_suffixes:
            op(owner, SITE, 'sftp_delete', {'suffix': item})
        assert not (AUTHORIZED / ('hs_3_' + other_suffixes[0])).exists()
        assert auth_file.exists()
        assert Path('/etc/ssh/hera-sftp_config').read_text().count('Ciphers chacha20-poly1305@openssh.com') == 1
        rotated = op(admin, SITE, 'sftp_host_rotate', {})
        assert rotated['host_key']['fingerprint'] != baseline_host_fp and rotated['host_key']['type'] == 'ssh-ed25519'
        assert stat.S_IMODE(host_key.stat().st_mode) == 0o600 and stat.S_IMODE(host_pub.stat().st_mode) == 0o644
        sftp_run(username, new_password, ['pwd'], folder)
        sftp_key_run(username, key_file, ['pwd'], folder)
        # Password accounts can be switched read-only without replacing the password.
        limited_base = op(owner, SITE, 'sftp_save', {'suffix': base, 'password': '', 'read_only': True})
        assert limited_base['accounts'][0]['read_only'] is True and limited_base['accounts'][0]['password'] is True
        sftp_run(username, new_password, [f'get {existing} ro-base.txt'], folder)
        assert (folder / 'ro-base.txt').read_text() == 'site-content'
        base_put = 'sftp-readonly-base-' + suffix + '.txt'
        denied = sftp_run(username, new_password, [f'put {folder / "up.txt"} {base_put}'], folder)
        assert 'Permission denied' in denied.stderr, denied.stderr
        assert 'error' in op(admin, SITE, 'read', {'path': base_put})
        removed = op(owner, SITE, 'sftp_delete', {'suffix': base})
        assert removed['accounts'] == [] and not auth_file.exists()
        assert not os.path.ismount('/var/lib/hera-sftp/hp_panel_3/home')
        assert not Path('/etc/ssh/hera-sftp_config').read_text().count('Match User hs_3_')
        sftp_run(username, new_password, ['pwd'], folder, expected=1)
        print('PASS SFTP accounts: chroot, shared UID, no shell, password rotation, SSH keys, key-only, host rotation, limit and cleanup', flush=True)
    finally:
        try:
            for account in op(admin, SITE, 'sftp_accounts', {})['accounts']:
                op(admin, SITE, 'sftp_delete', {'suffix': account['suffix']})
        except Exception as error:
            print('sftp cleanup account error', error)
        for item in [base] + other_suffixes:
            try:
                (AUTHORIZED / ('hs_3_' + item)).unlink(missing_ok=True)
            except OSError:
                pass
        for name in (existing, put_name, key_put_name):
            try:
                op(admin, SITE, 'file_trash', {'path': name})
            except Exception:
                pass
        shutil.rmtree(folder, ignore_errors=True)
        for cookie in (admin, owner, other):
            api('POST', 'logout', {}, cookie, 204)


if __name__ == '__main__':
    main()
