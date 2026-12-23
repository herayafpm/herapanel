"""Directory metadata is returned for visible entries in a disposable volume."""
import os
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import sitefiles

with tempfile.TemporaryDirectory() as temp:
    os.chdir(temp)
    Path('www').mkdir()
    Path('www/a.txt').write_text('example')
    Path('www/.env').write_text('private')
    Path('www/.htaccess').write_text('visible')
    Path('www/link').symlink_to('a.txt')
    os.utime('www/a.txt', (1600000000, 1600000000))
    result = sitefiles.files('list', {'path': 'www'})
    assert {item['name'] for item in result['entries']} == {'.htaccess', 'a.txt'}
    entry = next(item for item in result['entries'] if item['name'] == 'a.txt')
    assert entry['name'] == 'a.txt' and entry['size'] == 7 and not entry['folder']
    assert entry['modified'] == 1600000000000
    assert 'mode' in entry and result['free'] >= 0
print('sitefiles list OK')
