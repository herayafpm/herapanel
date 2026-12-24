"""Integration coverage for local SpamAssassin antispam through the panel and real Postfix."""
from http.client import HTTPConnection
from email.message import EmailMessage
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import imaplib
import json
from pathlib import Path
import secrets
import subprocess
import time

from hera_bind import HOST as PANEL_HOST, PORT as PANEL_PORT

spec = spec_from_loader('wsl_mail', SourceFileLoader('wsl_mail', str(Path(__file__).with_name('wsl-mail.py'))))
mail = module_from_spec(spec)
spec.loader.exec_module(mail)


def api(method, endpoint, body=None, cookie='', expected=200, expect_error=False):
    conn = HTTPConnection(PANEL_HOST, PANEL_PORT, timeout=30)
    try:
        conn.request(method, '/api/' + endpoint, json.dumps(body) if body is not None else None,
                     {'X-Hera': '1', 'Content-Type': 'application/json', 'Cookie': cookie})
        response = conn.getresponse()
        data = response.read()
        assert response.status == expected, (endpoint, response.status, data[:200])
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


def send_external(sender, recipient, subject):
    note = EmailMessage()
    note['From'], note['To'], note['Subject'] = sender, recipient, subject
    note.set_content('Buy cheap medicine and win a lottery now.')
    with mail.smtp(None) as client:
        assert client.send_message(note) == {}


def headers(address, subject):
    error = None
    for _ in range(5):
        try:
            with mail.imap(address) as user:
                uid = mail.wait_for(user, subject)
                typ, data = user.uid('FETCH', uid, '(BODY.PEEK[HEADER.FIELDS (X-SPAM-FLAG X-SPAM-STATUS SUBJECT)])')
                assert typ == 'OK' and data, data
                return b'\n'.join(item[1] for item in data if isinstance(item, tuple)).decode('utf-8', 'replace')
        except (imaplib.IMAP4.abort, OSError) as exc:
            error = exc
            time.sleep(.3)
    raise error


def purge(address, subjects):
    with mail.imap(address) as user:
        for subject in subjects:
            for uid in mail.ids(user, subject):
                user.uid('STORE', uid, '+FLAGS.SILENT', '(\\Deleted)')
        user.expunge()


def main():
    suffix = secrets.token_hex(4)
    spam_sender = f'spam-{suffix}@example.test'
    ham_sender = f'friend-{suffix}@example.test'
    spam_subject = f'Antispam-{suffix}'
    ham_subject = f'Ham-{suffix}'
    admin, owner, other = login('admin'), login('selaras'), login('aksara')
    initial = None
    try:
        listing = api('GET', 'mail', None, admin)
        initial = listing['antispam']
        assert initial == dict(enabled=False, required_score=5, whitelist=[], blacklist=[], rewrite_subject=False), initial
        api('POST', 'mail', {'action': 'antispam_save', 'enabled': True, 'required_score': 3,
                             'whitelist': [ham_sender], 'blacklist': [spam_sender], 'rewrite_subject': True},
            owner, expected=403)
        rejected = api('POST', 'mail', {'action': 'antispam_save', 'enabled': True, 'required_score': 99,
                                        'whitelist': [], 'blacklist': [], 'rewrite_subject': False}, admin, expect_error=True)
        assert 'Skor spam' in rejected['error'], rejected
        saved = api('POST', 'mail', {'action': 'antispam_save', 'enabled': True, 'required_score': 3,
                                     'whitelist': [ham_sender], 'blacklist': [spam_sender], 'rewrite_subject': True}, admin)
        assert saved['antispam'] == dict(enabled=True, required_score=3, whitelist=[ham_sender],
                                         blacklist=[spam_sender], rewrite_subject=True), saved['antispam']
        config = Path('/etc/spamassassin/zz-hera-antispam.cf').read_text()
        assert 'required_score 3' in config and f'whitelist_from {ham_sender}' in config
        assert f'blacklist_from {spam_sender}' in config and 'rewrite_header Subject [SPAM]' in config
        main_cf = Path('/etc/hera-mail/postfix/main.cf').read_text()
        assert '# hera-antispam-begin' in main_cf and 'smtpd_milters = unix:/var/spool/postfix/spamass/spamass.sock' in main_cf
        for service in ('spamd.service', 'spamass-milter.service', 'hera-mail-postfix.service'):
            assert subprocess.run(['systemctl', 'is-active', '--quiet', service]).returncode == 0, service
        # A blacklisted sender is tagged, its subject is rewritten and X-Spam headers are delivered.
        send_external(spam_sender, mail.ALICE, spam_subject)
        raw = headers(mail.ALICE, spam_subject)
        assert 'X-Spam-Flag: YES' in raw and f'[SPAM] {spam_subject}' in raw, raw
        assert 'X-Spam-Status: Yes' in raw and ('USER_IN_BLOCKLIST' in raw or 'USER_IN_BLACKLIST' in raw), raw
        # A whitelisted sender stays ham and is not subject-rewritten.
        send_external(ham_sender, mail.ALICE, ham_subject)
        raw = headers(mail.ALICE, ham_subject)
        assert f'Subject: {ham_subject}' in raw and '[SPAM]' not in raw, raw
        assert 'X-Spam-Flag: YES' not in raw and 'X-Spam-Status: No' in raw, raw
        print('PASS local antispam: admin settings, real Postfix milter, blacklist tagging and whitelist', flush=True)
    finally:
        if initial is not None:
            try:
                api('POST', 'mail', {'action': 'antispam_save', **initial}, admin)
                assert Path('/etc/spamassassin/zz-hera-antispam.cf').read_text().find('required_score 5') >= 0
                assert '# hera-antispam-begin' not in Path('/etc/hera-mail/postfix/main.cf').read_text()
            except Exception as error:
                print('antispam cleanup error', error)
        try:
            purge(mail.ALICE, [spam_subject, ham_subject])
        except Exception as error:
            print('antispam mailbox cleanup error', error)
        for cookie in (admin, owner, other):
            api('POST', 'logout', {}, cookie, 204)


if __name__ == '__main__':
    main()
