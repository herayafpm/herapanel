"""SFTP account naming, private state, SSH keys and sshd configuration rendering."""
import base64
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import sftpauth

sftpauth.OWNER = os.geteuid()


def rejected(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise AssertionError(f'accepted invalid arguments: {args!r}')


def wire_string(value):
    return len(value).to_bytes(4, 'big') + value


def public_key(kind, *fields):
    blob = wire_string(kind.encode()) + b''.join(wire_string(field) for field in fields)
    return kind + ' ' + base64.b64encode(blob).decode().rstrip('='), blob


ED_LINE, ED_BLOB = public_key('ssh-ed25519', b'\x01' * 32)
ED_LINE += ' test@example'
FINGERPRINT = 'SHA256:' + base64.b64encode(hashlib.sha256(ED_BLOB).digest()).decode().rstrip('=')
parsed = sftpauth.parse_public_key('  ' + ED_LINE + '  ')
assert parsed == dict(line=ED_LINE, fingerprint=FINGERPRINT, type='ssh-ed25519', comment='test@example'), parsed
assert sftpauth.key_summary(parsed) == dict(fingerprint=FINGERPRINT, type='ssh-ed25519', comment='test@example')
for kind, fields in [
    ('ecdsa-sha2-nistp256', [b'nistp256', b'\x04' + b'\x02' * 64]),
    ('ecdsa-sha2-nistp384', [b'nistp384', b'\x04' + b'\x03' * 96]),
    ('ecdsa-sha2-nistp521', [b'nistp521', b'\x04' + b'\x04' * 132]),
    ('ssh-rsa', [b'\x01\x00\x01', ((1 << 2047) | 1).to_bytes(256, 'big')]),
    ('sk-ssh-ed25519@openssh.com', [b'\x05' * 32, b'ssh:']),
    ('sk-ecdsa-sha2-nistp256@openssh.com', [b'nistp256', b'\x04' + b'\x06' * 64, b'ssh:']),
]:
    line, blob = public_key(kind, *fields)
    assert sftpauth.parse_public_key(line)['fingerprint'] == 'SHA256:' + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip('=')
for value in [None, '', 'ssh-ed25519', 'ssh-ed25519 !!!', 'ssh-ed25519 AAAA', ED_LINE + '\nssh-rsa AAAA',
              ED_LINE.replace('ssh-ed25519', 'ssh-rsa'), ED_LINE + ' ' + 'x' * 201,
              ED_LINE.replace(' ', '\t', 1), ED_LINE + '\x01', 'ssh-unknown ' + ED_LINE.split()[1]]:
    rejected(sftpauth.parse_public_key, value)
rejected(sftpauth.parse_public_key, public_key('ssh-ed25519', b'\x01' * 31)[0])
rejected(sftpauth.parse_public_key, public_key('ssh-ed25519', b'\x01' * 32, b'extra')[0])
rejected(sftpauth.parse_public_key, public_key('ssh-rsa', b'\x01\x00\x01', b'\x7f' + b'\xff' * 254)[0])
rejected(sftpauth.parse_public_key, public_key('ecdsa-sha2-nistp256', b'nistp256', b'\x02' + b'\x01' * 64)[0])
line, _ = public_key('ssh-ed25519', b'\x01' * 32)
rejected(sftpauth.parse_public_key, f'ssh-ed25519 {line.split()[1][:-1]}')

assert sftpauth.username_for('hp_panel_7', 'deploy') == 'hs_7_deploy'
assert sftpauth.site_for_username('hs_7_deploy') == 'hp_panel_7'
assert sftpauth.username_for('hp_panel_123456789012', 'a1_b2') == 'hs_123456789012_a1_b2'
for site, suffix in [('hp_panel_0', 'app'), ('../x', 'app'), ('hp_panel_7', 'App'), ('hp_panel_7', '1app'),
                     ('hp_panel_7', 'a-b'), ('hp_panel_7', 'a' * 13), ('hp_panel_7', None)]:
    rejected(sftpauth.username_for, site, suffix)
for value in ['hs_0_app', 'hs_7_App', 'other', None, '../hs_7_app']:
    rejected(sftpauth.site_for_username, value)
assert sftpauth.validate_password('', False) is None
assert sftpauth.validate_password(None, False) is None
assert sftpauth.validate_password('rahasia-12345', True) == 'rahasia-12345'
rejected(sftpauth.validate_password, '', True)
rejected(sftpauth.validate_password, 'pendek', True)
rejected(sftpauth.validate_password, 'baris\nbaru-12345', True)
assert sftpauth.validate_state(['b', 'a']) == ['a', 'b']
rejected(sftpauth.validate_state, ['a', 'a'])
rejected(sftpauth.validate_state, 'a')
rejected(sftpauth.validate_state, ['a'] * 6)
rejected(sftpauth.validate_keys, {'app': [ED_LINE]}, [])
rejected(sftpauth.validate_keys, {'app': [ED_LINE, ED_LINE]}, ['app'])
rejected(sftpauth.validate_keys, {'app': ['bad']}, ['app'])
rejected(sftpauth.validate_keys, {'app': [ED_LINE] * 6}, ['app'])
assert sftpauth.validate_keys({'app': ['  ' + ED_LINE + ' ']}, ['app']) == {'app': [ED_LINE]}
# Stopping the SFTP service must never remove /run/sshd, which the system sshd also uses.
assert 'RuntimeDirectory=hera-sftp\n' in sftpauth.unit_text()
assert 'RuntimeDirectory=hera-sftp sshd' not in sftpauth.unit_text()

ORIGINAL_AUTHORIZED = sftpauth.AUTHORIZED
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    sftpauth.ROOT = root
    sftpauth.AUTHORIZED = root / 'authorized'
    name = 'hp_panel_7'
    assert sftpauth.load(name) == []
    assert sftpauth.load_keys(name) == {}
    assert sftpauth.load_disabled(name) == []
    assert sftpauth.load_read_only(name) == []
    assert sftpauth.write_state(name, ['web', 'app']) == ['app', 'web']
    path = sftpauth.state_path(name)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and path.stat().st_uid == os.geteuid()
    assert sftpauth.load(name) == ['app', 'web'] and sftpauth.load_keys(name) == {}
    assert sftpauth.list_accounts(name) == [
        {'username': 'hs_7_app', 'suffix': 'app', 'password': True, 'read_only': False, 'keys': []},
        {'username': 'hs_7_web', 'suffix': 'web', 'password': True, 'read_only': False, 'keys': []}]
    # Keys, password-disabled and read-only flags round-trip and follow the remaining accounts.
    sftpauth.write_state(name, ['app', 'web'], {'app': [ED_LINE], 'web': [ED_LINE]}, ['app'], ['web'])
    assert sftpauth.load_keys(name) == {'app': [ED_LINE], 'web': [ED_LINE]}
    assert sftpauth.load_disabled(name) == ['app']
    assert sftpauth.load_read_only(name) == ['web']
    assert sftpauth.list_accounts(name)[0] == {
        'username': 'hs_7_app', 'suffix': 'app', 'password': False, 'read_only': False, 'keys': [sftpauth.key_summary(parsed)]}
    assert sftpauth.list_accounts(name)[1]['read_only'] is True
    sftpauth.write_state(name, ['app', 'web'])
    assert sftpauth.write_state(name, ['app']) == ['app']
    assert sftpauth.load_keys(name) == {'app': [ED_LINE]} and sftpauth.load_disabled(name) == ['app']
    assert sftpauth.load_read_only(name) == []
    assert sftpauth.write_state(name, ['web'], read_only=['web']) == ['web']
    assert sftpauth.load_keys(name) == {} and sftpauth.load_disabled(name) == []
    assert sftpauth.load_read_only(name) == ['web']
    # Legacy list documents stay readable; new writes carry accounts, keys and disabled/read-only flags.
    path.write_text(json.dumps(['web']))
    assert sftpauth.load(name) == ['web'] and sftpauth.load_keys(name) == {} and sftpauth.load_disabled(name) == []
    assert sftpauth.load_read_only(name) == []
    path.write_text(json.dumps({'accounts': ['web'], 'keys': {}, 'password_disabled': [], 'read_only': []}))
    assert sftpauth.load(name) == ['web']
    for bad in [json.dumps({'accounts': ['web'], 'keys': {'gone': [ED_LINE]}}),
                json.dumps({'accounts': ['web'], 'keys': {'web': ['bad']}}),
                json.dumps({'accounts': ['web'], 'password_disabled': ['gone']}),
                json.dumps({'accounts': ['web'], 'password_disabled': ['web', 'web']}),
                json.dumps({'accounts': ['web'], 'password_disabled': 'web'}),
                json.dumps({'accounts': ['web'], 'read_only': ['gone']}),
                json.dumps({'accounts': ['web'], 'read_only': ['web', 'web']}),
                json.dumps({'accounts': ['web'], 'read_only': 'web'}),
                json.dumps({'keys': {}}), json.dumps({'accounts': ['web'], 'extra': 1})]:
        path.write_text(bad)
        rejected(sftpauth.load, name)
    assert sftpauth.write_state(name, []) == [] and not path.exists()
    sftpauth.write_state(name, ['app'])
    path.chmod(0o644)
    rejected(sftpauth.load, name)
    path.chmod(0o600)
    path.write_text(json.dumps(['Bad']))
    rejected(sftpauth.load, name)
    path.unlink()
    real = root / 'real.json'
    real.write_text(json.dumps(['app']))
    path.symlink_to(real)
    rejected(sftpauth.load, name)
    path.unlink()
    # Key operations validate, enforce the 5-key limit and roll back state when sshd sync fails.
    sftpauth.write_state(name, ['app'])
    synced = []
    original_sync = sftpauth.sync_sshd
    sftpauth.sync_sshd = lambda: synced.append('ok')
    try:
        accounts = sftpauth.add_key(name, {'suffix': 'app', 'key': '  ' + ED_LINE + ' '})
        assert accounts[0]['keys'][0]['fingerprint'] == FINGERPRINT and synced == ['ok']
        rejected(sftpauth.add_key, name, {'suffix': 'app', 'key': ED_LINE})
        rejected(sftpauth.add_key, name, {'suffix': 'web', 'key': ED_LINE})
        rejected(sftpauth.add_key, name, {'suffix': 'app', 'key': 'bad'})
        rejected(sftpauth.add_key, name, {'suffix': 'app', 'key': ED_LINE, 'extra': 1})
        for index in range(1, 5):
            extra, _ = public_key('ssh-ed25519', bytes([index + 1]) * 32)
            assert len(sftpauth.add_key(name, {'suffix': 'app', 'key': extra})[0]['keys']) == index + 1
        extra, _ = public_key('ssh-ed25519', b'\x09' * 32)
        rejected(sftpauth.add_key, name, {'suffix': 'app', 'key': extra})
        rejected(sftpauth.delete_key, name, {'suffix': 'app', 'fingerprint': 'SHA256:' + 'A' * 43})
        rejected(sftpauth.delete_key, name, {'suffix': 'web', 'fingerprint': FINGERPRINT})
        rejected(sftpauth.delete_key, name, {'suffix': 'app', 'fingerprint': 'bad'})
        rejected(sftpauth.delete_key, name, {'suffix': 'app', 'fingerprint': FINGERPRINT, 'extra': 1})
        removed = sftpauth.delete_key(name, {'suffix': 'app', 'fingerprint': FINGERPRINT})
        assert len(removed[0]['keys']) == 4 and all(item['fingerprint'] != FINGERPRINT for item in removed[0]['keys'])
        # A password-disabled account cannot lose its last SSH key.
        sftpauth.write_state(name, ['app'], {'app': [ED_LINE]}, ['app'])
        assert sftpauth.list_accounts(name)[0]['password'] is False
        rejected(sftpauth.delete_key, name, {'suffix': 'app', 'fingerprint': FINGERPRINT})
        assert sftpauth.load_keys(name) == {'app': [ED_LINE]} and sftpauth.load_disabled(name) == ['app']
        extra, _ = public_key('ssh-ed25519', b'\x07' * 32)
        second = sftpauth.add_key(name, {'suffix': 'app', 'key': extra})
        assert len(second[0]['keys']) == 2 and sftpauth.load_disabled(name) == ['app']
        removed = sftpauth.delete_key(name, {'suffix': 'app', 'fingerprint': FINGERPRINT})
        assert len(removed[0]['keys']) == 1 and sftpauth.load_disabled(name) == ['app']

        def failing_sync():
            synced.append('fail')
            raise ValueError('sync gagal')

        sftpauth.sync_sshd = failing_sync
        before = sftpauth.load_keys(name)
        rejected(sftpauth.add_key, name, {'suffix': 'app', 'key': ED_LINE})
        assert sftpauth.load_keys(name) == before
        rejected(sftpauth.delete_key, name, {'suffix': 'app', 'fingerprint': before['app'][0]})
        assert sftpauth.load_keys(name) == before
    finally:
        sftpauth.sync_sshd = original_sync
        sftpauth.write_state(name, [])
    # Authorized key files contain canonical public keys and stale account files are removed.
    entries = sftpauth.sync_authorized(
        {'hp_panel_7': ['app', 'web']}, {'hp_panel_7': {'app': [ED_LINE], 'web': []}})
    assert entries == {'hs_7_app': [ED_LINE]}
    key_file = sftpauth.AUTHORIZED / 'hs_7_app'
    assert key_file.read_text() == ED_LINE + '\n' and stat.S_IMODE(key_file.stat().st_mode) == 0o644
    assert not (sftpauth.AUTHORIZED / 'hs_7_web').exists()
    (sftpauth.AUTHORIZED / 'hs_70_ops').write_text('keep')
    (sftpauth.AUTHORIZED / 'stale').write_text('old')
    sftpauth.sync_authorized({}, {})
    assert sorted(path.name for path in sftpauth.AUTHORIZED.iterdir()) == []
    (sftpauth.AUTHORIZED / 'hs_7_app').write_text('key')
    (sftpauth.AUTHORIZED / 'hs_70_ops').write_text('keep')
    sftpauth.remove_authorized('hs_7_app')
    sftpauth.remove_authorized('../x')
    assert sorted(path.name for path in sftpauth.AUTHORIZED.iterdir()) == ['hs_70_ops']
    (sftpauth.AUTHORIZED / 'hs_7_web').write_text('key')
    sftpauth.remove_site_authorized('hp_panel_7')
    assert sorted(path.name for path in sftpauth.AUTHORIZED.iterdir()) == ['hs_70_ops']
    rejected(sftpauth.write_authorized, '../x', [])
    rejected(sftpauth.write_authorized, 'hs_7_app', ['bad'])
    key = root / 'hostkey'
    key.write_text('dummy')
    sftpauth.AUTHORIZED = ORIGINAL_AUTHORIZED
    config = sftpauth.render_config({'hp_panel_7': ['web', 'app'], 'hp_panel_9': [], 'hp_panel_10': ['ops']}, key)
    assert 'Port 2222\nListenAddress 127.0.0.1\n' in config
    assert 'AllowUsers hs_*\n' in config and 'Subsystem sftp internal-sftp\n' in config
    assert 'PubkeyAuthentication yes\n' in config and 'AuthorizedKeysFile /etc/ssh/hera-sftp-authorized-keys/%u\n' in config
    assert f'HostKey {key}\n' in config
    assert 'Ciphers chacha20-poly1305@openssh.com,aes256-gcm@openssh.com,aes128-gcm@openssh.com\n' in config
    assert 'MACs hmac-sha2-512-etm@openssh.com,hmac-sha2-256-etm@openssh.com\n' in config
    assert 'KexAlgorithms curve25519-sha256,curve25519-sha256@libssh.org\n' in config
    assert 'HostKeyAlgorithms ssh-ed25519\n' in config
    assert 'Match User hs_7_app,hs_7_web\n    ChrootDirectory /var/lib/hera-sftp/hp_panel_7\n' in config
    assert 'Match User hs_10_ops\n    ChrootDirectory /var/lib/hera-sftp/hp_panel_10\n' in config
    assert 'hp_panel_9' not in config
    assert 'ForceCommand internal-sftp' in config and 'AllowTcpForwarding no' in config
    restricted = sftpauth.render_config({'hp_panel_7': ['web', 'app']}, key, {'hp_panel_7': ['web']})
    assert 'Match User hs_7_app\n    ChrootDirectory /var/lib/hera-sftp/hp_panel_7\n    ForceCommand internal-sftp\n' in restricted
    assert 'Match User hs_7_web\n    ChrootDirectory /var/lib/hera-sftp/hp_panel_7\n    ForceCommand internal-sftp -R\n' in restricted
    rejected(sftpauth.render_config, {'hp_panel_7': ['../bad']}, key)
    rejected(sftpauth.render_config, {'hp_panel_7': ['web']}, key, {'hp_panel_7': ['gone']})
    # Dedicated host key generation, rotation and rollback on failed sshd synchronization.
    saved_host = (sftpauth.HOST_KEY, sftpauth.HOST_KEY_PUB, sftpauth.SSHD, sftpauth.sync_sshd)
    try:
        sftpauth.HOST_KEY = root / 'hera_host_key'
        sftpauth.HOST_KEY_PUB = root / 'hera_host_key.pub'
        sftpauth.SSHD = root / 'sshd'
        sftpauth.SSHD.write_text('dummy')
        sftpauth.sync_sshd = lambda: synced.append('host')
        assert sftpauth.host_key_info() is None
        generated = sftpauth.ensure_host_key()
        assert generated['type'] == 'ssh-ed25519' and generated['fingerprint'].startswith('SHA256:')
        assert sftpauth.host_key_info()['fingerprint'] == generated['fingerprint']
        assert stat.S_IMODE(sftpauth.HOST_KEY.stat().st_mode) == 0o600
        assert stat.S_IMODE(sftpauth.HOST_KEY_PUB.stat().st_mode) == 0o644
        assert sftpauth.ensure_host_key()['fingerprint'] == generated['fingerprint']
        sftpauth.HOST_KEY_PUB.unlink()
        assert sftpauth.ensure_host_key()['fingerprint'] == generated['fingerprint']
        before_rotate = sftpauth.host_key_info()['fingerprint']
        rotated = sftpauth.rotate_host_key()
        assert rotated['fingerprint'] != before_rotate and rotated['type'] == 'ssh-ed25519'
        assert sftpauth.host_key_info()['fingerprint'] == rotated['fingerprint']
        private_before = sftpauth.HOST_KEY.read_bytes()

        def broken_sync():
            raise ValueError('sync gagal')

        sftpauth.sync_sshd = broken_sync
        rejected(sftpauth.rotate_host_key)
        assert sftpauth.host_key_info()['fingerprint'] == rotated['fingerprint']
        assert sftpauth.HOST_KEY.read_bytes() == private_before
    finally:
        sftpauth.HOST_KEY, sftpauth.HOST_KEY_PUB, sftpauth.SSHD, sftpauth.sync_sshd = saved_host
print('sftpauth OK')
