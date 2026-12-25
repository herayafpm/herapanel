"""Validate per-site fallback routing and its private storage."""
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import routing


def rejected(value):
    try:
        routing.validate(value)
    except ValueError:
        return
    raise AssertionError(f'accepted invalid fallback: {value!r}')


for value in ('index.php', '404', 'public/index.php', 'app-main.php', 'a/b/c.php'):
    assert routing.validate(value) == value
for value in (None, 1, [], {}, '', 'index.html', '404/', '/index.php', '../index.php',
              'a/../index.php', 'a//index.php', 'a/./index.php', '.env.php', 'a/.hidden.php',
              'index.php?x=1', 'index.php#x', 'a\\index.php', 'index.php\n', 'x' * 201):
    rejected(value)

with tempfile.TemporaryDirectory() as temp:
    routing.ROOT = Path(temp)
    routing.OWNER = os.geteuid()
    name = 'hp_panel_1'
    assert routing.load(name) == 'index.php'
    assert routing.save(name, 'public/index.php') == 'public/index.php'
    path = routing.path_for(name)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and path.stat().st_uid == os.geteuid()
    assert routing.load(name) == 'public/index.php'
    assert json.loads(path.read_text()) == {'fallback': 'public/index.php'}
    assert routing.save(name, '404') == '404' and routing.load(name) == '404'
    assert routing.save(name, 'index.php') == 'index.php' and not path.exists()
    routing.save(name, '404')
    path.chmod(0o644)
    try:
        routing.load(name)
    except ValueError:
        pass
    else:
        raise AssertionError('world-readable routing file was accepted')
    for name in ('../x', 'hp_panel_0', None, ''):
        try:
            routing.load(name)
        except ValueError:
            pass
        else:
            raise AssertionError(f'accepted site name {name!r}')
print('routing OK')
