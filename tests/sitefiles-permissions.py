"""Test chmod restrictions only in a disposable site directory."""
import os
from pathlib import Path
import stat
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import sitefiles


def rejected(path, mode):
    try:
        sitefiles.files('file_chmod', {'path': path, 'mode': mode})
    except (ValueError, OSError):
        return
    raise AssertionError(f'permissions unexpectedly accepted {path!r}, {mode!r}')


with tempfile.TemporaryDirectory() as temp:
    os.chdir(temp)
    Path('www').mkdir(mode=0o700)
    Path('www/file.txt').write_text('example')
    Path('www/.env').write_text('secret')
    sitefiles.files('file_chmod', {'path': 'www/file.txt', 'mode': '0644'})
    assert stat.S_IMODE(Path('www/file.txt').stat().st_mode) == 0o644
    entries = sitefiles.files('list', {'path': 'www'})['entries']
    assert next(row for row in entries if row['name'] == 'file.txt')['mode'] == 0o644
    sitefiles.files('file_chmod', {'path': 'www', 'mode': '0750'})
    assert stat.S_IMODE(Path('www').stat().st_mode) == 0o750
    for mode in ('0700', '0755', '0770', '0775', '1777', '2770', '2775'):
        sitefiles.files('file_chmod', {'path': 'www', 'mode': mode})
        assert stat.S_IMODE(Path('www').stat().st_mode) == int(mode, 8)
    for mode in ('0600', '0640', '0644', '0660', '0664', '0700', '0750', '0755', '0770', '0775',
                 '2640', '2644', '2755'):
        sitefiles.files('file_chmod', {'path': 'www/file.txt', 'mode': mode})
        assert stat.S_IMODE(Path('www/file.txt').stat().st_mode) == int(mode, 8)
    rejected('www', '0644')
    rejected('www', '0777')
    rejected('www', '4777')
    rejected('www/file.txt', '0777')
    rejected('www/file.txt', '4755')
    rejected('www/file.txt', 644)
    rejected('../outside', '0644')
    rejected('', '0700')
    rejected('www/.env', '0644')
    Path('www/link').symlink_to('file.txt')
    rejected('www/link', '0600')
    Path('linkdir').symlink_to('www', target_is_directory=True)
    rejected('linkdir/file.txt', '0600')
    os.link('www/file.txt', 'www/hard')
    rejected('www/file.txt', '0600')
    assert stat.S_IMODE(Path('www/file.txt').stat().st_mode) == 0o2755
print('sitefiles permissions OK')
