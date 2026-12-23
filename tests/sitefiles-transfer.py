"""File copy/move tests with only disposable directories and no agent or live volume."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import sitefiles


def rejects(kind, source, target):
    try:
        sitefiles.files(kind, {'path': source, 'target': target})
    except (ValueError, OSError):
        return
    raise AssertionError(f'{kind} accepted {source!r} -> {target!r}')


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    os.chdir(root)
    Path('one').mkdir()
    Path('two').mkdir()
    Path('one/source.txt').write_text('content')
    assert sitefiles.files('file_copy', {'path': 'one/source.txt', 'target': 'two/copy.txt'}) == {}
    assert Path('one/source.txt').read_text() == Path('two/copy.txt').read_text() == 'content'
    rejects('file_copy', 'one/source.txt', 'two/copy.txt')
    rejects('file_move', 'one/source.txt', 'two/copy.txt')
    assert Path('one/source.txt').read_text() == Path('two/copy.txt').read_text() == 'content'
    assert sitefiles.files('file_move', {'path': 'one/source.txt', 'target': 'two/moved.txt'}) == {}
    assert not Path('one/source.txt').exists() and Path('two/moved.txt').read_text() == 'content'
    rejects('file_copy', 'two/moved.txt', '../escape')
    rejects('file_move', 'two/moved.txt', '.env')
    rejects('file_copy', 'two/moved.txt', 'two/moved.txt')
    assert sitefiles.files('file_copy', {'path': 'two', 'target': 'one/folder'}) == {}
    assert Path('one/folder/moved.txt').read_text() == 'content'
    assert (Path('one/folder').stat().st_mode & 0o777) == 0o700
    assert (Path('one/folder/moved.txt').stat().st_mode & 0o777) == 0o600
    rejects('file_copy', 'two', 'one/folder')
    rejects('file_copy', 'two', 'two/inside')
    Path('nested/sub').mkdir(parents=True)
    Path('nested/sub/content.txt').write_text('nested content')
    Path('nested/.env').write_text('private')
    Path('nested/link').symlink_to('../one', target_is_directory=True)
    rejects('file_move', 'nested', 'nested/sub/inside')
    rejects('file_move', 'nested', 'two')
    rejects('file_move', '.', 'other')
    assert Path('nested/sub/content.txt').read_text() == 'nested content'
    assert sitefiles.files('file_move', {'path': 'nested', 'target': 'two/renamed'}) == {}
    assert not Path('nested').exists()
    assert Path('two/renamed/sub/content.txt').read_text() == 'nested content'
    assert Path('two/renamed/.env').read_text() == 'private'
    assert Path('two/renamed/link').is_symlink()
    rejects('file_copy', 'two/renamed', 'one/protected')
    assert not Path('one/protected').exists()
    rejects('file_move', 'two/renamed/link', 'one/link')
    rejects('file_move', 'two/renamed', 'two/renamed/sub/inside')
    Path('.hera-trash').mkdir(mode=0o700)
    rejects('file_move', '.hera-trash', 'one/trash')
    Path('link').symlink_to('two', target_is_directory=True)
    Path('source-link').symlink_to('two/moved.txt')
    rejects('file_copy', 'link/moved.txt', 'one/copy')
    rejects('file_copy', 'source-link', 'one/copy')
    rejects('file_move', 'two/moved.txt', 'link/escape')
    os.link('two/moved.txt', 'two/hardlink')
    rejects('file_copy', 'two/moved.txt', 'one/copy')
    rejects('file_move', 'two/moved.txt', 'one/move')
    Path('two/hardlink').unlink()
    Path('tree/sub').mkdir(parents=True)
    Path('tree/sub/file').write_text('nested')
    with patch.object(sitefiles, 'COPY_DEPTH_LIMIT', 0):
        rejects('file_copy', 'tree', 'one/too-deep')
    with patch.object(sitefiles, 'COPY_ENTRY_LIMIT', 1):
        rejects('file_copy', 'tree', 'one/too-many')
    assert not Path('one/too-deep').exists() and not Path('one/too-many').exists()
    assert sitefiles.files('file_copy', {'path': 'tree', 'target': 'one/tree'}) == {}
    assert Path('one/tree/sub/file').read_text() == 'nested'
    Path('tree/sub/link').symlink_to('file')
    rejects('file_copy', 'tree', 'one/with-link')
    assert not Path('one/with-link').exists()
    Path('tree/sub/link').unlink()
    os.link('tree/sub/file', 'tree/sub/hard')
    rejects('file_copy', 'tree', 'one/with-hardlink')
    Path('tree/sub/hard').unlink()
    os.mkfifo('tree/sub/pipe')
    rejects('file_copy', 'tree', 'one/with-pipe')
    Path('tree/sub/pipe').unlink()
    Path('tree/sub/.env').write_text('private')
    rejects('file_copy', 'tree', 'one/with-protected')
    Path('tree/sub/.env').unlink()
    if os.geteuid() != 0:
        blocked = Path('tree/sub/noaccess')
        blocked.write_text('blocked')
        blocked.chmod(0)
        try:
            rejects('file_copy', 'tree', 'one/without-access')
        finally:
            blocked.chmod(0o600)
            blocked.unlink()
    with Path('tree/sub/too-large').open('wb') as stream:
        stream.truncate(sitefiles.COPY_LIMIT + 1)
    rejects('file_copy', 'tree', 'one/with-large')
    Path('tree/sub/too-large').unlink()
    assert not any(Path('one', name).exists() for name in ('with-pipe', 'with-protected', 'with-large', 'without-access'))
    original_copy_tree = sitefiles.copy_tree
    def invisible_tree(*args, **kwargs):
        assert not Path('one/atomic').exists()
        return original_copy_tree(*args, **kwargs)
    with patch.object(sitefiles, 'copy_tree', side_effect=invisible_tree):
        assert sitefiles.files('file_copy', {'path': 'tree', 'target': 'one/atomic'}) == {}
    assert Path('one/atomic/sub/file').read_text() == 'nested'
    # Inspect the target for the root call; recursive calls use a longer target path.
    def collision(*args, **kwargs):
        result = original_copy_tree(*args, **kwargs)
        if str(args[2]) == 'one/collision':
            Path('one/collision').mkdir()
            Path('one/collision/keep').write_text('keep')
        return result
    with patch.object(sitefiles, 'copy_tree', side_effect=collision):
        rejects('file_copy', 'tree', 'one/collision')
    assert Path('one/collision/keep').read_text() == 'keep'
    with patch.object(sitefiles.os, 'fsync', side_effect=OSError('simulated sync failure')):
        rejects('file_copy', 'tree', 'one/failure')
    assert not Path('one/failure').exists()
    Path('shallow').mkdir()
    Path('shallow/file').write_text('source')
    def changing_tree(*args, **kwargs):
        result = original_copy_tree(*args, **kwargs)
        Path('shallow/new').write_text('changed')
        return result
    with patch.object(sitefiles, 'copy_tree', side_effect=changing_tree):
        rejects('file_copy', 'shallow', 'one/changed-tree')
    assert not Path('one/changed-tree').exists()
    Path('replace').mkdir()
    Path('replace/item').write_text('original')
    def replaced_tree(*args, **kwargs):
        result = original_copy_tree(*args, **kwargs)
        Path('replace').rename('replace-old')
        Path('replace').mkdir()
        Path('replace/item').write_text('replacement')
        return result
    with patch.object(sitefiles, 'copy_tree', side_effect=replaced_tree):
        rejects('file_copy', 'replace', 'one/replaced-tree')
    assert not Path('one/replaced-tree').exists()
    assert Path('replace-old/item').read_text() == 'original'
    assert Path('replace/item').read_text() == 'replacement'
    source = Path('two/moved.txt')
    original_fstat = os.fstat
    count = [0]
    def changing(fd):
        count[0] += 1
        if count[0] == 2:
            source.write_text('changed during copy')
        return original_fstat(fd)
    with patch.object(sitefiles.os, 'fstat', side_effect=changing):
        rejects('file_copy', 'two/moved.txt', 'one/changed')
    assert not Path('one/changed').exists()
    with Path('one/large').open('wb') as stream:
        stream.truncate(sitefiles.COPY_LIMIT + 1)
    rejects('file_copy', 'one/large', 'two/large')
    assert not Path('two/large').exists()
    assert not list(root.rglob('.hera-upload-*'))
print('sitefiles transfer OK')
