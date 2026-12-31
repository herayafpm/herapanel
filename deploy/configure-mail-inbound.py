#!/usr/bin/env python3
"""Configure optional public inbound SMTP (MX port 25) for Hera internal mail.

Operator-managed and root-only. Internal-only loopback listeners remain the default;
`apply` adds a managed public listener and `disable` removes it again.
"""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

CONFIG = Path('/etc/hera-mail')
POSTFIX = CONFIG / 'postfix'
MAIN = POSTFIX / 'main.cf'
MASTER = POSTFIX / 'master.cf'
STATE = CONFIG / 'inbound.json'
BEGIN = '# hera-inbound-begin'
END = '# hera-inbound-end'
DOMAIN = re.compile(r'^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def run(args, **kwargs):
    return subprocess.run(args, check=True, text=True, capture_output=True, timeout=60, **kwargs)


def atomic_write(path, text, mode=0o644):
    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        os.fchown(fd, 0, 0)
        os.fchmod(fd, mode)
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def validate_host(value):
    host = value.strip().lower().rstrip('.')
    require(bool(DOMAIN.fullmatch(host)), 'Host inbound tidak valid.')
    return host


def validate_bind(value):
    try:
        address = ipaddress.IPv4Address(value.strip())
    except ValueError:
        raise ValueError('Alamat bind IPv4 tidak valid.') from None
    require(address.is_global, 'Alamat bind harus IPv4 publik.')
    return str(address)


def validate_tls(cert, key):
    require(bool(cert) == bool(key), '--tls-cert dan --tls-key harus diberikan bersamaan.')
    if not cert:
        return None, None
    cert_path, key_path = Path(cert), Path(key)
    require(cert_path.is_absolute() and key_path.is_absolute(), 'Path TLS harus absolut.')
    require(cert_path.is_file() and key_path.is_file() and not cert_path.is_symlink() and not key_path.is_symlink(),
            'Berkas sertifikat/kunci TLS tidak ditemukan atau tidak aman.')
    return str(cert_path), str(key_path)


def set_value(text, key, value):
    lines = text.splitlines()
    output, replaced = [], False
    for line in lines:
        if re.match(r'^\s*' + re.escape(key) + r'\s*=', line):
            if not replaced:
                output.append(f'{key} = {value}')
                replaced = True
            continue
        output.append(line)
    if not replaced:
        output.append(f'{key} = {value}')
    return '\n'.join(output) + '\n'


def get_value(text, key):
    for line in text.splitlines():
        if re.match(r'^\s*' + re.escape(key) + r'\s*=', line):
            return line.split('=', 1)[1].strip()
    return ''


def render_master(text, bind, tls_cert=None, tls_key=None):
    lines, skipping = [], False
    for line in text.splitlines():
        if line.strip() == BEGIN:
            skipping = True
            continue
        if line.strip() == END:
            skipping = False
            continue
        if not skipping:
            lines.append(line)
    while lines and lines[-1] == '':
        lines.pop()
    if bind:
        listener = [
            BEGIN,
            f'{bind}:25 inet n - n - - smtpd',
            '  -o smtpd_tls_security_level=may',
            '  -o smtpd_sasl_auth_enable=no',
            '  -o smtpd_tls_auth_only=no',
            '  -o smtpd_relay_restrictions=reject_unauth_destination',
            '  -o smtpd_recipient_restrictions=reject_unauth_destination',
        ]
        if tls_cert and tls_key:
            listener += [f'  -o smtpd_tls_cert_file={tls_cert}', f'  -o smtpd_tls_key_file={tls_key}']
        lines = listener + [END] + lines
    return '\n'.join(lines) + '\n'


def apply_command(args):
    require(os.geteuid() == 0, 'Jalankan sebagai root.')
    require(MAIN.is_file() and MASTER.is_file(), 'Konfigurasi Postfix /etc/hera-mail/postfix tidak ditemukan.')
    host, bind = validate_host(args.host), validate_bind(args.bind)
    tls_cert, tls_key = validate_tls(getattr(args, 'tls_cert', None), getattr(args, 'tls_key', None))
    old_main, old_master = MAIN.read_text(encoding='utf-8'), MASTER.read_text(encoding='utf-8')
    old_state = STATE.read_text(encoding='utf-8') if STATE.is_file() else None
    try:
        previous = json.loads(old_state).get('previous_inet_interfaces') if old_state else None
    except ValueError:
        previous = None
    previous = previous or get_value(old_main, 'inet_interfaces') or 'loopback-only'
    updated_main = set_value(old_main, 'inet_interfaces', f'127.0.0.1, {bind}')
    updated_master = render_master(old_master, bind, tls_cert, tls_key)
    try:
        atomic_write(MAIN, updated_main)
        atomic_write(MASTER, updated_master)
        run(['postfix', '-c', str(POSTFIX), 'check'])
        atomic_write(STATE, json.dumps({'version': 1, 'host': host, 'bind': bind,
                                       'tls_cert': tls_cert, 'tls_key': tls_key,
                                       'previous_inet_interfaces': previous}, sort_keys=True) + '\n', 0o600)
        run(['postfix', '-c', str(POSTFIX), 'reload'])
    except Exception:
        atomic_write(MAIN, old_main)
        atomic_write(MASTER, old_master)
        if old_state is None:
            STATE.unlink(missing_ok=True)
        else:
            atomic_write(STATE, old_state, 0o600)
        subprocess.run(['postfix', '-c', str(POSTFIX), 'reload'], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        raise
    print(f'Inbound SMTP aktif: [{bind}]:25 untuk host {host}; listener loopback tetap tersedia.')


def disable_command():
    require(os.geteuid() == 0, 'Jalankan sebagai root.')
    require(MAIN.is_file() and MASTER.is_file(), 'Konfigurasi Postfix /etc/hera-mail/postfix tidak ditemukan.')
    previous = 'loopback-only'
    if STATE.is_file():
        try:
            previous = json.loads(STATE.read_text(encoding='utf-8')).get('previous_inet_interfaces') or previous
        except ValueError:
            pass
    old_main, old_master = MAIN.read_text(encoding='utf-8'), MASTER.read_text(encoding='utf-8')
    updated_main = set_value(old_main, 'inet_interfaces', previous)
    updated_master = render_master(old_master, None)
    try:
        atomic_write(MAIN, updated_main)
        atomic_write(MASTER, updated_master)
        run(['postfix', '-c', str(POSTFIX), 'check'])
        STATE.unlink(missing_ok=True)
        run(['postfix', '-c', str(POSTFIX), 'reload'])
    except Exception:
        atomic_write(MAIN, old_main)
        atomic_write(MASTER, old_master)
        subprocess.run(['postfix', '-c', str(POSTFIX), 'reload'], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        raise
    print('Inbound publik dinonaktifkan; Postfix kembali loopback-only.')


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    apply_parser = sub.add_parser('apply', help='Aktifkan listener SMTP publik port 25 untuk MX')
    apply_parser.add_argument('--host', required=True, help='hostname MX/HELO, misalnya mail.contoh.id')
    apply_parser.add_argument('--bind', required=True, help='alamat IPv4 publik panel')
    apply_parser.add_argument('--tls-cert', help='sertifikat TLS publik untuk listener port 25 (opsional)')
    apply_parser.add_argument('--tls-key', help='kunci privat TLS publik untuk listener port 25 (opsional)')
    sub.add_parser('disable', help='Hapus listener SMTP publik dan kembalikan loopback-only')
    args = parser.parse_args()
    try:
        if args.command == 'apply':
            apply_command(args)
        else:
            disable_command()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(f'Gagal: {error}')


if __name__ == '__main__':
    main()
