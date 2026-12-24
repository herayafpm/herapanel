"""Monthly bandwidth history: bounded parsing, high-water merge, retention and state safety."""
import gzip
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import bwhistory
import sitelogs

bwhistory.OWNER = os.geteuid()
sitelogs.OWNER = os.geteuid()


def rejected(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise AssertionError(f'accepted invalid arguments: {args!r}')


def line(day, month, year, path, status, size):
    return f'127.0.0.1 - - [{day}/{month}/{year}:10:00:00 +0700] "GET {path} HTTP/1.1" {status} {size} "-" "ua"\n'


for value in ['hp_panel_0', '../x', 'hp_panel_7\n', None]:
    rejected(bwhistory.path_for, value)
rejected(bwhistory.validate, {'2026-13': {'requests': 1, 'bytes': 1, 'errors': 0}})
rejected(bwhistory.validate, {'2026-12': {'requests': True, 'bytes': 1, 'errors': 0}})
rejected(bwhistory.validate, {'2026-12': {'requests': -1, 'bytes': 1, 'errors': 0}})
rejected(bwhistory.validate, {'2026-12': {'requests': 1, 'bytes': 1}})

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    logs = root / 'logs'
    state = root / 'state'
    logs.mkdir()
    sitelogs.ROOT = logs
    bwhistory.ROOT = state
    name = 'hp_panel_7'
    assert bwhistory.load(name) == {} and bwhistory.history(name) == []
    bwhistory.record(name)
    assert not bwhistory.path_for(name).exists()
    access = logs / (name + '.access.log')
    access.write_text(
        line(24, 'Dec', 2026, '/', 200, 100) + line(23, 'Dec', 2026, '/missing', 404, 12)
        + line(30, 'Nov', 2026, '/save', 302, 0) + 'malformed line\n')
    (logs / (name + '.access.log.1')).write_text(line(31, 'Oct', 2026, '/old', 200, 50))
    with gzip.open(logs / (name + '.access.log.2.gz'), 'wt') as archive:
        archive.write(line(15, 'Sep', 2026, '/gz', 500, 7))
    scanned, truncated = sitelogs.monthly(name)
    assert not truncated and scanned == {
        '2026-09': {'requests': 1, 'bytes': 7, 'errors': 1},
        '2026-10': {'requests': 1, 'bytes': 50, 'errors': 0},
        '2026-11': {'requests': 1, 'bytes': 0, 'errors': 0},
        '2026-12': {'requests': 2, 'bytes': 112, 'errors': 1},
    }, scanned
    history = bwhistory.record(name)
    assert [item['month'] for item in history] == ['2026-09', '2026-10', '2026-11', '2026-12']
    assert history[-1] == {'month': '2026-12', 'requests': 2, 'bytes': 112, 'errors': 1}
    path = bwhistory.path_for(name)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and path.stat().st_uid == os.geteuid()
    assert json.loads(path.read_text()) == {'months': {item['month']: {k: item[k] for k in bwhistory.FIELDS} for item in history}}
    # More requests raise the month totals.
    with access.open('a') as out:
        out.write(line(24, 'Dec', 2026, '/more', 200, 50))
    history = bwhistory.record(name)
    assert history[-1] == {'month': '2026-12', 'requests': 3, 'bytes': 162, 'errors': 1}
    # Rotated-away or truncated logs never shrink stored high-water totals.
    access.write_text(line(24, 'Dec', 2026, '/tiny', 200, 1))
    history = bwhistory.record(name)
    assert history[-1] == {'month': '2026-12', 'requests': 3, 'bytes': 162, 'errors': 1}
    assert {item['month'] for item in history} == {'2026-09', '2026-10', '2026-11', '2026-12'}
    bwhistory.write(name, {f'2024-{month:02d}': {'requests': 1, 'bytes': 1, 'errors': 0} for month in range(1, 13)}
                    | {f'2025-{month:02d}': {'requests': 1, 'bytes': 1, 'errors': 0} for month in range(1, 13)})
    kept = bwhistory.history(name, limit=30)
    assert len(kept) == bwhistory.MAX_MONTHS and kept[0]['month'] == '2024-07' and kept[-1]['month'] == '2025-12'
    # State rejection: modes, symlinks, malformed JSON and oversized files.
    path.chmod(0o644)
    rejected(bwhistory.load, name)
    path.chmod(0o600)
    path.write_text(json.dumps({'months': {'2026-12': {'requests': 1, 'bytes': 1, 'errors': 0}}, 'extra': 1}))
    rejected(bwhistory.load, name)
    path.write_text(json.dumps({'months': {'2026-13': {'requests': 1, 'bytes': 1, 'errors': 0}}}))
    rejected(bwhistory.load, name)
    path.write_text('x' * (bwhistory.MAX_JSON + 1))
    rejected(bwhistory.load, name)
    other = root / 'other.json'
    other.write_text(json.dumps({'months': {}}))
    path.unlink()
    path.symlink_to(other)
    rejected(bwhistory.load, name)
    path.unlink()
    assert bwhistory.write(name, {}) == {} and not path.exists()
print('bwhistory OK')
