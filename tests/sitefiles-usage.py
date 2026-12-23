"""Bounded disk usage scans against disposable files only."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import sitefiles


def rejected(path):
    try:
        sitefiles.files('disk_usage', {'path': path})
    except (ValueError, OSError):
        return
    raise AssertionError(f'unsafe path accepted: {path!r}')


with tempfile.TemporaryDirectory() as temp:
    os.chdir(temp)
    Path('www/sub').mkdir(parents=True)
    Path('www/sub/file').write_bytes(b'x' * 8192)
    Path('www/.env').write_text('hidden')
    Path('www/link').symlink_to('sub', target_is_directory=True)
    Path('.hera-trash').mkdir(mode=0o700)
    Path('.hera-trash/private').write_text('hidden')
    Path('shared').write_bytes(b'y' * 4096)
    os.link('shared', 'z-hard')
    with Path('sparse').open('wb') as file:
        file.truncate(8 * 1024 * 1024)
    result = sitefiles.files('disk_usage', {'path': ''})
    rows = {row['name']: row for row in result['entries']}
    assert set(rows) == {'www', 'shared', 'z-hard', 'sparse'}
    assert rows['www']['folder'] and not rows['shared']['folder']
    assert rows['shared']['bytes'] + rows['z-hard']['bytes'] == Path('shared').stat().st_blocks * 512
    assert rows['sparse']['bytes'] == Path('sparse').stat().st_blocks * 512
    expected = Path('www').stat().st_blocks * 512 + Path('www/sub').stat().st_blocks * 512 + Path('www/sub/file').stat().st_blocks * 512
    assert rows['www']['bytes'] == expected
    assert result['bytes'] == sum(row['bytes'] for row in result['entries'])
    assert result['skipped'] >= 3 and not result['truncated']
    nested = sitefiles.files('disk_usage', {'path': 'www/sub'})
    assert [row['name'] for row in nested['entries']] == ['file']
    rejected('../outside')
    rejected('.hera-trash')
    rejected('www/link')
    rejected('www/sub/file')
    with patch.object(sitefiles, 'USAGE_ENTRY_LIMIT', 2):
        limited = sitefiles.files('disk_usage', {'path': ''})
        assert limited['truncated'] and limited['scanned'] <= 2
    with patch.object(sitefiles, 'USAGE_ROOT_LIMIT', 1):
        assert sitefiles.files('disk_usage', {'path': ''})['truncated']
    with patch.object(sitefiles, 'USAGE_SECONDS', 0):
        assert sitefiles.files('disk_usage', {'path': ''})['truncated']
    with patch.object(sitefiles, 'USAGE_DEPTH_LIMIT', 0):
        assert sitefiles.files('disk_usage', {'path': 'www'})['skipped'] > 0
    if os.geteuid() != 0:
        Path('locked').mkdir()
        Path('locked').chmod(0)
        try:
            locked = sitefiles.files('disk_usage', {'path': ''})
            assert locked['skipped'] > result['skipped']
            assert all(row['name'] != 'locked' for row in locked['entries'])
        finally:
            Path('locked').chmod(0o700)
print('sitefiles usage OK')
