"""Extra SFTP-only accounts per site using chrooted OpenSSH internal-sftp and the site's UID."""
import base64
import binascii
import hashlib
import json
import os
import pwd
import re
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path('/var/lib/hera-agent')
JAIL_ROOT = Path('/var/lib/hera-sftp')
AUTHORIZED = Path('/etc/ssh/hera-sftp-authorized-keys')
HOST_KEY = Path('/etc/ssh/hera-sftp_host_ed25519_key')
HOST_KEY_PUB = Path('/etc/ssh/hera-sftp_host_ed25519_key.pub')
SITES = Path('/srv/hera/sites')
SSHD = Path('/usr/sbin/sshd')
SSH_CONFIG = Path('/etc/ssh/hera-sftp_config')
UNITS = Path('/etc/systemd/system')
SERVICE = 'hera-sftp.service'
NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')
SITE_ID = re.compile(r'hp_panel_([1-9][0-9]{0,11})')
SUFFIX = re.compile(r'[a-z][a-z0-9_]{0,11}')
USERNAME = re.compile(r'hs_([1-9][0-9]{0,11})_([a-z][a-z0-9_]{0,11})')
FINGERPRINT = re.compile(r'SHA256:[A-Za-z0-9+/]{43}')
KEY_TYPES = frozenset((
    'ssh-ed25519', 'ssh-rsa', 'ecdsa-sha2-nistp256', 'ecdsa-sha2-nistp384',
    'ecdsa-sha2-nistp521', 'sk-ssh-ed25519@openssh.com',
    'sk-ecdsa-sha2-nistp256@openssh.com',
))
OWNER = 0
MAX_ACCOUNTS = 5
MAX_KEYS = 5


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_site(site_name):
    require(isinstance(site_name, str) and NAME.fullmatch(site_name) is not None, 'Identitas situs tidak valid.')
    return site_name


def username_for(site_name, suffix):
    site_name = check_site(site_name)
    require(isinstance(suffix, str) and SUFFIX.fullmatch(suffix) is not None,
            'Akhiran akun SFTP 1–12 huruf kecil, angka atau garis bawah dan diawali huruf.')
    value = 'hs_' + SITE_ID.fullmatch(site_name)[1] + '_' + suffix
    require(len(value) <= 32, 'Nama akun SFTP terlalu panjang.')
    return value


def site_for_username(username):
    match = USERNAME.fullmatch(username) if isinstance(username, str) else None
    require(match is not None, 'Nama akun SFTP tidak valid.')
    return 'hp_panel_' + match[1]


def validate_password(value, required):
    if value in (None, ''):
        require(not required, 'Kata sandi wajib untuk akun SFTP baru.')
        return None
    require(isinstance(value, str) and 12 <= len(value.encode('utf-8')) <= 128
            and all(ord(char) >= 32 and ord(char) != 127 for char in value),
            'Kata sandi akun SFTP 12–128 byte tanpa karakter kontrol.')
    return value


def state_path(site_name):
    return ROOT / (check_site(site_name) + '.sftp.json')


def validate_state(value):
    require(isinstance(value, list) and len(value) <= MAX_ACCOUNTS, 'Data akun SFTP tidak valid.')
    out = []
    for suffix in value:
        require(isinstance(suffix, str) and SUFFIX.fullmatch(suffix) is not None, 'Data akun SFTP tidak valid.')
        out.append(suffix)
    require(len(set(out)) == len(out), 'Data akun SFTP tidak valid.')
    return sorted(out)


def _ssh_string(blob, offset):
    invalid = 'Kunci publik SSH tidak valid.'
    require(offset + 4 <= len(blob), invalid)
    length = int.from_bytes(blob[offset:offset + 4], 'big')
    offset += 4
    require(length <= len(blob) - offset, invalid)
    return blob[offset:offset + length], offset + length


def parse_public_key(value):
    """Validate one OpenSSH public key line and return its canonical form and fingerprint."""
    invalid = 'Kunci publik SSH tidak valid.'
    require(isinstance(value, str), invalid)
    line = value.strip()
    require(1 <= len(line) <= 4096 and all(ord(char) >= 32 and ord(char) != 127 for char in line), invalid)
    parts = line.split(None, 2)
    require(len(parts) >= 2, invalid)
    kind, encoded = parts[0], parts[1]
    comment = parts[2].strip() if len(parts) == 3 else ''
    require(kind in KEY_TYPES and len(comment) <= 200
            and re.fullmatch(r'[A-Za-z0-9+/]+', encoded) is not None, invalid)
    try:
        blob = base64.b64decode(encoded + '=' * (-len(encoded) % 4), validate=True)
    except (binascii.Error, ValueError):
        raise ValueError(invalid) from None
    require(len(blob) <= 2048 and base64.b64encode(blob).decode().rstrip('=') == encoded, invalid)
    name, offset = _ssh_string(blob, 0)
    require(name == kind.encode('ascii'), invalid)
    if kind == 'ssh-ed25519':
        public, offset = _ssh_string(blob, offset)
        require(len(public) == 32, invalid)
    elif kind == 'ssh-rsa':
        exponent, offset = _ssh_string(blob, offset)
        modulus, offset = _ssh_string(blob, offset)
        require(len(exponent) <= 8 and len(modulus) <= 1025, invalid)
        e, n = int.from_bytes(exponent, 'big'), int.from_bytes(modulus, 'big')
        require(e >= 3 and e & 1 and n & 1 and 2048 <= n.bit_length() <= 8192, invalid)
    elif kind.startswith('ecdsa-sha2-'):
        curve_name = kind[len('ecdsa-sha2-'):]
        curve, offset = _ssh_string(blob, offset)
        point, offset = _ssh_string(blob, offset)
        size = {'nistp256': 65, 'nistp384': 97, 'nistp521': 133}[curve_name]
        require(curve == curve_name.encode('ascii') and len(point) == size and point[:1] == b'\x04', invalid)
    elif kind == 'sk-ecdsa-sha2-nistp256@openssh.com':
        curve, offset = _ssh_string(blob, offset)
        point, offset = _ssh_string(blob, offset)
        application, offset = _ssh_string(blob, offset)
        require(curve == b'nistp256' and len(point) == 65 and point[:1] == b'\x04'
                and 1 <= len(application) <= 256, invalid)
    else:
        public, offset = _ssh_string(blob, offset)
        application, offset = _ssh_string(blob, offset)
        require(len(public) == 32 and 1 <= len(application) <= 256, invalid)
    require(offset == len(blob), invalid)
    fingerprint = 'SHA256:' + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip('=')
    canonical = f'{kind} {encoded}' + (f' {comment}' if comment else '')
    return dict(line=canonical, fingerprint=fingerprint, type=kind, comment=comment)


def key_summary(info):
    return dict(fingerprint=info['fingerprint'], type=info['type'], comment=info['comment'])


def validate_keys(value, accounts):
    require(isinstance(value, dict) and set(value) <= set(accounts), 'Data kunci SSH tidak valid.')
    out = {}
    for suffix in sorted(value):
        entries = value[suffix]
        require(isinstance(entries, list) and len(entries) <= MAX_KEYS, 'Data kunci SSH tidak valid.')
        parsed, seen = [], set()
        for raw in entries:
            try:
                info = parse_public_key(raw)
            except ValueError:
                raise ValueError('Data kunci SSH tidak valid.') from None
            require(info['fingerprint'] not in seen, 'Data kunci SSH tidak valid.')
            seen.add(info['fingerprint'])
            parsed.append(info['line'])
        if parsed:
            out[suffix] = parsed
    return out


def validate_disabled(value, accounts):
    require(isinstance(value, list) and len(value) <= len(accounts), 'Data akun SFTP tidak valid.')
    out = []
    for suffix in value:
        require(isinstance(suffix, str) and SUFFIX.fullmatch(suffix) is not None and suffix in accounts,
                'Data akun SFTP tidak valid.')
        out.append(suffix)
    require(len(set(out)) == len(out), 'Data akun SFTP tidak valid.')
    return sorted(out)


def _load_document(site_name):
    path = state_path(site_name)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return [], {}, [], []
    except OSError:
        raise ValueError('Berkas akun SFTP tidak aman.') from None
    try:
        with os.fdopen(fd, 'r', encoding='utf-8') as source:
            info = os.fstat(source.fileno())
            require(info.st_mode & 0o170000 == 0o100000 and info.st_uid == OWNER and not info.st_mode & 0o077,
                    'Berkas akun SFTP tidak aman.')
            raw = source.read(65537)
        require(len(raw) <= 65536, 'Berkas akun SFTP terlalu besar.')
        try:
            value = json.loads(raw)
            if isinstance(value, list):
                return validate_state(value), {}, [], []
            require(isinstance(value, dict) and 'accounts' in value
                    and set(value) <= {'accounts', 'keys', 'password_disabled', 'read_only'}, 'Berkas akun SFTP tidak valid.')
            accounts = validate_state(value['accounts'])
            keys = validate_keys(value.get('keys', {}), accounts)
            disabled = validate_disabled(value.get('password_disabled', []), accounts)
            read_only = validate_disabled(value.get('read_only', []), accounts)
            return accounts, keys, disabled, read_only
        except (ValueError, json.JSONDecodeError):
            raise ValueError('Berkas akun SFTP tidak valid.') from None
    except UnicodeDecodeError:
        raise ValueError('Berkas akun SFTP tidak valid.') from None
    except ValueError:
        raise


def load(site_name):
    return _load_document(site_name)[0]


def load_keys(site_name):
    return _load_document(site_name)[1]


def load_disabled(site_name):
    return _load_document(site_name)[2]


def load_read_only(site_name):
    return _load_document(site_name)[3]


def write_state(site_name, suffixes, keys=None, disabled=None, read_only=None):
    path = state_path(site_name)
    suffixes = validate_state(suffixes)
    try:
        _, existing_keys, existing_disabled, existing_read_only = _load_document(site_name)
    except ValueError:
        existing_keys, existing_disabled, existing_read_only = {}, [], []
    stored_keys = existing_keys if keys is None else keys
    stored_disabled = existing_disabled if disabled is None else disabled
    stored_read_only = existing_read_only if read_only is None else read_only
    stored_keys = {suffix: value for suffix, value in stored_keys.items() if suffix in suffixes}
    stored_keys = validate_keys(stored_keys, suffixes)
    stored_disabled = validate_disabled([suffix for suffix in stored_disabled if suffix in suffixes], suffixes)
    stored_read_only = validate_disabled([suffix for suffix in stored_read_only if suffix in suffixes], suffixes)
    if not suffixes:
        path.unlink(missing_ok=True)
        return []
    document = dict(accounts=suffixes)
    if stored_keys:
        document['keys'] = stored_keys
    if stored_disabled:
        document['password_disabled'] = stored_disabled
    if stored_read_only:
        document['read_only'] = stored_read_only
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=ROOT)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump(document, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
    return suffixes


def list_accounts(site_name):
    accounts, keys, disabled, read_only = _load_document(site_name)
    return [dict(username=username_for(site_name, suffix), suffix=suffix,
                 password=suffix not in disabled, read_only=suffix in read_only,
                 keys=[key_summary(parse_public_key(line)) for line in keys.get(suffix, [])])
            for suffix in accounts]


def site_identity(site_name):
    site_name = check_site(site_name)
    try:
        account = pwd.getpwnam(site_name)
    except KeyError:
        raise ValueError('Akun Linux situs tidak ditemukan.') from None
    require(account.pw_uid >= 1000 and account.pw_uid != 0, 'Akun Linux situs tidak valid.')
    return account


def run(*args, input=None, check=True):
    try:
        result = subprocess.run(args, input=input, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        raise ValueError('Perintah SFTP tidak dapat dijalankan.') from None
    if check and result.returncode != 0:
        raise ValueError('Operasi SFTP gagal. Periksa layanan SSH dan jurnal agen.')
    return result


def unit_name(where):
    return run('systemd-escape', '--path', '--suffix=mount', '--', str(where)).stdout.strip()


def ensure_jail(site_name):
    site_name = check_site(site_name)
    source = SITES / site_name
    require(source.is_dir() and not source.is_symlink(), 'Volume situs tidak ditemukan.')
    JAIL_ROOT.mkdir(mode=0o755, parents=True, exist_ok=True)
    os.chown(JAIL_ROOT, 0, 0)
    JAIL_ROOT.chmod(0o755)
    jail = JAIL_ROOT / site_name
    home = jail / 'home'
    jail.mkdir(mode=0o755, exist_ok=True)
    os.chown(jail, 0, 0)
    jail.chmod(0o755)
    if not os.path.ismount(home):
        home.mkdir(mode=0o755, exist_ok=True)
        os.chown(home, 0, 0)
        home.chmod(0o755)
        name = unit_name(home)
        unit = UNITS / name
        after = unit_name(source)
        body = f"""[Unit]
Description=Hera SFTP jail for {site_name}
After={after}
Requires={after}
[Mount]
What={source}
Where={home}
Type=none
Options=bind
[Install]
WantedBy=multi-user.target
"""
        if not unit.exists() or unit.read_text() != body:
            unit.write_text(body)
            run('systemctl', 'daemon-reload')
        run('systemctl', 'enable', '--now', name)
    require(os.path.ismount(home), 'Jail SFTP situs tidak terpasang.')
    return jail


def remove_jail(site_name):
    site_name = check_site(site_name)
    jail = JAIL_ROOT / site_name
    home = jail / 'home'
    name = unit_name(home)
    unit = UNITS / name
    if unit.exists():
        if os.path.ismount(home):
            run('systemctl', 'disable', '--now', name)
        else:
            run('systemctl', 'disable', name, check=False)
        unit.unlink(missing_ok=True)
        run('systemctl', 'daemon-reload')
    if jail.is_dir():
        for path in (home, jail):
            try:
                path.rmdir()
            except OSError:
                pass


def _write_private(path, data, mode):
    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        os.fchmod(fd, mode)
        if os.geteuid() == 0:
            os.fchown(fd, 0, 0)
        with os.fdopen(fd, 'wb') as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def _host_key_info():
    require(not HOST_KEY.is_symlink() and not HOST_KEY_PUB.is_symlink(), 'Kunci host SSH SFTP tidak aman.')
    require(HOST_KEY.is_file() and HOST_KEY_PUB.is_file(), 'Kunci host SSH belum tersedia.')
    if os.geteuid() == 0:
        stat_info = HOST_KEY.stat()
        require(stat_info.st_uid == 0 and not stat_info.st_mode & 0o077, 'Kunci host SSH SFTP tidak aman.')
    info = parse_public_key(HOST_KEY_PUB.read_text(encoding='utf-8').strip())
    require(info['type'] == 'ssh-ed25519', 'Kunci host SSH tidak valid.')
    return info


def host_key_info():
    try:
        return key_summary(_host_key_info())
    except (OSError, ValueError, UnicodeError):
        return None


def _generate_host_key(directory):
    require(directory.is_dir() and not directory.is_symlink(), 'Kunci host SSH belum tersedia.')
    workspace = Path(tempfile.mkdtemp(prefix='hera-sftp-host-', dir=directory))
    try:
        key = workspace / 'key'
        run('ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'hera-sftp host key', '-f', str(key))
        public = Path(str(key) + '.pub').read_text(encoding='utf-8').strip()
        info = parse_public_key(public)
        require(info['type'] == 'ssh-ed25519', 'Kunci host SSH tidak valid.')
        return key.read_bytes(), (public + '\n').encode('utf-8'), info
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def ensure_host_key():
    require(not HOST_KEY.is_symlink() and not HOST_KEY_PUB.is_symlink(), 'Kunci host SSH SFTP tidak aman.')
    if HOST_KEY.is_file():
        if not HOST_KEY_PUB.is_file():
            result = run('ssh-keygen', '-y', '-f', str(HOST_KEY), check=False)
            require(result.returncode == 0, 'Kunci host SSH belum tersedia.')
            public = result.stdout.strip() + ' hera-sftp host key'
            parse_public_key(public)
            _write_private(HOST_KEY_PUB, (public + '\n').encode('utf-8'), 0o644)
        return _host_key_info()
    private, public, info = _generate_host_key(HOST_KEY.parent)
    _write_private(HOST_KEY, private, 0o600)
    _write_private(HOST_KEY_PUB, public, 0o644)
    return _host_key_info()


def rotate_host_key(data=None):
    require(data is None or data == {}, 'Permintaan rotasi kunci host tidak valid.')
    require(SSHD.is_file(), 'Layanan SFTP (openssh-server) belum dipasang di server.')
    require(not HOST_KEY.is_symlink() and not HOST_KEY_PUB.is_symlink(), 'Kunci host SSH SFTP tidak aman.')
    old = None
    if HOST_KEY.exists() or HOST_KEY_PUB.exists():
        require(HOST_KEY.is_file() and HOST_KEY_PUB.is_file(), 'Kunci host SSH belum tersedia.')
        old = (HOST_KEY.read_bytes(), HOST_KEY_PUB.read_bytes())
    private, public, _ = _generate_host_key(HOST_KEY.parent)
    _write_private(HOST_KEY, private, 0o600)
    _write_private(HOST_KEY_PUB, public, 0o644)
    try:
        sync_sshd()
    except Exception:
        if old is not None:
            _write_private(HOST_KEY, old[0], 0o600)
            _write_private(HOST_KEY_PUB, old[1], 0o644)
        else:
            HOST_KEY.unlink(missing_ok=True)
            HOST_KEY_PUB.unlink(missing_ok=True)
        try:
            sync_sshd()
        except Exception:
            pass
        raise
    return host_key_info()


def render_config(states, host_key=None, read_only=None):
    host_key = Path(host_key) if host_key else HOST_KEY
    require(host_key.is_file(), 'Kunci host SSH belum tersedia.')
    read_only = read_only or {}
    lines = [
        'Port 2222',
        'ListenAddress 127.0.0.1',
        f'HostKey {host_key}',
        'PidFile /run/hera-sftp/sshd.pid',
        'PasswordAuthentication yes',
        'KbdInteractiveAuthentication no',
        'PubkeyAuthentication yes',
        f'AuthorizedKeysFile {AUTHORIZED}/%u',
        'Ciphers chacha20-poly1305@openssh.com,aes256-gcm@openssh.com,aes128-gcm@openssh.com',
        'MACs hmac-sha2-512-etm@openssh.com,hmac-sha2-256-etm@openssh.com',
        'KexAlgorithms curve25519-sha256,curve25519-sha256@libssh.org',
        'HostKeyAlgorithms ssh-ed25519',
        'PermitRootLogin no',
        'UsePAM yes',
        'AllowUsers hs_*',
        'Subsystem sftp internal-sftp',
    ]
    for site_name in sorted(states):
        suffixes = validate_state(states[site_name])
        if not suffixes:
            continue
        flags = set(validate_disabled(read_only.get(site_name, []), suffixes))
        writable = [suffix for suffix in suffixes if suffix not in flags]
        restricted = [suffix for suffix in suffixes if suffix in flags]
        for group, command in ((writable, 'internal-sftp'), (restricted, 'internal-sftp -R')):
            if not group:
                continue
            users = ','.join(username_for(site_name, suffix) for suffix in group)
            lines += [
                f'Match User {users}',
                f'    ChrootDirectory {JAIL_ROOT / site_name}',
                f'    ForceCommand {command}',
                '    AllowTcpForwarding no',
                '    AllowAgentForwarding no',
                '    X11Forwarding no',
                '    PermitTTY no',
                '    PermitTunnel no',
            ]
    return '\n'.join(lines) + '\n'


def unit_text():
    return f"""[Unit]
Description=Hera lab SFTP service
After=network.target
StartLimitIntervalSec=0
[Service]
RuntimeDirectory=hera-sftp sshd
RuntimeDirectoryMode=0755
ExecStartPre={SSHD} -t -f {SSH_CONFIG}
ExecStart={SSHD} -D -e -f {SSH_CONFIG}
Restart=on-failure
[Install]
WantedBy=multi-user.target
"""


def check_authorized_dir():
    if AUTHORIZED.is_symlink() or (AUTHORIZED.exists() and not AUTHORIZED.is_dir()):
        raise ValueError('Direktori kunci SSH SFTP tidak aman.')
    AUTHORIZED.mkdir(mode=0o755, parents=True, exist_ok=True)
    if os.geteuid() == 0:
        os.chown(AUTHORIZED, 0, 0)
    AUTHORIZED.chmod(0o755)


def write_authorized(username, lines):
    require(isinstance(username, str) and USERNAME.fullmatch(username) is not None, 'Nama akun SFTP tidak valid.')
    require(isinstance(lines, list) and len(lines) <= MAX_KEYS, 'Data kunci SSH tidak valid.')
    body = ''.join(parse_public_key(line)['line'] + '\n' for line in lines)
    check_authorized_dir()
    path = AUTHORIZED / username
    if not body:
        if path.is_symlink() or path.is_file():
            path.unlink(missing_ok=True)
        return
    if path.is_symlink() or path.is_dir():
        raise ValueError('Direktori kunci SSH SFTP tidak aman.')
    fd, temporary = tempfile.mkstemp(prefix=username + '.', suffix='.tmp', dir=AUTHORIZED)
    try:
        os.fchmod(fd, 0o644)
        if os.geteuid() == 0:
            os.fchown(fd, 0, 0)
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            out.write(body)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def sync_authorized(states, keys):
    entries = {}
    for site_name, suffixes in states.items():
        for suffix in suffixes:
            lines = keys.get(site_name, {}).get(suffix, [])
            if lines:
                entries[username_for(site_name, suffix)] = lines
    check_authorized_dir()
    for username, lines in sorted(entries.items()):
        write_authorized(username, lines)
    for path in AUTHORIZED.iterdir():
        if path.name not in entries and (path.is_file() or path.is_symlink()):
            path.unlink(missing_ok=True)
    return entries


def remove_authorized(username):
    if not isinstance(username, str) or USERNAME.fullmatch(username) is None:
        return
    if AUTHORIZED.is_symlink() or not AUTHORIZED.is_dir():
        return
    path = AUTHORIZED / username
    if path.is_file() or path.is_symlink():
        path.unlink(missing_ok=True)


def remove_site_authorized(site_name):
    site_name = check_site(site_name)
    if AUTHORIZED.is_symlink() or not AUTHORIZED.is_dir():
        return
    prefix = 'hs_' + SITE_ID.fullmatch(site_name)[1] + '_'
    for path in AUTHORIZED.iterdir():
        if path.name.startswith(prefix) and USERNAME.fullmatch(path.name) is not None \
                and (path.is_file() or path.is_symlink()):
            path.unlink(missing_ok=True)


def sync_sshd():
    require(SSHD.is_file(), 'Layanan SFTP (openssh-server) belum dipasang di server.')
    ensure_host_key()
    states, keys, read_only = {}, {}, {}
    for path in sorted(ROOT.glob('hp_panel_*.sftp.json')):
        site_name = path.name[:-len('.sftp.json')]
        if NAME.fullmatch(site_name) is None:
            continue
        accounts, site_keys, _, site_read_only = _load_document(site_name)
        if accounts:
            states[site_name] = accounts
            if site_keys:
                keys[site_name] = site_keys
            if site_read_only:
                read_only[site_name] = site_read_only
    body = render_config(states, read_only=read_only)
    privsep = Path('/run/sshd')
    privsep.mkdir(mode=0o755, exist_ok=True)
    os.chown(privsep, 0, 0)
    privsep.chmod(0o755)
    old = SSH_CONFIG.read_text() if SSH_CONFIG.is_file() else None
    if old != body:
        fd, temporary = tempfile.mkstemp(prefix='hera-sftp-', suffix='.conf', dir=SSH_CONFIG.parent)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as out:
                out.write(body)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, SSH_CONFIG)
        except BaseException:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise
    test = run(SSHD, '-t', '-f', str(SSH_CONFIG), check=False)
    if test.returncode != 0:
        if old is not None:
            SSH_CONFIG.write_text(old)
            SSH_CONFIG.chmod(0o600)
        else:
            SSH_CONFIG.unlink(missing_ok=True)
        raise ValueError('Konfigurasi SFTP tidak valid.')
    try:
        sync_authorized(states, keys)
    except Exception:
        if old is not None:
            SSH_CONFIG.write_text(old)
            SSH_CONFIG.chmod(0o600)
        else:
            SSH_CONFIG.unlink(missing_ok=True)
        raise
    unit = UNITS / SERVICE
    text = unit_text()
    if not unit.exists() or unit.read_text() != text:
        unit.write_text(text)
        run('systemctl', 'daemon-reload')
    run('systemctl', 'enable', SERVICE)
    active = run('systemctl', 'is-active', '--quiet', SERVICE, check=False).returncode == 0
    if states or active:
        try:
            run('systemctl', 'restart', SERVICE)
            for _ in range(60):
                try:
                    with socket.create_connection(('127.0.0.1', 2222), timeout=.2) as probe:
                        probe.settimeout(1)
                        if probe.recv(16).startswith(b'SSH-'):
                            break
                except OSError:
                    pass
                time.sleep(.1)
            else:
                raise ValueError('Konfigurasi SFTP tidak valid.')
            run('systemctl', 'is-active', '--quiet', SERVICE)
        except ValueError:
            if old is not None:
                SSH_CONFIG.write_text(old)
                SSH_CONFIG.chmod(0o600)
                run('systemctl', 'restart', SERVICE, check=False)
            raise
    return states


def save(site_name, data):
    site_name = check_site(site_name)
    require(isinstance(data, dict) and {'suffix', 'password'} <= set(data)
            <= {'suffix', 'password', 'password_disabled', 'read_only', 'key'},
            'Permintaan akun SFTP tidak valid.')
    suffix = data['suffix']
    require(isinstance(suffix, str) and SUFFIX.fullmatch(suffix) is not None,
            'Akhiran akun SFTP 1–12 huruf kecil, angka atau garis bawah dan diawali huruf.')
    accounts, keys, disabled, read_only_flags = _load_document(site_name)
    created = suffix not in accounts
    require(not created or len(accounts) < MAX_ACCOUNTS, 'Maksimal 5 akun SFTP per situs.')
    password_disabled = data.get('password_disabled', False if created else suffix in disabled)
    require(isinstance(password_disabled, bool), 'Permintaan akun SFTP tidak valid.')
    read_only = data.get('read_only', False if created else suffix in read_only_flags)
    require(isinstance(read_only, bool), 'Permintaan akun SFTP tidak valid.')
    key_info = parse_public_key(data['key']) if 'key' in data else None
    entries = keys.get(suffix, [])
    if key_info is not None:
        require(len(entries) < MAX_KEYS, 'Maksimal 5 kunci SSH per akun SFTP.')
        require(all(parse_public_key(line)['fingerprint'] != key_info['fingerprint'] for line in entries),
                'Kunci publik SSH duplikat.')
    if password_disabled:
        require(key_info is not None or entries, 'Akun tanpa sandi memerlukan minimal satu kunci SSH.')
        require(data['password'] in (None, ''), 'Kata sandi tidak boleh diisi saat menonaktifkan sandi.')
        password = None
    else:
        password = validate_password(data['password'], required=created or suffix in disabled)
    updated_keys = dict(keys)
    if key_info is not None:
        updated_keys[suffix] = entries + [key_info['line']]
    updated_disabled = set(disabled)
    if password_disabled:
        updated_disabled.add(suffix)
    else:
        updated_disabled.discard(suffix)
    new_disabled = sorted(updated_disabled)
    updated_read_only = set(read_only_flags)
    if read_only:
        updated_read_only.add(suffix)
    else:
        updated_read_only.discard(suffix)
    new_read_only = sorted(updated_read_only)
    site = site_identity(site_name)
    username = username_for(site_name, suffix)
    ensure_jail(site_name)
    existing = None
    try:
        existing = pwd.getpwnam(username)
    except KeyError:
        pass
    new_user = False
    if existing is None:
        run('useradd', '-M', '-o', '-u', str(site.pw_uid), '-g', str(site.pw_gid),
            '-d', '/home', '-s', '/usr/sbin/nologin', username)
        new_user = True
    else:
        require(existing.pw_uid == site.pw_uid, 'Akun SFTP dengan nama itu sudah ada dengan identitas lain.')
    state_changed = (created or key_info is not None or password_disabled != (suffix in disabled)
                     or read_only != (suffix in read_only_flags))
    try:
        if password is not None:
            run('chpasswd', input=f'{username}:{password}\n')
        if password_disabled:
            run('usermod', '-L', username)
        if state_changed:
            write_state(site_name, accounts + ([suffix] if created else []), updated_keys, new_disabled, new_read_only)
        sync_sshd()
    except Exception:
        if state_changed:
            try:
                write_state(site_name, accounts, keys, disabled, read_only_flags)
            except Exception:
                pass
        if new_user:
            run('userdel', '-f', username, check=False)
        if created and not accounts:
            try:
                remove_jail(site_name)
            except Exception:
                pass
        try:
            sync_sshd()
        except Exception:
            pass
        raise
    return list_accounts(site_name)


def delete(site_name, data):
    site_name = check_site(site_name)
    require(isinstance(data, dict) and set(data) == {'suffix'}, 'Permintaan akun SFTP tidak valid.')
    suffix = data['suffix']
    require(isinstance(suffix, str) and SUFFIX.fullmatch(suffix) is not None,
            'Akhiran akun SFTP 1–12 huruf kecil, angka atau garis bawah dan diawali huruf.')
    suffixes = load(site_name)
    require(suffix in suffixes, 'Akun SFTP tidak ditemukan.')
    username = username_for(site_name, suffix)
    remaining = [item for item in suffixes if item != suffix]
    write_state(site_name, remaining)
    run('userdel', '-f', username, check=False)
    remove_authorized(username)
    sync_sshd()
    if not remaining:
        remove_jail(site_name)
    return list_accounts(site_name)


def add_key(site_name, data):
    site_name = check_site(site_name)
    require(isinstance(data, dict) and set(data) == {'suffix', 'key'}, 'Permintaan kunci SSH tidak valid.')
    suffix = data['suffix']
    require(isinstance(suffix, str) and SUFFIX.fullmatch(suffix) is not None,
            'Akhiran akun SFTP 1–12 huruf kecil, angka atau garis bawah dan diawali huruf.')
    info = parse_public_key(data['key'])
    accounts, keys, disabled, read_only = _load_document(site_name)
    require(suffix in accounts, 'Akun SFTP tidak ditemukan.')
    entries = keys.get(suffix, [])
    require(len(entries) < MAX_KEYS, 'Maksimal 5 kunci SSH per akun SFTP.')
    require(all(parse_public_key(line)['fingerprint'] != info['fingerprint'] for line in entries),
            'Kunci publik SSH duplikat.')
    updated = dict(keys)
    updated[suffix] = entries + [info['line']]
    write_state(site_name, accounts, updated, disabled, read_only)
    username = username_for(site_name, suffix)
    try:
        sync_sshd()
    except Exception:
        try:
            write_state(site_name, accounts, keys, disabled, read_only)
            sync_sshd()
        except Exception:
            try:
                write_authorized(username, entries)
            except Exception:
                try:
                    remove_authorized(username)
                except Exception:
                    pass
        raise
    return list_accounts(site_name)


def delete_key(site_name, data):
    site_name = check_site(site_name)
    require(isinstance(data, dict) and set(data) == {'suffix', 'fingerprint'}, 'Permintaan kunci SSH tidak valid.')
    suffix = data['suffix']
    require(isinstance(suffix, str) and SUFFIX.fullmatch(suffix) is not None,
            'Akhiran akun SFTP 1–12 huruf kecil, angka atau garis bawah dan diawali huruf.')
    fingerprint = data['fingerprint']
    require(isinstance(fingerprint, str) and FINGERPRINT.fullmatch(fingerprint) is not None,
            'Permintaan kunci SSH tidak valid.')
    accounts, keys, disabled, read_only = _load_document(site_name)
    require(suffix in accounts, 'Akun SFTP tidak ditemukan.')
    entries = keys.get(suffix, [])
    match = [line for line in entries if parse_public_key(line)['fingerprint'] == fingerprint]
    require(match, 'Kunci SSH tidak ditemukan.')
    remaining = [line for line in entries if line not in match]
    if not remaining and suffix in disabled:
        raise ValueError('Akun tanpa sandi harus memiliki minimal satu kunci SSH.')
    updated = dict(keys)
    if remaining:
        updated[suffix] = remaining
    else:
        updated.pop(suffix, None)
    write_state(site_name, accounts, updated, disabled, read_only)
    username = username_for(site_name, suffix)
    try:
        sync_sshd()
    except Exception:
        try:
            write_state(site_name, accounts, keys, disabled, read_only)
            sync_sshd()
        except Exception:
            try:
                write_authorized(username, entries)
            except Exception:
                pass
        raise
    return list_accounts(site_name)


def cleanup_site(site_name):
    """Called before a site's volume and Linux account are removed during purge."""
    site_name = check_site(site_name)
    had_state = state_path(site_name).exists()
    try:
        suffixes = load(site_name)
    except ValueError:
        suffixes = []
    for suffix in suffixes:
        username = username_for(site_name, suffix)
        try:
            pwd.getpwnam(username)
        except KeyError:
            continue
        run('userdel', '-f', username, check=False)
    state_path(site_name).unlink(missing_ok=True)
    if had_state and SSHD.is_file():
        try:
            sync_sshd()
        except Exception:
            pass
    remove_site_authorized(site_name)
    if (JAIL_ROOT / site_name).exists() or (UNITS / unit_name(JAIL_ROOT / site_name / 'home')).exists():
        remove_jail(site_name)
