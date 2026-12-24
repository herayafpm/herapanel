"""SFTP account naming, private state and sshd configuration rendering."""
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import sftpauth


def rejected(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise AssertionError(f'accepted invalid arguments: {args!r}')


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

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    sftpauth.ROOT = root
    name = 'hp_panel_7'
    assert sftpauth.load(name) == []
    assert sftpauth.write_state(name, ['web', 'app']) == ['app', 'web']
    path = sftpauth.state_path(name)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and path.stat().st_uid == os.geteuid()
    assert sftpauth.load(name) == ['app', 'web']
    assert sftpauth.list_accounts(name) == [
        {'username': 'hs_7_app', 'suffix': 'app'}, {'username': 'hs_7_web', 'suffix': 'web'}]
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
    key = root / 'hostkey'
    key.write_text('dummy')
    config = sftpauth.render_config({'hp_panel_7': ['web', 'app'], 'hp_panel_9': [], 'hp_panel_10': ['ops']}, key)
    assert 'Port 2222\nListenAddress 127.0.0.1\n' in config
    assert 'AllowUsers hs_*\n' in config and 'Subsystem sftp internal-sftp\n' in config
    assert 'Match User hs_7_app,hs_7_web\n    ChrootDirectory /var/lib/hera-sftp/hp_panel_7\n' in config
    assert 'Match User hs_10_ops\n    ChrootDirectory /var/lib/hera-sftp/hp_panel_10\n' in config
    assert 'hp_panel_9' not in config
    assert 'ForceCommand internal-sftp' in config and 'AllowTcpForwarding no' in config
    rejected(sftpauth.render_config, {'hp_panel_7': ['../bad']}, key)
print('sftpauth OK')
