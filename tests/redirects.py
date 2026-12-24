"""Validate exact-path redirect rules and their private storage."""
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import redirects


def rejected(rules):
    try:
        redirects.validate(rules)
    except ValueError:
        return
    raise AssertionError(f'accepted invalid rules: {rules!r}')


valid = [
    {'from': '/promo', 'to': '/baru', 'status': 301},
    {'from': '/old/', 'to': 'https://example.org/new?x=1', 'status': 302},
    {'from': '/docs/a', 'to': '/dokumen', 'status': 301},
    {'from': '/lama/*', 'to': '/baru', 'status': 302},
    {'from': '/arsip/*', 'to': 'https://example.org/base/', 'status': 301},
]
normalized = redirects.validate(valid)
assert normalized[0] == valid[0] and normalized[1]['from'] == '/old' and normalized[2] == valid[2]
assert normalized[3] == {'from': '/lama/*', 'to': '/baru', 'status': 302}
assert normalized[4] == {'from': '/arsip/*', 'to': 'https://example.org/base/', 'status': 301}
for prefix_bad in ['/*', '/a//*', '/../*', '/a/*/b', '/a/*?x']:
    try:
        redirects.validate([{'from': prefix_bad, 'to': '/baru', 'status': 301}])
    except ValueError:
        pass
    else:
        raise AssertionError(f'accepted invalid prefix source: {prefix_bad}')
for prefix_target in ['/baru?x=1', '/baru#isi', 'javascript:x', '//evil.test/x', 'https://user:pw@example.org/']:
    try:
        redirects.validate([{'from': '/lama/*', 'to': prefix_target, 'status': 301}])
    except ValueError:
        pass
    else:
        raise AssertionError(f'accepted invalid prefix target: {prefix_target}')
for bad in [
    None, {}, 'rules',
    [{'from': '/', 'to': '/new', 'status': 301}],
    [{'from': '/old', 'to': '/new', 'status': 200}],
    [{'from': '/old', 'to': '/new', 'status': '301'}],
    [{'from': 'old', 'to': '/new', 'status': 301}],
    [{'from': '/../../etc', 'to': '/new', 'status': 301}],
    [{'from': '/a//b', 'to': '/new', 'status': 301}],
    [{'from': '/old', 'to': 'javascript:alert(1)', 'status': 301}],
    [{'from': '/old', 'to': 'ftp://example.org/x', 'status': 301}],
    [{'from': '/old', 'to': 'https://user:pass@example.org', 'status': 301}],
    [{'from': '/old', 'to': '//example.org/x', 'status': 301}],
    [{'from': '/old', 'to': '/new;return', 'status': 301}],
    [{'from': '/old', 'to': '/new$x', 'status': 301}],
    [{'from': '/old', 'to': '/a b', 'status': 301}],
    [{'from': '/old', 'to': '/new', 'status': 301}, {'from': '/old/', 'to': '/other', 'status': 302}],
    [{'from': '/old', 'to': '/new', 'status': 301, 'extra': 1}],
    [{'from': '/x' * 101, 'to': '/new', 'status': 301}],
    [{'from': '/old', 'to': 'https://example.org/' + 'x' * 500, 'status': 301}],
    [{'from': f'/p{i}', 'to': '/new', 'status': 301} for i in range(redirects.MAX_RULES + 1)],
]:
    rejected(bad)

with tempfile.TemporaryDirectory() as temp:
    redirects.ROOT = Path(temp)
    redirects.OWNER = os.geteuid()
    name = 'hp_panel_1'
    assert redirects.load(name) == []
    assert redirects.save(name, valid) == normalized
    path = redirects.path_for(name)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and path.stat().st_uid == os.geteuid()
    assert redirects.load(name) == normalized
    assert json.loads(path.read_text()) == normalized
    rejected_path = redirects.save(name, [])
    assert rejected_path == [] and not path.exists()
    assert redirects.load(name) == []
    redirects.save(name, valid)
    path.chmod(0o644)
    try:
        redirects.load(name)
    except ValueError:
        pass
    else:
        raise AssertionError('world-readable redirect file was accepted')
    path.chmod(0o600)
    path.write_text('{"bad": true}')
    try:
        redirects.load(name)
    except ValueError:
        pass
    else:
        raise AssertionError('invalid redirect JSON was accepted')
    path.unlink()
    target = Path(temp) / 'real.redirects'
    target.write_text(json.dumps(normalized))
    path.symlink_to(target)
    try:
        redirects.load(name)
    except (ValueError, OSError):
        pass
    else:
        raise AssertionError('symlinked redirect file was accepted')
print('redirects OK')
