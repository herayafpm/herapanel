"""Integration test for optional outbound relay and OpenDKIM signing on the WSL mail lab."""
import base64
import os
from pathlib import Path
import secrets
import shutil
import smtplib
import socket
import ssl
import subprocess
import sys
import threading
import time

import dkim
from hera_bind import HOST

ROOT = Path(__file__).resolve().parents[1]
CONFIG = Path('/etc/hera-mail')
POSTFIX = CONFIG / 'postfix'
MAIN = POSTFIX / 'main.cf'
MASTER = POSTFIX / 'master.cf'
OUTBOUND = CONFIG / 'outbound.json'
DOMAIN = 'aksara.mail.test'
SENDER = 'alice@aksara.mail.test'
SELECTOR = 'test' + secrets.token_hex(3)


def measure(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


class Sink(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(1)
        self.sock.settimeout(20)
        self.port = self.sock.getsockname()[1]
        self.message = None
        self.error = None

    def run(self):
        try:
            conn, _ = self.sock.accept()
            conn.settimeout(20)
            f = conn.makefile('rb')
            conn.sendall(b'220 sink ESMTP\r\n')
            lines, data = [], False
            while True:
                line = f.readline()
                if not line:
                    break
                if data:
                    if line == b'.\r\n':
                        data = False
                        self.message = b''.join(lines)
                        conn.sendall(b'250 queued\r\n')
                    else:
                        lines.append(line[1:] if line.startswith(b'..') else line)
                    continue
                upper = line.upper()
                if upper.startswith((b'EHLO', b'HELO')):
                    conn.sendall(b'250-sink\r\n250 OK\r\n')
                elif upper.startswith((b'MAIL FROM', b'RCPT TO')):
                    conn.sendall(b'250 OK\r\n')
                elif upper.startswith(b'DATA'):
                    data = True
                    conn.sendall(b'354 go\r\n')
                elif upper.startswith(b'QUIT'):
                    conn.sendall(b'221 bye\r\n')
                    break
                else:
                    conn.sendall(b'250 OK\r\n')
            conn.close()
        except Exception as error:
            self.error = error
        finally:
            self.sock.close()


def main():
    if os.geteuid() != 0:
        raise SystemExit('Run as root in the WSL mail lab.')
    if not Path('/usr/sbin/opendkim').is_file():
        raise SystemExit('Paket opendkim belum terpasang.')
    old_main, old_master = measure(MAIN), measure(MASTER)
    old_files = {path: measure(path) for path in (
        OUTBOUND, CONFIG / 'opendkim.conf', POSTFIX / 'outbound-sasl', POSTFIX / 'outbound-sasl.db')}
    had_tables = (CONFIG / 'opendkim').exists()
    had_dkim_dir = (CONFIG / 'dkim').exists()
    key_file = CONFIG / 'dkim' / DOMAIN / (SELECTOR + '.private')
    sink = Sink()
    sink.start()
    try:
        applied = subprocess.run([
            sys.executable, '-B', str(ROOT / 'deploy' / 'configure-mail-deliverability.py'), 'apply',
            '--domain', DOMAIN, '--selector', SELECTOR,
            '--relay-host', '127.0.0.1', '--relay-port', str(sink.port),
            '--relay-security', 'none',
        ], check=True, capture_output=True, text=True, timeout=60)
        assert f'DKIM {DOMAIN}: {SELECTOR}._domainkey.{DOMAIN} TXT "v=DKIM1; k=rsa; p=' in applied.stdout
        assert 'relayhost = [127.0.0.1]:' + str(sink.port) in MAIN.read_text()
        assert master_has_submission_relay(MASTER.read_text())

        passwords = dict(line.split() for line in Path('/root/hera-mail-login').read_text().splitlines())
        ctx = ssl.create_default_context(cafile=str(CONFIG / 'tls' / 'ca.crt'))
        subject = 'outbound-' + secrets.token_hex(4) + '@example.org'
        from email.message import EmailMessage
        message = EmailMessage()
        message['From'] = SENDER
        message['To'] = 'recipient@example.org'
        message['Subject'] = subject
        message.set_content('uji relay keluar dan DKIM')
        with smtplib.SMTP(HOST, 1587, timeout=15) as client:
            client.starttls(context=ctx)
            client.login(SENDER, passwords[SENDER])
            client.send_message(message)
        deadline = time.time() + 15
        while time.time() < deadline and sink.message is None and sink.error is None:
            time.sleep(0.1)
        assert sink.error is None, sink.error
        assert sink.message is not None, 'relay sink did not receive the message'
        raw = sink.message
        assert b'DKIM-Signature:' in raw and b'd=' + DOMAIN.encode() in raw
        key = key_file.read_bytes()
        pub = subprocess.run(['openssl', 'rsa', '-in', str(key_file), '-pubout', '-outform', 'DER'],
                             check=True, capture_output=True, timeout=30).stdout
        record = b'v=DKIM1; k=rsa; p=' + base64.b64encode(pub)

        def dnsfunc(name, timeout=5):
            assert name.rstrip(b'.') == f'{SELECTOR}._domainkey.{DOMAIN}'.encode(), name
            return record

        assert dkim.verify(raw, dnsfunc=dnsfunc), 'DKIM signature did not verify'
        print('PASS outbound relay and OpenDKIM signing (DKIM verify true)', flush=True)
    finally:
        subprocess.run([sys.executable, '-B', str(ROOT / 'deploy' / 'configure-mail-deliverability.py'), 'disable'],
                       capture_output=True, text=True, timeout=60)
        for path, data in old_files.items():
            if data is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(data)
        if old_main is not None:
            MAIN.write_bytes(old_main)
        if old_master is not None:
            MASTER.write_bytes(old_master)
        if not had_tables:
            shutil.rmtree(CONFIG / 'opendkim', ignore_errors=True)
        if not had_dkim_dir:
            shutil.rmtree(CONFIG / 'dkim', ignore_errors=True)
        else:
            shutil.rmtree(CONFIG / 'dkim' / DOMAIN, ignore_errors=True)
        subprocess.run(['postfix', '-c', str(POSTFIX), 'reload'], check=False,
                       capture_output=True)
        sink.join(timeout=1)
    assert MAIN.read_bytes() == old_main
    assert 'default_transport = error:external delivery disabled' in MAIN.read_text()
    assert not Path('/etc/hera-mail/outbound.json').exists()
    result = subprocess.run(['systemctl', 'is-active', '--quiet', 'hera-mail-opendkim.service'])
    assert result.returncode != 0, 'OpenDKIM service should be inactive after disable'
    print('PASS disable returns Postfix to internal-only and cleans outbound state', flush=True)


def master_has_submission_relay(text):
    return '-o smtpd_relay_restrictions=permit_sasl_authenticated,reject' in text


if __name__ == '__main__':
    main()
