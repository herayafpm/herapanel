"""Per-site subdomain aliases: validation, root-only state and cleanup."""
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import aliases

aliases.OWNER = os.geteuid()


def rejected(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise AssertionError(f'accepted invalid arguments: {args!r}')


domain = 'example.test'
assert aliases.validate(domain, ['www.example.test', 'blog.example.test']) == ['blog.example.test', 'www.example.test']
assert aliases.validate(domain, ['a-b.example.test']) == ['a-b.example.test']
for bad in [['example.test'], ['www.other.test'], ['WWW.example.test'], ['bad_host.example.test'],
            ['-bad.example.test'], ['a..example.test'], ['www.example.test', 'www.example.test'],
            ['x' * 250 + '.example.test'], ['www.example.test'] * 11, 'www.example.test', [None]]:
    rejected(aliases.validate, domain, bad)
for bad_domain in ['', 'Example.test', '../x', None]:
    rejected(aliases.validate, bad_domain, [])
for bad_name in ['hp_panel_0', '../x', None]:
    rejected(aliases.path_for, bad_name)

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    aliases.ROOT = root
    name = 'hp_panel_7'
    assert aliases.load(name, domain) == []
    assert aliases.save(name, domain, ['WWW.example.test'.lower()]) == ['www.example.test']
    path = aliases.path_for(name)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and path.stat().st_uid == os.geteuid()
    assert aliases.load(name, domain) == ['www.example.test']
    assert aliases.save(name, domain, []) == [] and not path.exists()
    path.write_text(json.dumps(['www.other.test']))
    rejected(aliases.load, name, domain)
    path.write_text(json.dumps(['www.example.test', 'www.example.test']))
    rejected(aliases.load, name, domain)
    path.write_text('[' * 70000)
    rejected(aliases.load, name, domain)
    path.write_text(json.dumps(['www.example.test']))
    path.chmod(0o644)
    rejected(aliases.load, name, domain)
    path.chmod(0o600)
    other = root / 'other.json'
    other.write_text(json.dumps(['www.example.test']))
    path.unlink()
    path.symlink_to(other)
    rejected(aliases.load, name, domain)
    path.unlink()
    aliases.save(name, domain, ['www.example.test'])
    aliases.remove(name)
    assert not path.exists()
print('aliases OK')
