#!/usr/bin/env python3
"""Configure optional outbound relay and OpenDKIM signing for Hera internal mail.

Operator-managed and root-only. The default internal-only Postfix configuration is
kept when this command is never run; `apply` replaces the full outbound state and
`disable` returns mail delivery to internal-only (DKIM keys are preserved). DNS
records printed by this tool are suggestions: SPF and PTR depend on the chosen
relay/public IP and must be verified with deploy/check-mail-deliverability.py.
"""
import argparse
import base64
import grp
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'lab'))
import mailmilter

CONFIG = Path('/etc/hera-mail')
POSTFIX = CONFIG / 'postfix'
MAIN = POSTFIX / 'main.cf'
MASTER = POSTFIX / 'master.cf'
SASL = POSTFIX / 'outbound-sasl'
OUTBOUND = CONFIG / 'outbound.json'
OPENDKIM_DIR = CONFIG / 'opendkim'
OPENDKIM_CONF = CONFIG / 'opendkim.conf'
DKIM_DIR = CONFIG / 'dkim'
DOMAINS_FILE = CONFIG / 'domains'
RELAY_BEGIN = '# hera-relay-begin'
RELAY_END = '# hera-relay-end'
SERVICE = 'hera-mail-opendkim.service'
DOMAIN = re.compile(r'^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$')
SELECTOR = re.compile(r'^[a-z0-9](?:[a-z0-9._-]{0,61}[a-z0-9])?$')
USERNAME = re.compile(r'^[^\s:]{1,128}$')
RELAY_HOST = re.compile(r'^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$')
LOOPBACK_HOSTS = {'127.0.0.1', 'localhost', '::1'}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def run(args, **kwargs):
    return subprocess.run(args, check=True, text=True, capture_output=True, timeout=60, **kwargs)


def atomic_write(path, text, mode, gid=0):
    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        os.fchown(fd, 0, gid)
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


def validate_domain(value):
    domain = value.strip().lower().rstrip('.')
    require(bool(DOMAIN.fullmatch(domain)), f'Domain tidak valid: {value!r}')
    try:
        known = {line.strip().lower() for line in DOMAINS_FILE.read_text(encoding='utf-8').splitlines() if line.strip()}
    except OSError:
        raise ValueError('Daftar domain /etc/hera-mail/domains tidak ditemukan.') from None
    require(domain in known, f'Domain tidak terdaftar di /etc/hera-mail/domains: {domain}')
    return domain


def validate_selector(value):
    selector = value.strip().lower()
    require(bool(SELECTOR.fullmatch(selector)), f'Selector DKIM tidak valid: {value!r}')
    return selector


def validate_relay(args):
    if not args.relay_host:
        return None
    host = args.relay_host.strip().lower()
    for ch in ('[', ']', ' ', '/', '\\', '#'):
        require(ch not in host, 'Host relay tidak valid.')
    require(bool(RELAY_HOST.fullmatch(host)), 'Host relay tidak valid.')
    port = args.relay_port
    require(type(port) is int and 1 <= port <= 65535, 'Port relay tidak valid.')
    security = args.relay_security
    require(security in ('starttls', 'tls', 'none'), 'Keamanan relay harus starttls, tls, atau none.')
    user, password = None, None
    if args.relay_user or args.relay_password_file:
        require(args.relay_user and args.relay_password_file, 'Username dan berkas sandi relay harus diisi bersamaan.')
        require(security != 'none', 'Kredensial relay tidak diizinkan tanpa TLS.')
        user = args.relay_user.strip()
        require(bool(USERNAME.fullmatch(user)), 'Username relay tidak valid.')
        try:
            raw = Path(args.relay_password_file).read_text(encoding='utf-8')
        except OSError:
            raise ValueError('Berkas sandi relay tidak dapat dibaca.') from None
        password = raw.rstrip('\r\n')
        require(1 <= len(password) <= 512 and not any(ord(c) < 32 or ord(c) == 127 for c in password),
                'Sandi relay tidak valid.')
        require('\n' not in password and '\r' not in password, 'Sandi relay tidak valid.')
    if security == 'none':
        require(host in LOOPBACK_HOSTS, 'Relay tanpa TLS hanya diizinkan ke loopback untuk pengujian.')
    return {'host': host, 'port': port, 'security': security, 'auth': bool(user),
            'user': user, 'password': password}


def validate_mail_ip(value):
    if not value:
        return None
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        raise ValueError('Alamat IP publik tidak valid.') from None


def strip_relay_block(text):
    lines, skipping = [], False
    for line in text.splitlines():
        if line.strip() == RELAY_BEGIN:
            skipping = True
            continue
        if line.strip() == RELAY_END:
            skipping = False
            continue
        if not skipping:
            lines.append(line)
    return lines


def set_transport(lines, key, desired, replacement):
    pattern = re.compile(r'^\s*' + re.escape(key) + r'\s*=')
    replaced = False
    output = []
    for line in lines:
        if pattern.match(line):
            if not replaced:
                output.append(f'{key} = {replacement}')
                replaced = True
            continue
        output.append(line)
    if not replaced:
        output.append(f'{key} = {replacement}')
    return output


def render_postfix(text, spamass, dkim, relay, direct=False, helo_host=None):
    """Return main.cf with relay/direct transport/milter state applied; pure helper for tests."""
    lines = strip_relay_block(text)
    if helo_host:
        lines = set_transport(lines, 'myhostname', helo_host, helo_host)
    if relay or direct:
        lines = set_transport(lines, 'default_transport', 'smtp', 'smtp')
        lines = set_transport(lines, 'relay_transport', 'smtp', 'smtp')
    else:
        lines = set_transport(lines, 'default_transport', 'error', 'error:external delivery disabled')
        lines = set_transport(lines, 'relay_transport', 'error', 'error:external relay disabled')
    while lines and lines[-1] == '':
        lines.pop()
    if direct:
        lines += [RELAY_BEGIN,
                  'smtp_tls_security_level = may',
                  'smtp_use_tls = yes',
                  'smtp_tls_wrappermode = no',
                  'smtp_sasl_auth_enable = no',
                  'smtp_sasl_password_maps =',
                  RELAY_END]
    elif relay:
        lines += [RELAY_BEGIN,
                  f"relayhost = [{relay['host']}]:{relay['port']}",
                  f"smtp_sasl_auth_enable = {'yes' if relay['auth'] else 'no'}"]
        if relay['auth']:
            lines += ['smtp_sasl_password_maps = hash:/etc/hera-mail/postfix/outbound-sasl',
                      'smtp_sasl_security_options = noanonymous']
        else:
            lines += ['smtp_sasl_password_maps =']
        if relay['security'] == 'starttls':
            lines += ['smtp_tls_security_level = encrypt', 'smtp_use_tls = yes',
                      'smtp_tls_wrappermode = no']
        elif relay['security'] == 'tls':
            lines += ['smtp_tls_security_level = encrypt', 'smtp_use_tls = yes',
                      'smtp_tls_wrappermode = yes']
        else:
            lines += ['smtp_tls_security_level = none', 'smtp_use_tls = no',
                      'smtp_tls_wrappermode = no']
        lines += [RELAY_END]
    return mailmilter.apply('\n'.join(lines) + '\n', spamass, dkim)


def render_master(text, relay_enabled):
    """Allow authenticated submission clients to relay externally only while outbound is enabled."""
    lines = [line for line in text.splitlines()
             if line.strip() != '-o smtpd_relay_restrictions=permit_sasl_authenticated,reject']
    if not any(re.match(r'^smtp\s+unix\s+', line) for line in lines):
        lines.append('smtp       unix  -       -       n       -       -       smtp')
    if relay_enabled:
        output = []
        inserted = False
        for line in lines:
            output.append(line)
            if not inserted and line.startswith('127.0.0.1:1587 '):
                output.append('  -o smtpd_relay_restrictions=permit_sasl_authenticated,reject')
                inserted = True
        if not inserted:
            raise ValueError('Listener submission 127.0.0.1:1587 tidak ditemukan di master.cf.')
        lines = output
    return '\n'.join(lines) + '\n'


def opendkim_gid():
    try:
        return grp.getgrnam('opendkim').gr_gid
    except KeyError:
        raise ValueError('Paket/akun opendkim belum terpasang.') from None


def postfix_gid():
    try:
        return grp.getgrnam('postfix').gr_gid
    except KeyError:
        return 0


def ensure_key(domain, selector):
    gid = opendkim_gid()
    folder = DKIM_DIR / domain
    folder.mkdir(mode=0o750, parents=True, exist_ok=True)
    os.chown(folder, 0, gid)
    folder.chmod(0o750)
    key = folder / (selector + '.private')
    if not key.exists():
        result = run(['openssl', 'genrsa', '2048'])
        atomic_write(key, result.stdout, 0o640, gid)
    else:
        info = key.lstat()
        require(not key.is_symlink() and os.path.isfile(key), 'Berkas kunci DKIM tidak aman.')
        require(info.st_uid == 0 and not info.st_mode & 0o007, 'Kepemilikan/izin kunci DKIM tidak aman.')
    raw = subprocess.run(['openssl', 'rsa', '-in', str(key), '-pubout', '-outform', 'DER'],
                         check=True, capture_output=True, timeout=60)
    return key, base64.b64encode(raw.stdout).decode('ascii')


def write_opendkim(domains, selector):
    gid = opendkim_gid()
    OPENDKIM_DIR.mkdir(mode=0o750, parents=True, exist_ok=True)
    os.chown(OPENDKIM_DIR, 0, gid)
    OPENDKIM_DIR.chmod(0o750)
    keys = {}
    key_lines, signing_lines = [], []
    for domain in domains:
        key, public = ensure_key(domain, selector)
        keys[domain] = public
        key_name = f'{selector}._domainkey.{domain}'
        key_lines.append(f'{key_name} {domain}:{selector}:{key}')
        signing_lines.append(f'*@{domain} {key_name}')
    atomic_write(OPENDKIM_DIR / 'KeyTable', '\n'.join(key_lines) + '\n', 0o640, gid)
    atomic_write(OPENDKIM_DIR / 'SigningTable', '\n'.join(signing_lines) + '\n', 0o640, gid)
    atomic_write(OPENDKIM_CONF, (
        '# Managed by HeraPanel configure-mail-deliverability.py\n'
        'Syslog yes\n'
        'SyslogSuccess yes\n'
        'Canonicalization relaxed/simple\n'
        'Mode sv\n'
        'SubDomains no\n'
        f'Selector {selector}\n'
        f'KeyTable {OPENDKIM_DIR / "KeyTable"}\n'
        f'SigningTable refile:{OPENDKIM_DIR / "SigningTable"}\n'
        'Socket inet:8892@127.0.0.1\n'
        'PidFile /run/hera-opendkim/opendkim.pid\n'
    ), 0o644)
    return keys


def capture_file(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def restore_file(path, data, mode=0o644, gid=0):
    if data is None:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    else:
        atomic_write(path, data.decode('utf-8', 'surrogateescape'), mode, gid)


def write_sasl(relay):
    db = SASL.with_suffix('.db')
    if not relay or not relay['auth']:
        for path in (SASL, db):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
        return
    key = f"[{relay['host']}]:{relay['port']}"
    atomic_write(SASL, f"{key} {relay['user']}:{relay['password']}\n", 0o600)
    run(['postmap', '-c', str(POSTFIX), 'hash:' + str(SASL)])
    os.chown(db, 0, postfix_gid())
    db.chmod(0o640)


def print_dns(domains, selector, keys, mail_ip, dmarc_policy, relay):
    if not domains:
        return
    for domain in domains:
        key_name = f'{selector}._domainkey.{domain}'
        print(f'DKIM {domain}: {key_name} TXT "v=DKIM1; k=rsa; p={keys[domain]}"')
        print(f'DMARC {domain}: _dmarc.{domain} TXT "v=DMARC1; p={dmarc_policy}; rua=mailto:postmaster@{domain}"')
        if mail_ip:
            print(f'SPF {domain}: {domain} TXT "v=spf1 ip4:{mail_ip} -all"')
        elif relay:
            print(f'SPF {domain}: tambahkan include/ip4 yang diberikan penyedia relay (bukan IP lokal) dan akhiri -all.')
        else:
            print(f'SPF {domain}: tentukan IP publik host pengirim lalu gunakan v=spf1 ip4:<ip> -all.')
    print('PTR: arahkan PTR IP publik host pengirim ke nama HELO yang dipakai Postfix (harus forward-confirmed); '
          'jalankan deploy/check-mail-deliverability.py setelah DNS/PTR aktif.')


def apply_command(args):
    if os.geteuid() != 0:
        raise ValueError('Jalankan sebagai root.')
    require(MAIN.is_file(), 'Konfigurasi Postfix /etc/hera-mail/postfix/main.cf tidak ditemukan.')
    require(MASTER.is_file(), 'Konfigurasi Postfix /etc/hera-mail/postfix/master.cf tidak ditemukan.')
    domains = sorted({validate_domain(value) for value in args.domain})
    selector = validate_selector(args.selector)
    relay = validate_relay(args)
    direct = bool(getattr(args, 'direct', False))
    require(not (relay is not None and direct), 'Pilih --direct atau --relay-host, bukan keduanya.')
    helo_host = getattr(args, 'helo_host', None)
    if helo_host is not None:
        helo_host = helo_host.strip().lower().rstrip('.')
        require(bool(DOMAIN.fullmatch(helo_host)), 'Host HELO tidak valid.')
    mail_ip = validate_mail_ip(args.mail_ip)
    require(args.dmarc_policy in ('none', 'quarantine', 'reject'), 'Kebijakan DMARC harus none, quarantine, atau reject.')
    require(bool(domains) or relay is not None or direct, 'Berikan --domain dan/atau --direct/--relay-host.')
    dkim = bool(domains)
    if dkim:
        require(Path('/usr/sbin/opendkim').is_file(), 'Paket opendkim belum terpasang.')
        unit = Path('/etc/systemd/system') / SERVICE
        if not unit.is_file():
            source = HERE / 'mail' / SERVICE
            require(source.is_file(), f'Unit {SERVICE} belum terpasang; jalankan installer email.')
            atomic_write(unit, source.read_text(encoding='utf-8'), 0o644)
            run(['systemctl', 'daemon-reload'])
    old_main = capture_file(MAIN)
    old_master = capture_file(MASTER)
    old_outbound = capture_file(OUTBOUND)
    old_sasl = capture_file(SASL)
    old_sasl_db = capture_file(SASL.with_suffix('.db'))
    old_conf = capture_file(OPENDKIM_CONF)
    old_keytable = capture_file(OPENDKIM_DIR / 'KeyTable')
    old_signing = capture_file(OPENDKIM_DIR / 'SigningTable')
    keys = {}
    try:
        if dkim:
            keys = write_opendkim(domains, selector)
        write_sasl(relay)
        outbound = {'version': 1, 'direct': direct, 'helo_host': helo_host,
                    'dkim': {'enabled': dkim, 'domains': domains, 'selector': selector},
                    'relay': (None if relay is None else {key: relay[key] for key in ('host', 'port', 'security', 'auth')})}
        atomic_write(OUTBOUND, json.dumps(outbound, indent=2, sort_keys=True) + '\n', 0o600)
        spamass = mailmilter.antispam_active(CONFIG)
        updated = render_postfix(old_main.decode('utf-8'), spamass, dkim, relay, direct=direct, helo_host=helo_host)
        atomic_write(MAIN, updated, 0o644)
        atomic_write(MASTER, render_master(old_master.decode('utf-8'), relay is not None or direct), 0o644)
        run(['postfix', '-c', str(POSTFIX), 'check'])
        if dkim:
            run(['systemctl', 'daemon-reload'])
            run(['systemctl', 'enable', SERVICE])
            run(['systemctl', 'restart', SERVICE])
        else:
            subprocess.run(['systemctl', 'disable', '--now', SERVICE], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        run(['postfix', '-c', str(POSTFIX), 'reload'])
        print('Deliverability outbound diterapkan:')
        if relay:
            print(f"- relay: {relay['host']}:{relay['port']} ({relay['security']}, auth={'ya' if relay['auth'] else 'tidak'})")
        elif direct:
            print('- pengiriman: langsung port 25 (MX tujuan, tanpa relay)')
        else:
            print('- relay: nonaktif')
        print(f"- DKIM: {', '.join(domains)} (selector {selector})" if dkim else '- DKIM: nonaktif')
        print_dns(domains, selector, keys, mail_ip, args.dmarc_policy, relay)
    except Exception:
        restore_file(MAIN, old_main, 0o644)
        restore_file(MASTER, old_master, 0o644)
        restore_file(OUTBOUND, old_outbound, 0o600)
        restore_file(SASL, old_sasl, 0o600)
        restore_file(SASL.with_suffix('.db'), old_sasl_db, 0o640, postfix_gid())
        restore_file(OPENDKIM_CONF, old_conf, 0o644)
        restore_file(OPENDKIM_DIR / 'KeyTable', old_keytable, 0o640, opendkim_gid())
        restore_file(OPENDKIM_DIR / 'SigningTable', old_signing, 0o640, opendkim_gid())
        subprocess.run(['postfix', '-c', str(POSTFIX), 'reload'], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        raise


def disable_command():
    if os.geteuid() != 0:
        raise ValueError('Jalankan sebagai root.')
    require(MAIN.is_file(), 'Konfigurasi Postfix /etc/hera-mail/postfix/main.cf tidak ditemukan.')
    require(MASTER.is_file(), 'Konfigurasi Postfix /etc/hera-mail/postfix/master.cf tidak ditemukan.')
    old_main = MAIN.read_text(encoding='utf-8')
    spamass = mailmilter.antispam_active(CONFIG)
    atomic_write(MAIN, render_postfix(old_main, spamass, False, None), 0o644)
    atomic_write(MASTER, render_master(MASTER.read_text(encoding='utf-8'), False), 0o644)
    for path in (OUTBOUND, SASL, SASL.with_suffix('.db')):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    run(['postfix', '-c', str(POSTFIX), 'check'])
    run(['postfix', '-c', str(POSTFIX), 'reload'])
    subprocess.run(['systemctl', 'disable', '--now', SERVICE], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print('Deliverability outbound dinonaktifkan; pengiriman kembali internal-only. Kunci DKIM dipertahankan.')


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    apply_parser = sub.add_parser('apply', help='Terapkan relay keluar dan/atau DKIM (mengganti seluruh state outbound)')
    apply_parser.add_argument('--domain', action='append', default=[], help='domain pengirim (boleh berulang)')
    apply_parser.add_argument('--selector', default='hera', help='selector DKIM (bawaan hera)')
    apply_parser.add_argument('--direct', action='store_true', help='Kirim langsung lewat port 25 tanpa relay (butuh PTR/SPF yang benar)')
    apply_parser.add_argument('--helo-host', help='hostname HELO/EHLO dan PTR yang dipakai Postfix untuk pengiriman langsung')
    apply_parser.add_argument('--relay-host', help='hostname/IP relay SMTP keluar')
    apply_parser.add_argument('--relay-port', type=int, default=587, help='port relay (bawaan 587)')
    apply_parser.add_argument('--relay-user', help='username relay SMTP')
    apply_parser.add_argument('--relay-password-file', help='berkas berisi sandi relay')
    apply_parser.add_argument('--relay-security', choices=('starttls', 'tls', 'none'), default='starttls')
    apply_parser.add_argument('--mail-ip', help='IP publik host pengirim untuk saran record SPF')
    apply_parser.add_argument('--dmarc-policy', choices=('none', 'quarantine', 'reject'), default='none')
    sub.add_parser('disable', help='Kembalikan pengiriman internal-only; kunci DKIM dipertahankan')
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
