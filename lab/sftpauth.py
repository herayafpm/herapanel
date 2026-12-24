"""Extra SFTP-only accounts per site using chrooted OpenSSH internal-sftp and the site's UID."""
import json
import os
import pwd
import re
import socket
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path('/var/lib/hera-agent')
JAIL_ROOT = Path('/var/lib/hera-sftp')
SITES = Path('/srv/hera/sites')
SSHD = Path('/usr/sbin/sshd')
SSH_CONFIG = Path('/etc/ssh/hera-sftp_config')
UNITS = Path('/etc/systemd/system')
SERVICE = 'hera-sftp.service'
NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')
SITE_ID = re.compile(r'hp_panel_([1-9][0-9]{0,11})')
SUFFIX = re.compile(r'[a-z][a-z0-9_]{0,11}')
USERNAME = re.compile(r'hs_([1-9][0-9]{0,11})_([a-z][a-z0-9_]{0,11})')
OWNER = 0
MAX_ACCOUNTS = 5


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


def load(site_name):
    path = state_path(site_name)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return []
    except OSError:
        raise ValueError('Berkas akun SFTP tidak aman.') from None
    try:
        with os.fdopen(fd, 'r', encoding='utf-8') as source:
            info = os.fstat(source.fileno())
            require(info.st_mode & 0o170000 == 0o100000 and info.st_uid == OWNER and not info.st_mode & 0o077,
                    'Berkas akun SFTP tidak aman.')
            raw = source.read(65537)
        require(len(raw) <= 65536, 'Berkas akun SFTP terlalu besar.')
        return validate_state(json.loads(raw))
    except (ValueError, json.JSONDecodeError):
        raise ValueError('Berkas akun SFTP tidak valid.') from None


def write_state(site_name, suffixes):
    path = state_path(site_name)
    suffixes = validate_state(suffixes)
    if not suffixes:
        path.unlink(missing_ok=True)
        return []
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=ROOT)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump(suffixes, out)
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
    return [dict(username=username_for(site_name, suffix), suffix=suffix) for suffix in load(site_name)]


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


def render_config(states, host_key=None):
    host_key = Path(host_key) if host_key else Path('/etc/ssh/ssh_host_ed25519_key')
    if not host_key.is_file() and host_key == Path('/etc/ssh/ssh_host_ed25519_key'):
        host_key = Path('/etc/ssh/ssh_host_rsa_key')
    require(host_key.is_file(), 'Kunci host SSH belum tersedia.')
    lines = [
        'Port 2222',
        'ListenAddress 127.0.0.1',
        f'HostKey {host_key}',
        'PidFile /run/hera-sftp/sshd.pid',
        'PasswordAuthentication yes',
        'KbdInteractiveAuthentication no',
        'PubkeyAuthentication no',
        'PermitRootLogin no',
        'UsePAM yes',
        'AllowUsers hs_*',
        'Subsystem sftp internal-sftp',
    ]
    for site_name in sorted(states):
        suffixes = validate_state(states[site_name])
        if not suffixes:
            continue
        users = ','.join(username_for(site_name, suffix) for suffix in suffixes)
        lines += [
            f'Match User {users}',
            f'    ChrootDirectory {JAIL_ROOT / site_name}',
            '    ForceCommand internal-sftp',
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
[Service]
RuntimeDirectory=hera-sftp sshd
RuntimeDirectoryMode=0755
ExecStartPre={SSHD} -t -f {SSH_CONFIG}
ExecStart={SSHD} -D -e -f {SSH_CONFIG}
Restart=on-failure
[Install]
WantedBy=multi-user.target
"""


def sync_sshd():
    require(SSHD.is_file(), 'Layanan SFTP (openssh-server) belum dipasang di server.')
    states = {}
    for path in sorted(ROOT.glob('hp_panel_*.sftp.json')):
        site_name = path.name[:-len('.sftp.json')]
        if NAME.fullmatch(site_name) is None:
            continue
        suffixes = load(site_name)
        if suffixes:
            states[site_name] = suffixes
    body = render_config(states)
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
    require(isinstance(data, dict) and set(data) == {'suffix', 'password'}, 'Permintaan akun SFTP tidak valid.')
    suffix = data['suffix']
    require(isinstance(suffix, str) and SUFFIX.fullmatch(suffix) is not None,
            'Akhiran akun SFTP 1–12 huruf kecil, angka atau garis bawah dan diawali huruf.')
    suffixes = load(site_name)
    created = suffix not in suffixes
    require(not created or len(suffixes) < MAX_ACCOUNTS, 'Maksimal 5 akun SFTP per situs.')
    password = validate_password(data['password'], required=created)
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
    try:
        if password is not None:
            run('chpasswd', input=f'{username}:{password}\n')
        if created:
            write_state(site_name, suffixes + [suffix])
        sync_sshd()
    except Exception:
        if created:
            try:
                write_state(site_name, suffixes)
            except Exception:
                pass
        if new_user:
            run('userdel', username, check=False)
        if created and not suffixes:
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
    run('userdel', username, check=False)
    if remaining:
        sync_sshd()
    else:
        sync_sshd()
        remove_jail(site_name)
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
        run('userdel', username, check=False)
    state_path(site_name).unlink(missing_ok=True)
    if had_state and SSHD.is_file():
        try:
            sync_sshd()
        except Exception:
            pass
    if (JAIL_ROOT / site_name).exists() or (UNITS / unit_name(JAIL_ROOT / site_name / 'home')).exists():
        remove_jail(site_name)
