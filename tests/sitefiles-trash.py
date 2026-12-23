"""Exercise trash operations only in disposable site directories."""
import json
import errno
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import sitefiles


def rejected(kind, args):
    try:
        sitefiles.files(kind, args)
    except (ValueError, OSError):
        return
    raise AssertionError(f'{kind} unexpectedly accepted {args}')


with tempfile.TemporaryDirectory() as temp:
    os.chdir(temp)
    Path('www').mkdir()
    source = Path('www/example.txt')
    source.write_text('hello')
    assert sitefiles.files('trash_list', {}) == {'entries': []}
    with patch.object(sitefiles.os, 'listdir', return_value=['x'] * 3999):
        rejected('file_trash', {'path': str(source)})
    assert source.read_text() == 'hello'
    sitefiles.files('file_trash', {'path': str(source)})
    assert not source.exists()
    entries = sitefiles.files('trash_list', {})['entries']
    assert len(entries) == 1 and entries[0]['path'] == str(source) and entries[0]['size'] == 5
    token = entries[0]['id']
    assert all(item['name'] != '.hera-trash' for item in sitefiles.files('list', {'path': ''})['entries'])
    rejected('read', {'path': f'.hera-trash/{token}.data'})
    source.write_text('new')
    rejected('trash_restore', {'id': token})
    assert source.read_text() == 'new' and len(sitefiles.files('trash_list', {})['entries']) == 1
    source.unlink()
    sitefiles.files('trash_restore', {'id': token})
    assert source.read_text() == 'hello' and sitefiles.files('trash_list', {}) == {'entries': []}
    # If directory synchronization fails after the rename, keep metadata so the item remains recoverable.
    sync = os.fsync
    sync_calls = [0]
    def failed_sync(fd):
        sync_calls[0] += 1
        if sync_calls[0] == 3:
            raise OSError(errno.EIO, 'simulated sync failure')
        return sync(fd)
    with patch.object(sitefiles.os, 'fsync', side_effect=failed_sync):
        rejected('file_trash', {'path': str(source)})
    entry = sitefiles.files('trash_list', {})['entries'][0]
    assert entry['path'] == str(source) and not source.exists()
    sitefiles.files('trash_restore', {'id': entry['id']})
    assert source.read_text() == 'hello'
    unicode_path = Path('www') / ('é' * 70 + '.txt')
    unicode_path.write_text('unicode')
    sitefiles.files('file_trash', {'path': str(unicode_path)})
    unicode_entry = sitefiles.files('trash_list', {})['entries'][0]
    assert unicode_entry['path'] == str(unicode_path)
    sitefiles.files('trash_restore', {'id': unicode_entry['id']})
    assert unicode_path.read_text() == 'unicode'
    sitefiles.files('file_trash', {'path': str(source)})
    token = sitefiles.files('trash_list', {})['entries'][0]['id']
    with tempfile.TemporaryDirectory() as separate_site:
        os.chdir(separate_site)
        rejected('trash_restore', {'id': token})
        os.chdir(temp)
    sitefiles.files('trash_delete', {'id': token})
    assert sitefiles.files('trash_list', {}) == {'entries': []} and not source.exists()
    rejected('trash_restore', {'id': '../www/example.txt'})
    rejected('file_trash', {'path': '.hera-trash'})
    Path('www/target').write_text('kept')
    folder = Path('www/project')
    (folder / 'nested').mkdir(parents=True)
    (folder / 'nested' / 'site.txt').write_text('site')
    (folder / '.env').write_text('private')
    (folder / 'link').symlink_to('../target')
    sitefiles.files('file_trash', {'path': str(folder)})
    item = sitefiles.files('trash_list', {})['entries'][0]
    assert item['path'] == str(folder) and item['folder'] and not item['empty']
    folder.mkdir()
    rejected('trash_restore', {'id': item['id']})
    folder.rmdir()
    sitefiles.files('trash_restore', {'id': item['id']})
    assert (folder / 'nested' / 'site.txt').read_text() == 'site'
    assert (folder / '.env').read_text() == 'private' and (folder / 'link').is_symlink()
    # A non-empty folder can be permanently deleted from trash without following its symlinks.
    sitefiles.files('file_trash', {'path': str(folder)})
    item = sitefiles.files('trash_list', {})['entries'][0]
    sitefiles.files('trash_delete', {'id': item['id']})
    assert not folder.exists() and not sitefiles.files('trash_list', {})['entries']
    assert Path('www/target').read_text() == 'kept'
    Path('www/empty').mkdir()
    sitefiles.files('file_trash', {'path': 'www/empty'})
    item = sitefiles.files('trash_list', {})['entries'][0]
    assert item['folder'] and item['empty']
    sitefiles.files('trash_delete', {'id': item['id']})
    assert not Path('www/empty').exists() and not sitefiles.files('trash_list', {})['entries']
    Path('www/target').write_text('kept')
    Path('www/link').symlink_to('target')
    rejected('file_trash', {'path': 'www/link'})
    os.link('www/target', 'www/hard')
    rejected('file_trash', {'path': 'www/target'})
    assert Path('www/target').read_text() == 'kept'
    os.unlink('www/hard')
    # Forged metadata cannot restore outside the site or access protected paths.
    token = 'a' * 32
    Path('.hera-trash', token + '.data').write_text('data')
    Path('.hera-trash', token + '.json').write_text(json.dumps({'path': '../outside', 'deleted': 1}))
    rejected('trash_restore', {'id': token})
    assert Path('.hera-trash', token + '.data').read_text() == 'data'
    assert sitefiles.files('trash_list', {}) == {'entries': []}
    # A private directory cannot be redirected to another location by a symlink.
    os.chdir(Path(temp).parent)
    with tempfile.TemporaryDirectory() as other:
        os.chdir(other)
        Path('.hera-trash').symlink_to(temp, target_is_directory=True)
        rejected('trash_list', {})
print('sitefiles trash OK')
