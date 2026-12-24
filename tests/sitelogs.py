"""Bounded site log tails, path validation and cleanup."""
import gzip
import os
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import sitelogs


def rejected(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise AssertionError(f'accepted invalid args: {args!r}')


site = {'linux_user': 'hp_panel_7', 'volume': '/srv/hera/sites/hp_panel_7'}
for bad_site, kind in [({}, 'access'), ({'linux_user': '../x'}, 'access'), ({'linux_user': 'hp_panel_0'}, 'access'),
                       ({'linux_user': 'hp_panel_7', 'volume': '/srv/hera/sites/other'}, 'php'),
                       ({'linux_user': 'hp_panel_7'}, 'php'), (site, 'other'), (site, None)]:
    rejected(sitelogs.path_for, bad_site, kind)
assert sitelogs.path_for(site, 'access') == sitelogs.ROOT / 'hp_panel_7.access.log'
assert sitelogs.path_for(site, 'error') == sitelogs.ROOT / 'hp_panel_7.error.log'
assert sitelogs.path_for(site, 'php') == Path('/srv/hera/sites/hp_panel_7/php-errors.log')

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp) / 'logs'
    root.mkdir()
    volume = Path(tmp) / 'sites' / 'hp_panel_7'
    volume.mkdir(parents=True)
    sitelogs.ROOT = root
    sitelogs.SITES = volume.parent
    local = {'linux_user': 'hp_panel_7', 'volume': str(volume)}
    # Missing files are empty, not errors.
    assert sitelogs.read(local, 'access') == dict(kind='access', text='', size=0, truncated=False,
                                                 summary=dict(requests=0, bytes=0, errors=0, truncated=False))
    access = sitelogs.path_for(local, 'access')
    access.write_text('baris satu\nbaris dua\n')
    result = sitelogs.read(local, 'access')
    assert result['text'] == 'baris satu\nbaris dua\n' and result['size'] == len('baris satu\nbaris dua\n') and result['truncated'] is False
    # Access summaries include the current log and rotated plain/gzip archives, with error and byte counts.
    access.write_text(
        '127.0.0.1 - - [24/Dec/2026:10:00:00 +0700] "GET / HTTP/1.1" 200 100 "-" "ua"\n'
        '127.0.0.1 - - [24/Dec/2026:10:00:01 +0700] "GET /missing HTTP/1.1" 404 12 "-" "ua"\n'
        '127.0.0.1 - - [24/Dec/2026:10:00:02 +0700] "GET /q?x="1" HTTP/1.1" 500 7 "-" "ua"\n'
        'malformed line\n')
    (root / 'hp_panel_7.access.log.1').write_text(
        '127.0.0.1 - - [23/Dec/2026:10:00:00 +0700] "POST /save HTTP/1.1" 302 0 "-" "ua"\n')
    with gzip.open(root / 'hp_panel_7.access.log.2.gz', 'wt') as archive:
        archive.write('127.0.0.1 - - [22/Dec/2026:10:00:00 +0700] "GET /old HTTP/1.1" 200 50 "-" "ua"\n')
    (root / 'hp_panel_7.access.log.99').write_text('ignored beyond summary window\n')
    summary = sitelogs.read(local, 'access')['summary']
    assert summary == dict(requests=5, bytes=169, errors=2, truncated=False), summary
    assert sitelogs.summary('hp_panel_7') == summary
    # Rotated files outside the access name pattern are ignored.
    (root / 'hp_panel_7.access.log.bak').write_text('ignored\n')
    assert sitelogs.summary('hp_panel_7') == summary
    # Summary reads are bounded; an oversized count is marked truncated.
    import unittest.mock
    with unittest.mock.patch.object(sitelogs, 'SUMMARY_LINES', 2):
        limited = sitelogs.summary('hp_panel_7')
        assert limited['truncated'] is True and limited['requests'] == 2, limited
    (volume / 'php-errors.log').write_text('PHP Fatal error: uji\n')
    assert sitelogs.read(local, 'php')['text'] == 'PHP Fatal error: uji\n'
    error = sitelogs.path_for(local, 'error')
    error.write_text('nginix error\n' * 100)
    result = sitelogs.read(local, 'error')
    assert result['truncated'] is False and result['size'] == len('nginix error\n' * 100)
    # Tails keep only the newest bytes and drop a partial first line.
    big = 'awal-baris\n' + ('isi-log-panjang\n' * 10000)
    access.write_text(big)
    result = sitelogs.read(local, 'access')
    assert result['truncated'] is True and result['size'] == len(big.encode())
    assert len(result['text'].encode()) <= sitelogs.MAX_BYTES
    assert result['text'].endswith('isi-log-panjang\n') and 'awal-baris' not in result['text']
    assert result['text'].startswith('isi-log-panjang\n')
    # Files that are not regular files are rejected; symlinks are never followed.
    other = Path(tmp) / 'other.log'
    other.write_text('rahasia\n')
    error.unlink()
    error.symlink_to(other)
    rejected(sitelogs.read, local, 'error')
    error.unlink()
    error.mkdir()
    rejected(sitelogs.read, local, 'error')
    error.rmdir()
    try:
        access.unlink()
        access.symlink_to(other)
        rejected(sitelogs.read, local, 'access')
    finally:
        access.unlink(missing_ok=True)
    # Remove only this site's logs, including rotated archives, never a longer site id.
    access.write_text('a')
    error.write_text('b')
    (root / 'hp_panel_7.access.log.1').write_text('lama')
    (root / 'hp_panel_7.error.log.2.gz').write_text('lama')
    (root / 'hp_panel_70.access.log').write_text('milik lain')
    sitelogs.remove('hp_panel_7')
    assert sorted(p.name for p in root.iterdir()) == ['hp_panel_70.access.log']
    rejected(sitelogs.remove, 'hp_panel_0')
    rejected(sitelogs.remove, '../x')

print('sitelogs OK')
