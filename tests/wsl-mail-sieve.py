"""Integration coverage of panel-managed Sieve filters and vacation replies in the WSL lab."""
from http.client import HTTPConnection
import json
from pathlib import Path
import secrets
import subprocess
import time
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader

from hera_bind import HOST as PANEL_HOST, PORT as PANEL_PORT

spec = spec_from_loader('wsl_mail', SourceFileLoader('wsl_mail', str(Path(__file__).with_name('wsl-mail.py'))))
mail = module_from_spec(spec)
spec.loader.exec_module(mail)


def api(method, endpoint, body=None, cookie='', expected=200, expect_error=False):
    conn = HTTPConnection(PANEL_HOST, PANEL_PORT, timeout=20)
    try:
        conn.request(method, '/api/' + endpoint, json.dumps(body) if body is not None else None,
                     {'X-Hera': '1', 'Content-Type': 'application/json', 'Cookie': cookie})
        response = conn.getresponse()
        data = response.read()
        assert response.status == expected, (endpoint, response.status, data[:180])
        if endpoint == 'login':
            return response.getheader('Set-Cookie').split(';')[0]
        if data and expected == 200:
            result = json.loads(data)
            assert ('error' in result) == expect_error, result
            return result
    finally:
        conn.close()


def login(name):
    passwords = dict(line.split() for line in Path('/root/hera-panel-login').read_text().splitlines())
    return api('POST', 'login', {'name': name, 'password': passwords[name]}, expected=204)


def main():
    suffix = secrets.token_hex(4)
    address = f'sieve-{suffix}@selaras.mail.test'
    filter_subject = f'Filter-{suffix}'
    vacation_subject = f'Cuti-{suffix}'
    reply_subject = f'Balasan-{suffix}'
    password = secrets.token_urlsafe(22)
    admin, owner, other = login('admin'), login('selaras'), login('aksara')
    api('POST', 'mail', dict(action='mailbox', address=address, quota=20, password=password), admin)
    mail.PASSWORDS[address] = password
    # The owning customer can manage its own mailbox; another customer cannot.
    api('POST', 'mail', dict(action='sieve_get', address=address), other, expected=403)
    initial = api('POST', 'mail', dict(action='sieve_get', address=address), owner)
    assert initial['sieve'] == dict(rules=[], vacation=dict(enabled=False, subject='', message='', days=7),
                                    antispam=dict(enabled=False, action='junk', whitelist=[], blacklist=[]),
                                    active='', script_active=False, previous='', scripts=[]), initial['sieve']
    defaults = initial['sieve']['vacation']
    rejected = api('POST', 'mail', dict(action='sieve_save', address=address,
                                        rules=[dict(field='body', op='contains', value='x', action='discard', target='')],
                                        vacation=defaults), owner, expect_error=True)
    assert 'Header filter' in rejected['error'], rejected
    rejected = api('POST', 'mail', dict(action='sieve_save', address=address, rules=[],
                                        vacation=dict(defaults, enabled=True, subject='', message='', days=1)),
                   owner, expect_error=True)
    assert 'Subjek balasan' in rejected['error'], rejected
    rules = [
        dict(field='subject', op='contains', value=filter_subject, action='folder', target='Panel'),
    ]
    rejected = api('POST', 'mail', dict(action='sieve_save', address=address,
                                        rules=[dict(field='subject', op='contains', value='x', action='redirect', target=mail.BUDI)],
                                        vacation=defaults), owner, expect_error=True)
    assert 'Tindakan filter' in rejected['error'], rejected
    vacation = dict(enabled=True, subject=reply_subject, message='Sedang cuti.\nBaris kedua.', days=1)
    reply = api('POST', 'mail', dict(action='sieve_save', address=address, rules=rules, vacation=vacation), owner)
    info = reply['sieve']
    assert info['active'] == 'hera-panel' and info['script_active'] is True
    assert info['rules'] == rules and info['vacation'] == vacation and info['scripts'] == ['hera-panel'], info
    script = subprocess.run(['doveadm', '-c', '/etc/hera-mail/dovecot.conf', 'sieve', 'list', '-u', address],
                            check=True, capture_output=True, text=True).stdout
    assert script.strip().endswith('hera-panel ACTIVE'), script
    with mail.imap(address) as user:
        assert user.create('Panel')[0] == 'OK'
    # Filtered mail goes to the folder and not to INBOX.
    mail.send(mail.ALICE, address, filter_subject)
    with mail.imap(address) as user:
        assert user.select('Panel')[0] == 'OK'
        assert mail.wait_for(user, filter_subject)
        assert user.select('INBOX')[0] == 'OK'
        assert not mail.ids(user, filter_subject)
    # Vacation replies once per sender and interval.
    mail.send(mail.ALICE, address, vacation_subject)
    with mail.imap(address) as user:
        assert mail.wait_for(user, vacation_subject)
    with mail.imap(mail.ALICE) as sender:
        reply_uid = mail.wait_for(sender, reply_subject)
        body = sender.uid('FETCH', reply_uid, '(BODY.PEEK[TEXT])')[1][0][1]
        assert b'Sedang cuti.' in body and b'Baris kedua.' in body, body
    mail.send(mail.ALICE, address, vacation_subject)
    with mail.imap(address) as user:
        for _ in range(50):
            if len(mail.ids(user, vacation_subject)) == 2:
                break
            time.sleep(.2)
        assert len(mail.ids(user, vacation_subject)) == 2
    with mail.imap(mail.ALICE) as sender:
        assert len(mail.ids(sender, reply_subject)) == 1
    # Clearing filters deactivates and removes the panel script; mail is delivered normally again.
    cleared = api('POST', 'mail', dict(action='sieve_save', address=address, rules=[], vacation=defaults), owner)
    assert cleared['sieve']['active'] == '' and cleared['sieve']['script_active'] is False
    assert cleared['sieve']['rules'] == [] and cleared['sieve']['scripts'] == []
    listed = subprocess.run(['doveadm', '-c', '/etc/hera-mail/dovecot.conf', 'sieve', 'list', '-u', address],
                            check=True, capture_output=True, text=True).stdout
    assert 'hera-panel' not in listed, listed
    after_subject = f'Setelah-{suffix}'
    mail.send(mail.ALICE, address, after_subject)
    with mail.imap(address) as user:
        assert user.select('INBOX')[0] == 'OK'
        assert mail.wait_for(user, after_subject)
    print('PASS panel Sieve filters: folder, discard validation, vacation once, clear and normal delivery', flush=True)
    for cookie in (admin, owner, other):
        api('POST', 'logout', {}, cookie, 204)


if __name__ == '__main__':
    main()
