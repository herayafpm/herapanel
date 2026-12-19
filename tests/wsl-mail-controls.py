"""Integration coverage of dashboard mail administration and mail policy."""
import base64
from email.message import EmailMessage
from http.client import HTTPConnection
from http.cookiejar import CookieJar
import imaplib
import json
from pathlib import Path
import secrets
import smtplib
import socket
import ssl
import time
from urllib.parse import urlencode
from urllib.request import HTTPSHandler, HTTPCookieProcessor, Request, build_opener

from hera_bind import HOST as PANEL_HOST, PORT as PANEL_PORT
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader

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


def quota_check(address):
    # IMAPS must report the assigned limit and reject further storage when full.
    with mail.imap(address) as user:
        quota = user.getquotaroot('INBOX')
        assert quota[0] == 'OK' and b' 1024)' in b' '.join(quota[1][1]), quota
        message = b'From: quota@aksara.mail.test\r\nSubject: kuota uji\r\n\r\n'
        assert user.append('INBOX', None, None, message + b'a' * (700 * 1024))[0] == 'OK'
        status, reply = user.append('INBOX', None, None, message + b'b' * (600 * 1024))
        assert status == 'NO' and b'OVERQUOTA' in b' '.join(reply), (status, reply)
    # Confirm the same limit is honored by Dovecot's local delivery path.
    with smtplib.LMTP('/var/spool/postfix/private/hera-lmtp', timeout=8) as client:
        try:
            client.sendmail(mail.ALICE, address, message + (b'c' * 100 + b'\r\n') * 6100)
        except smtplib.SMTPDataError as exc:
            assert exc.smtp_code == 552, (exc.smtp_code, exc.smtp_error)
        else:
            raise AssertionError('LMTP accepted a message over quota')
    print('PASS mailbox quota: 1 MiB via dashboard, rejected by IMAP and LMTP', flush=True)


def sieve_script(address, script):
    def response(stream):
        lines = []
        while line := stream.readline():
            lines.append(line)
            status = line.split(None, 1)[0]
            if status == b'OK':
                return b''.join(lines)
            assert status not in (b'NO', b'BYE'), lines
        raise AssertionError('ManageSieve connection closed')

    with socket.create_connection((mail.HOST, 4190), timeout=8) as plain:
        with plain.makefile('rb') as stream:
            assert b'STARTTLS' in response(stream)
            plain.sendall(b'STARTTLS\r\n')
            response(stream)
        with mail.TLS.wrap_socket(plain, server_hostname=mail.HOST) as connection:
            with connection.makefile('rb') as stream:
                assert b'vacation' in response(stream)
                credentials = base64.b64encode(f'\0{address}\0{mail.PASSWORDS[address]}'.encode())
                connection.sendall(b'AUTHENTICATE "PLAIN" "' + credentials + b'"\r\n')
                response(stream)
                data = script.encode()
                connection.sendall(f'PUTSCRIPT "pilot" {{{len(data)}+}}\r\n'.encode() + data + b'\r\n')
                response(stream)
                connection.sendall(b'SETACTIVE "pilot"\r\n')
                response(stream)


def webmail_filters(address):
    browser = build_opener(HTTPSHandler(context=mail.TLS), HTTPCookieProcessor(CookieJar()))
    with browser.open(mail.WEB, timeout=10) as response:
        fields = mail.Inputs(response.read().decode()).values
    fields.update(_task='login', _action='login', _user=address, _pass=mail.PASSWORDS[address])
    with browser.open(Request(mail.WEB+'?_task=login', data=urlencode(fields).encode()), timeout=10) as response:
        assert '"task":"mail"' in response.read().decode()
    with browser.open(mail.WEB + '?_task=settings&_action=plugin.managesieve', timeout=10) as response:
        filters = response.read().decode()
        assert 'Out of Office' in filters and 'Filters' in filters, 'Missing Roundcube Sieve settings'
    with browser.open(mail.WEB + '?_task=settings&_action=plugin.managesieve-vacation', timeout=10) as response:
        vacation = response.read().decode()
        assert 'Out of Office' in vacation and 'Reply message' in vacation, 'Missing Roundcube vacation page'


def smtp_rejection(sender, target, accept_local=False):
    with mail.smtp(sender) as client:
        assert client.mail(sender or mail.ALICE)[0] == 250
        code, message = client.rcpt(target)
        if accept_local:
            assert code == 250, (code, message)
        else:
            assert code >= 500, (code, message)


def main():
    suffix = secrets.token_hex(4)
    sender = f'sender-{suffix}@aksara.mail.test'
    limited = f'kuota-{suffix}@selaras.mail.test'
    receiver = f'filter-{suffix}@selaras.mail.test'
    alias = f'alias-{suffix}@aksara.mail.test'
    admin = login('admin')
    staff = login('studio')
    api('GET', 'mail', expected=401)
    api('GET', 'mail', cookie=staff, expected=403)
    api('POST', 'logout', {}, staff, 204)

    def change(action, address, **fields):
        return api('POST', 'mail', dict(action=action, address=address, **fields), admin)

    for address in (sender, limited, receiver):
        mail.PASSWORDS[address] = secrets.token_urlsafe(22)
        change('mailbox', address, quota=20, password=mail.PASSWORDS[address])
    previous = mail.PASSWORDS[limited]
    mail.PASSWORDS[limited] = secrets.token_urlsafe(22)
    change('mailbox', limited, quota=1, password=mail.PASSWORDS[limited])
    with imaplib.IMAP4_SSL(mail.HOST, 1993, ssl_context=mail.TLS, timeout=10) as client:
        try:
            client.login(limited, previous)
        except imaplib.IMAP4.error:
            pass
        else:
            raise AssertionError('Old mailbox password still works')
    change('alias', alias, target=receiver)
    point = f'Alias-{suffix}'
    mail.send(sender, alias, point)
    with mail.imap(receiver) as user:
        assert mail.wait_for(user, point)
        assert user.create('Proyek')[0] == 'OK'
    change('alias', alias, target=limited)
    point = f'Alias-Pindah-{suffix}'
    mail.send(sender, alias, point)
    with mail.imap(limited) as user:
        assert mail.wait_for(user, point)
    change('remove_alias', alias)
    smtp_rejection(sender, alias)
    smtp_rejection(None, receiver)  # The unauthenticated ingress may not spoof a local address.
    print('PASS admin auth, mailbox provisioning/password reset, alias routing/change/removal', flush=True)

    quota_check(limited)
    filter_subject, vacation_subject = f'Proyek-{suffix}', f'Cuti-{suffix}'
    vacation_reply = f'Balasan-{suffix}'
    sieve_script(receiver, f'''require ["fileinto", "vacation"];
if header :contains "Subject" "{filter_subject}" {{
  fileinto "Proyek";
  stop;
}}
if header :contains "Subject" "{vacation_subject}" {{
  vacation :days 1 :subject "{vacation_reply}" :addresses ["{receiver}"] "Sedang cuti.";
}}
''')
    webmail_filters(receiver)
    mail.send(sender, receiver, filter_subject)
    with mail.imap(receiver) as user:
        assert user.select('Proyek')[0] == 'OK'
        assert mail.wait_for(user, filter_subject)
        assert user.select('INBOX')[0] == 'OK'
        assert not mail.ids(user, filter_subject)
    mail.send(sender, receiver, vacation_subject)
    with mail.imap(sender) as user:
        reply = mail.wait_for(user, vacation_reply)
        assert b'Sedang cuti.' in user.uid('FETCH', reply, '(BODY.PEEK[TEXT])')[1][0][1]
        mail.send(sender, receiver, vacation_subject)
        with mail.imap(receiver) as inbox:
            for _ in range(40):
                if len(mail.ids(inbox, vacation_subject)) == 2:
                    break
                time.sleep(.2)
            assert len(mail.ids(inbox, vacation_subject)) == 2
        assert len(mail.ids(user, vacation_reply)) == 1
    print('PASS ManageSieve TLS, Roundcube Filters/Vacation, delivery rule and vacation suppression', flush=True)

    for i in range(10):
        mail.send(limited, receiver, f'Laju-{suffix}-{i}')
    try:
        mail.send(limited, receiver, f'Laju-{suffix}-blocked')
    except smtplib.SMTPDataError as exc:
        assert exc.smtp_code == 451 and b'rate limit' in exc.smtp_error, (exc.smtp_code, exc.smtp_error)
    else:
        raise AssertionError('11th recipient was accepted')
    mail.send(sender, receiver, f'Tidak-Terdampak-{suffix}')
    print('PASS rate: 10 recipients accepted, 11th deferred, separate sender unaffected', flush=True)
    api('POST', 'logout', {}, admin, 204)
    print('Fixtures:', sender, limited, receiver, flush=True)


if __name__ == '__main__':
    main()
