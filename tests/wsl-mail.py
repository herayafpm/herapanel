"""Run as root against the two preconfigured synthetic mailboxes."""
from email.message import EmailMessage
from html.parser import HTMLParser
from http.cookiejar import CookieJar
import imaplib
from pathlib import Path
import re
import secrets
import smtplib
import ssl
import subprocess
import time
from urllib.parse import urlencode
from urllib.request import HTTPSHandler, HTTPCookieProcessor, Request, build_opener

ALICE = 'alice@aksara.mail.test'
BUDI = 'budi@selaras.mail.test'
HOST = '127.0.0.1'
WEB = f'https://{HOST}:19443/'
TLS = ssl.create_default_context(cafile='/etc/hera-mail/tls/ca.crt')
PASSWORDS = dict(line.split() for line in Path('/root/hera-mail-login').read_text().splitlines())
RUN = secrets.token_hex(5)


def smtp(auth=None):
    client = smtplib.SMTP(HOST, 1587 if auth else 2525, timeout=10)
    client.ehlo()
    client.starttls(context=TLS)
    client.ehlo()
    if auth:
        client.login(auth, PASSWORDS[auth])
    return client


def send(sender, recipient, subject):
    note = EmailMessage()
    note['From'], note['To'], note['Subject'] = sender, recipient, subject
    note.set_content(f'Pesan uji {subject}')
    with smtp(sender) as client:
        assert client.send_message(note) == {}


def imap(address):
    client = imaplib.IMAP4_SSL(HOST, 1993, ssl_context=TLS, timeout=10)
    client.login(address, PASSWORDS[address])
    assert client.select('INBOX')[0] == 'OK'
    return client


def ids(client, subject):
    status, rows = client.uid('SEARCH', None, 'HEADER', 'Subject', subject)
    assert status == 'OK', rows
    return rows[0].split()


def wait_for(client, subject):
    for _ in range(50):
        found = ids(client, subject)
        if found:
            return found[0]
        time.sleep(.2)
    raise AssertionError(f'Message not delivered: {subject}')


def test_relay():
    for account in (None, ALICE):
        with smtp(account) as client:
            assert client.mail(ALICE if account else 'fixture@unhosted.invalid')[0] == 250
            code, message = client.rcpt('relay@unhosted.invalid')
            assert code >= 500 and b'relay' in message.lower(), (code, message)
    with smtplib.SMTP(HOST, 1587, timeout=10) as client:
        assert client.mail(ALICE)[0] == 530
        client.starttls(context=TLS)
        client.ehlo()
        assert client.mail(ALICE)[0] == 250
        assert client.rcpt(BUDI)[0] >= 500
    with smtp(ALICE) as client:
        assert client.mail(BUDI)[0] == 250
        code, reply = client.rcpt(BUDI)
        assert code >= 500 and b'not owned' in reply.lower(), (code, reply)
    with smtp() as client:
        assert client.mail('fixture@unhosted.invalid')[0] == 250
        code, reply = client.rcpt('unknown@selaras.mail.test')
        assert code == 550 and b'unknown' in reply.lower(), (code, reply)
    print('PASS relay denied, TLS and submission authentication required, sender spoofing denied', flush=True)


class Inputs(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.values = {}
        self.sender_select = False
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'input' and attrs.get('type') == 'hidden' and 'name' in attrs:
            self.values[attrs['name']] = attrs.get('value', '')
        if tag == 'select':
            self.sender_select = attrs.get('name') == '_from'
        if tag == 'option' and self.sender_select and attrs.get('value'):
            self.values.setdefault('_from', attrs['value'])

    def handle_endtag(self, tag):
        if tag == 'select':
            self.sender_select = False


def test_webmail(inbound_uid, subject, outbound_subject):
    browser = build_opener(HTTPSHandler(context=TLS), HTTPCookieProcessor(CookieJar()))

    def request(query='', data=None, headers=None):
        arguments = urlencode(data).encode() if data is not None else None
        with browser.open(Request(WEB + query, data=arguments, headers=headers or {}), timeout=10) as response:
            return response.read().decode(errors='replace')

    login = request()
    fields = Inputs(login).values
    assert fields['_token']
    fields.update(_task='login', _action='login', _user=BUDI, _pass=PASSWORDS[BUDI])
    mailbox = request('?_task=login', fields, {'Origin': WEB.rstrip('/'), 'Referer': WEB})
    assert '"task":"mail"' in mailbox and '"action":"login"' not in mailbox
    message = request(f'?_task=mail&_action=show&_mbox=INBOX&_uid={inbound_uid.decode()}')
    assert f'Pesan uji {subject}' in message
    compose = request('?_task=mail&_action=compose')
    fields = Inputs(compose).values
    assert fields['_id'] and fields.get('_from'), list(fields)
    fields.update(_task='mail', _action='send', _to=ALICE, _subject=outbound_subject,
                  _message='Balasan via Hera Webmail', _is_html='0')
    request('?_task=mail&_action=send', fields, {'Origin': WEB.rstrip('/'), 'Referer': WEB})
    print('PASS Roundcube login and message read via verified HTTPS', flush=True)


def mailbox_tool(*args):
    return subprocess.check_output(['/opt/hera/mailbox-backup.py', *args], text=True, timeout=90).strip()


def test_mailboxes():
    inbound, outbound, latest = (f'hera-{kind}-{RUN}' for kind in ('in', 'reply', 'new'))
    send(ALICE, BUDI, inbound)
    with imap(BUDI) as budi, imap(ALICE) as alice:
        uid = wait_for(budi, inbound)
        assert not ids(alice, inbound)
        assert b'Pesan uji' in budi.uid('FETCH', uid, '(BODY.PEEK[TEXT])')[1][0][1]
        test_webmail(uid, inbound, outbound)
        reply = wait_for(alice, outbound)
        assert b'Balasan via Hera Webmail' in alice.uid('FETCH', reply, '(BODY.PEEK[TEXT])')[1][0][1]
        assert not ids(budi, outbound)
        quota = budi.getquotaroot('INBOX')
        assert quota[0] == 'OK' and b'STORAGE' in b' '.join(quota[1][1]), quota
        print('PASS two-way interdomain delivery, IMAPS inbox isolation and quota', flush=True)
        snapshot = mailbox_tool('backup', BUDI)
        assert re.fullmatch('[a-f0-9]{64}', snapshot)
        send(ALICE, BUDI, latest)
        wait_for(budi, latest)
        assert budi.uid('STORE', uid, '+FLAGS.SILENT', r'(\Deleted)')[0] == 'OK'
        assert budi.uid('EXPUNGE', uid)[0] == 'OK'
        assert not ids(budi, inbound)
        before = alice.uid('SEARCH', None, 'ALL')[1]
        prefix = mailbox_tool('restore', BUDI, snapshot)
        assert budi.select(prefix + '/INBOX')[0] == 'OK'
        assert ids(budi, inbound) and not ids(budi, latest)
        assert budi.select('INBOX')[0] == 'OK'
        assert ids(budi, latest) and not ids(budi, inbound)
        assert alice.uid('SEARCH', None, 'ALL')[1] == before
        assert not any(prefix.encode() in entry for entry in alice.list()[1] if entry)
        print(f'PASS single-mailbox Restic restore into {prefix}/INBOX, newer live mail preserved', flush=True)


if __name__ == '__main__':
    test_relay()
    test_mailboxes()
