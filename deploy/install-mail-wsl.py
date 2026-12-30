"""Configure the loopback-only Hera mail pilot after installing its Ubuntu packages."""
import argparse
import grp
import os
from pathlib import Path
import pwd
import secrets
import sqlite3
import subprocess
import tempfile

CONFIG = Path('/etc/hera-mail')
STATE = Path('/var/lib/hera-mail')
SOURCE = Path(__file__).resolve().parent / 'mail'
ACCOUNTS = ('alice@aksara.mail.test', 'budi@selaras.mail.test')


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def directory(path, mode, uid=0, gid=0):
    path.mkdir(exist_ok=True)
    os.chown(path, uid, gid)
    path.chmod(mode)


def write(path, content, mode=0o644, gid=0):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        os.fchown(out.fileno(), 0, gid)
        os.fchmod(out.fileno(), mode)
        out.write(content.encode())
    Path(out.name).replace(path)


def system_user(name, home):
    try:
        account = pwd.getpwnam(name)
    except KeyError:
        run('useradd', '--system', '--user-group', '--no-create-home', '--home-dir', home,
            '--shell', '/usr/sbin/nologin', name)
        account = pwd.getpwnam(name)
    if account.pw_uid == 0 or account.pw_dir != str(home) or account.pw_shell != '/usr/sbin/nologin':
        raise SystemExit(f'Unexpected system account {name}')
    return account


def tls():
    dest = CONFIG / 'tls'
    if dest.exists():
        for name in ('ca.crt', 'server.crt', 'server.key'):
            if not (dest / name).is_file():
                raise SystemExit(f'Incomplete TLS configuration: {dest / name}')
        dest.chmod(0o755)
        return
    with tempfile.TemporaryDirectory(dir=CONFIG) as tmp:
        folder = Path(tmp) / 'tls'
        folder.mkdir(mode=0o755)
        folder.chmod(0o755)
        openssl = lambda *args: run('openssl', *args, cwd=folder,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        openssl('req', '-x509', '-newkey', 'rsa:3072', '-nodes', '-days', '3650', '-sha256',
                '-subj', '/CN=Hera Mail Lab CA', '-addext', 'basicConstraints=critical,CA:TRUE',
                '-addext', 'keyUsage=critical,keyCertSign,cRLSign', '-keyout', 'ca.key', '-out', 'ca.crt')
        openssl('req', '-newkey', 'rsa:2048', '-nodes', '-subj', '/CN=localhost',
                '-keyout', 'server.key', '-out', 'server.csr')
        (folder / 'server.ext').write_text(
            'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n'
            'extendedKeyUsage=serverAuth\nsubjectAltName=DNS:localhost,IP:127.0.0.1\n')
        openssl('x509', '-req', '-in', 'server.csr', '-CA', 'ca.crt', '-CAkey', 'ca.key',
                '-CAcreateserial', '-days', '397', '-sha256', '-extfile', 'server.ext', '-out', 'server.crt')
        for name in ('ca.crt', 'server.crt'):
            (folder / name).chmod(0o644)
        folder.rename(dest)


def mailbox_accounts(mail):
    passwords = Path('/root/hera-mail-login')
    users = CONFIG / 'users'
    if not users.exists():
        if not passwords.exists():
            write(passwords, ''.join(f'{address} {secrets.token_urlsafe(24)}\n' for address in ACCOUNTS), 0o600)
        credentials = dict(line.split() for line in passwords.read_text().splitlines())
        lines = []
        for address in ACCOUNTS:
            local, domain = address.split('@')
            home = STATE / 'mail' / domain / local
            digest = run('openssl', 'passwd', '-6', '-stdin', input=credentials[address] + '\n',
                         text=True, stdout=subprocess.PIPE).stdout.strip()
            lines.append(f'{address}:{{SHA512-CRYPT}}{digest}:{mail.pw_uid}:{mail.pw_gid}::{home}::\n')
        write(users, ''.join(lines), 0o640, grp.getgrnam('dovecot').gr_gid)
    elif not set(ACCOUNTS).issubset(line.split(':', 1)[0] for line in users.read_text().splitlines()):
        raise SystemExit('Existing mailbox configuration is missing pilot accounts')
    for address in ACCOUNTS:
        local, domain = address.split('@')
        folder = STATE / 'mail' / domain
        directory(folder, 0o700, mail.pw_uid, mail.pw_gid)
        directory(folder / local, 0o700, mail.pw_uid, mail.pw_gid)


def roundcube(web):
    conf = CONFIG / 'roundcube'
    directory(conf, 0o750, gid=web.pw_gid)
    for name in ('defaults.inc.php', 'mimetypes.php'):
        link = conf / name
        if not link.is_symlink():
            link.symlink_to(Path('/etc/roundcube') / name)
    write(conf / 'config.inc.php', (SOURCE / 'roundcube.php').read_text(), 0o640, web.pw_gid)
    if not (conf / 'session.key').exists():
        write(conf / 'session.key', secrets.token_urlsafe(18) + '\n', 0o640, web.pw_gid)
    folder = STATE / 'webmail'
    for path in (folder, folder/'tmp', folder/'sessions'):
        directory(path, 0o700, web.pw_uid, web.pw_gid)
    db = folder / 'roundcube.sqlite'
    if not db.exists():
        temporary = folder / 'roundcube.new'
        temporary.unlink(missing_ok=True)
        with sqlite3.connect(temporary) as conn:
            conn.executescript(Path('/usr/share/roundcube/SQL/sqlite.initial.sql').read_text())
        os.chown(temporary, web.pw_uid, web.pw_gid)
        temporary.chmod(0o600)
        temporary.replace(db)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install-packages', action='store_true')
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise SystemExit('Run as root inside Ubuntu WSL')
    for service in ('postfix.service', 'dovecot.service', 'dovecot.socket'):
        if subprocess.run(['systemctl', 'is-active', '--quiet', service]).returncode == 0:
            raise SystemExit(f'Stop here: existing mail service {service}')
    if args.install_packages:
        run('systemctl', 'mask', 'postfix.service', 'postfix@.service', 'dovecot.service', 'dovecot.socket', 'opendkim.service')
        run('debconf-set-selections', text=True, input=
            'postfix postfix/main_mailer_type select No configuration\n'
            'roundcube-core roundcube/dbconfig-install boolean false\n')
        env = dict(os.environ, DEBIAN_FRONTEND='noninteractive')
        # Install Postfix first so its system user exists before spamass-milter's postinst runs.
        run('apt-get', 'install', '-y', '--no-install-recommends', 'postfix', 'dovecot-core',
            'dovecot-imapd', 'dovecot-lmtpd', 'dovecot-sieve', 'dovecot-managesieved',
            'roundcube-core', 'roundcube-sqlite3', 'roundcube-plugins',
            'php8.3-fpm', 'php8.3-sqlite3', 'php8.3-intl', 'php8.3-xml', 'php8.3-mbstring', 'restic', 'python3-boto3',
            'spamassassin', 'spamd', 'opendkim', 'opendkim-tools', 'python3-dkim', env=env)
        run('apt-get', 'install', '-y', '--no-install-recommends', 'spamass-milter', env=env)
    os.umask(0o077)
    mail = system_user('hera-mail', STATE / 'mail')
    web = system_user('hera-webmail', STATE / 'webmail')
    rate = system_user('hera-mail-rate', STATE / 'rate')
    directory(CONFIG, 0o755)
    directory(STATE, 0o755)
    directory(STATE / 'mail', 0o700, mail.pw_uid, mail.pw_gid)
    directory(STATE / 'dovecot', 0o700)
    directory(STATE / 'rate', 0o700, rate.pw_uid, rate.pw_gid)
    tls()
    mailbox_accounts(mail)
    roundcube(web)
    for name in ('dovecot.conf', 'php-fpm.conf', 'nginx.conf'):
        write(CONFIG / name, (SOURCE / name).read_text())
    spamd_user = pwd.getpwnam('debian-spamd')
    directory(STATE / 'spamd', 0o700, spamd_user.pw_uid, spamd_user.pw_gid)
    write(Path('/etc/default/spamd'), (SOURCE / 'spamd.default').read_text(), 0o644)
    write(Path('/etc/default/spamass-milter'), (SOURCE / 'spamass-milter.default').read_text(), 0o644)
    postfix = CONFIG / 'postfix'
    directory(postfix, 0o755)
    for name in ('main', 'master'):
        write(postfix / f'{name}.cf', (SOURCE / f'postfix-{name}.cf').read_text())
    for name in ('dynamicmaps.cf', 'postfix-files', 'postfix-files.d'):
        path = postfix / name
        if not path.is_symlink():
            path.symlink_to(Path('/etc/postfix') / name)
    write(postfix / 'local-senders', ''.join(
        f'{domain} REJECT Gunakan submission terautentikasi untuk alamat internal\n'
        for domain in sorted({address.split('@')[1] for address in ACCOUNTS})))
    run('postmap', '-c', postfix, 'hash:' + str(postfix / 'local-senders'))
    for name in ('mailbox-backup.py', 'mail-admin.py', 'mail-rate.py', 'mailmilter.py'):
        source = SOURCE.parent.parent / 'lab' / name
        write(Path('/opt/hera') / name, source.read_text(), 0o755)
    domains = CONFIG / 'domains'
    if not domains.exists():
        write(domains, ''.join(domain + '\n' for domain in sorted({address.split('@')[1] for address in ACCOUNTS})), 0o640)
    run('/usr/bin/python3', '-IB', '/opt/hera/mail-admin.py', '--sync')
    run('postfix', '-c', postfix, 'check')
    run('doveconf', '-c', CONFIG / 'dovecot.conf', '-n', stdout=subprocess.DEVNULL)
    run('php-fpm8.3', '--test', '--fpm-config', CONFIG / 'php-fpm.conf')
    for service in [*SOURCE.glob('*.service'), *SOURCE.glob('*.timer')]:
        write(Path('/etc/systemd/system') / service.name, service.read_text())
    # Debian's roundcube-gc.service and roundcube-cleandb.service run with the default `php` (8.5 on
    # hosts with PHP 8.5), which collides with Roundcube 1.6's own array_first() polyfill, and they
    # do not load Hera's webmail config or identity. Override both to use PHP 8.3 and the same
    # config/account as hera-webmail.
    for unit, script in (('roundcube-gc', 'gc.sh'), ('roundcube-cleandb', 'cleandb.sh')):
        override = Path(f'/etc/systemd/system/{unit}.service.d/hera.conf')
        override.parent.mkdir(parents=True, exist_ok=True)
        write(override, (
            '[Service]\n'
            'User=hera-webmail\n'
            'Group=hera-webmail\n'
            'Environment=ROUNDCUBE_CONFIG_DIR=/etc/hera-mail/roundcube\n'
            'ExecStart=\n'
            f'ExecStart=/usr/bin/php8.3 /usr/share/roundcube/bin/{script}\n'
        ))
    run('systemctl', 'daemon-reload')
    units = ['hera-mail-dovecot', 'hera-mail-postfix', 'hera-mail-php', 'hera-webmail', 'hera-mail-admin']
    for unit in units:
        run('systemctl', 'enable', unit)
        run('systemctl', 'reset-failed', unit)
        run('systemctl', 'restart', unit)
        run('systemctl', 'is-active', unit)
    run('systemctl', 'enable', '--now', 'hera-mail-backup.timer')
    for unit in ('roundcube-gc', 'roundcube-cleandb'):
        if Path(f'/usr/lib/systemd/system/{unit}.service').is_file():
            subprocess.run(['systemctl', 'reset-failed', f'{unit}.service'], check=False)
            run('systemctl', 'start', f'{unit}.service')
            if Path(f'/usr/lib/systemd/system/{unit}.timer').is_file():
                run('systemctl', 'enable', '--now', f'{unit}.timer')
    for service in ('spamd.service', 'spamass-milter.service'):
        run('systemctl', 'enable', service)
        run('systemctl', 'restart', service)
        run('systemctl', 'is-active', service)
    print('Hera internal webmail: https://127.0.0.1:19443/')


if __name__ == '__main__':
    main()
