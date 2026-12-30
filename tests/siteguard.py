"""Validate and store directory privacy and IP block rules."""
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import dirprotect
import ipblock


def rejected(fn, value):
    try:
        fn(value)
    except ValueError:
        return
    raise AssertionError(f'accepted invalid value: {value!r}')


# ---- IP rules ----
assert ipblock.validate(['203.0.113.7', '198.51.100.0/24', '2001:DB8::1', '2001:db8::/32']) == [
    '203.0.113.7/32', '198.51.100.0/24', '2001:db8::1/128', '2001:db8::/32']
for bad in [None, {}, '127.0.0.1', ['localhost'], ['127.0.0.1/'], ['127.0.0.1 80'],
            ['127.0.0.1%eth0'], ['127.0.0.1'], ['127.0.0.0/8'], ['::1'], [123], ['x' * 65],
            ['1.2.3.4', '1.2.3.4/32'], [f'10.0.0.{i}' for i in range(ipblock.MAX_RULES + 1)]]:
    rejected(ipblock.validate, bad)

with tempfile.TemporaryDirectory() as temp:
    ipblock.ROOT = Path(temp)
    ipblock.OWNER = os.geteuid()
    name = 'hp_panel_9'
    assert ipblock.load(name) == []
    rules = ['203.0.113.0/24', '2001:db8::/32']
    assert ipblock.save(name, rules) == rules and ipblock.load(name) == rules
    path = ipblock.path_for(name)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and path.stat().st_uid == os.geteuid()
    assert ipblock.save(name, []) == [] and not path.exists()
    ipblock.save(name, rules)
    path.chmod(0o644)
    rejected(ipblock.load, name)
    path.chmod(0o600)
    path.write_text('{"bad": true}')
    rejected(ipblock.load, name)
    path.unlink()
    target = Path(temp) / 'real.ips'
    target.write_text('["127.0.0.1"]')
    path.symlink_to(target)
    try:
        ipblock.load(name)
    except (ValueError, OSError):
        pass
    else:
        raise AssertionError('symlinked IP file was accepted')
    target.unlink()

# ---- directory protection ----
assert dirprotect.valid_path('/') and dirprotect.valid_path('/anggota')
assert dirprotect.valid_path('/a/b-c_d.e~f')
for bad in ['', 'anggota', '/', '/a/../b', '//a', '/a//b', '/a b', '/a;b', '/a/b/', '/x' * 101]:
    assert not dirprotect.valid_path(bad, allow_root=bad != '/'), bad
assert dirprotect.validate_paths(['/anggota/', ' / ', '/toko']) == ['/', '/anggota', '/toko']
for bad in [None, {}, ['/a', '/a'], ['/a', '/a/'], ['/../x'], ['/' + 'x' * 200],
            [f'/p{i}' for i in range(dirprotect.MAX_PATHS + 1)]]:
    rejected(dirprotect.validate_paths, bad)

hash_a = '$6$salt$' + 'a' * 86
hash_b = '$6$salt$' + 'b' * 86
previous = {'paths': ['/lama'], 'users': [{'name': 'alice', 'hash': hash_a}]}
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp) / 'etc'
    state = Path(temp) / 'state'
    root.mkdir()
    state.mkdir()
    dirprotect.ROOT = root
    dirprotect.OWNER = os.geteuid()
    dirprotect.stagingauth.ROOT = state

    def write_private(path, data, mode=0o640):
        path.write_text(data)
        path.chmod(mode)

    dirprotect.stagingauth.write_private = write_private
    name = 'hp_panel_9'
    assert dirprotect.load(name) == dirprotect.empty()
    config = dirprotect.build({'paths': ['/anggota'], 'users': [{'name': 'alice'}]}, previous)
    assert config == {'paths': ['/anggota'], 'users': [{'name': 'alice', 'hash': hash_a}]}
    fresh = dirprotect.build({'paths': ['/anggota'], 'users': [{'name': 'alice'}, {'name': 'budi', 'password': 'rahasia123'}]},
                             {'paths': [], 'users': [{'name': 'alice', 'hash': hash_a}]})
    assert fresh['users'][0]['hash'] == hash_a
    assert fresh['users'][1]['name'] == 'budi' and fresh['users'][1]['hash'].startswith('$6$')
    assert dirprotect.public(fresh) == {'paths': ['/anggota'], 'users': ['alice', 'budi']}

    # New users need a password; duplicate names, weak passwords and paths without users are rejected.
    for bad in [
        {'paths': ['/a'], 'users': [{'name': 'baru'}]},
        {'paths': ['/a'], 'users': [{'name': 'baru', 'password': ''}]},
        {'paths': ['/a'], 'users': [{'name': 'alice', 'password': 'pendek'}]},
        {'paths': ['/a'], 'users': [{'name': 'alice', 'password': 'baris\nbaru123'}]},
        {'paths': ['/a'], 'users': [{'name': 'alice'}, {'name': 'alice'}]},
        {'paths': ['/a'], 'users': [{'name': 'Alice', 'password': 'rahasia123'}]},
        {'paths': ['/a'], 'users': [{'name': 'alice', 'password': 'rahasia123', 'extra': 1}]},
        {'paths': ['/a'], 'users': []},
        {'paths': [], 'users': [], 'extra': 1},
        {'paths': ['/a'], 'users': [{'name': 'alice'}] * 2},
        {'paths': ['/a'], 'users': [{'name': f'u{i}', 'password': 'rahasia123'} for i in range(dirprotect.MAX_USERS + 1)]},
    ]:
        rejected(lambda payload: dirprotect.build(payload, previous), bad)

    saved = dirprotect.save(name, fresh)
    assert saved == fresh and dirprotect.load(name) == fresh
    config_path = dirprotect.path_for(name)
    assert stat.S_IMODE(config_path.stat().st_mode) == 0o600 and config_path.stat().st_uid == os.geteuid()
    assert json.loads(config_path.read_text()) == fresh and stat.S_IMODE(dirprotect.htpasswd(name).stat().st_mode) == 0o640
    assert dirprotect.htpasswd(name).read_text().splitlines() == [f"alice:{hash_a}", f"budi:{fresh['users'][1]['hash']}"]
    # Secrets are never part of the public payload or stored plaintext.
    assert 'rahasia123' not in config_path.read_text() and 'hash' not in json.dumps(dirprotect.public(fresh))
    dirprotect.save(name, dirprotect.empty())
    assert not config_path.exists() and not dirprotect.htpasswd(name).exists()
    dirprotect.save(name, fresh)
    config_path.chmod(0o644)
    rejected(dirprotect.load, name)
    config_path.chmod(0o600)
    config_path.write_text('{"paths": [], "users": [{"name": "x", "hash": "plain"}]}')
    rejected(dirprotect.load, name)
    config_path.unlink()
    target = Path(temp) / 'real.protect'
    target.write_text(json.dumps(fresh))
    config_path.symlink_to(target)
    try:
        dirprotect.load(name)
    except (ValueError, OSError):
        pass
    else:
        raise AssertionError('symlinked protect file was accepted')
    target.unlink()

print('siteguard OK')
