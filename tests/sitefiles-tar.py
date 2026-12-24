"""TAR.GZ operations against disposable files; no server or mounted volume is touched."""
import io
import os
from pathlib import Path
import stat
import sys
import tarfile
import tempfile
from unittest.mock import patch
import zlib

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import sitefiles


def rejected(kind, source, target):
    try:
        sitefiles.files(kind, {'path': source, 'target': target})
    except (ValueError, OSError, tarfile.TarError, EOFError, zlib.error):
        return
    raise AssertionError(f'{kind} unexpectedly accepted {source!r}, {target!r}')


def fixture(name, entries, mode='w:gz'):
    with tarfile.open(name, mode) as archive:
        for item, data in entries:
            if isinstance(item, tarfile.TarInfo):
                archive.addfile(item, io.BytesIO(data) if data else None)
            elif data is None:
                info = tarfile.TarInfo(item)
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                archive.addfile(info)
            else:
                info = tarfile.TarInfo(item)
                info.size = len(data)
                info.mode = 0o644
                archive.addfile(info, io.BytesIO(data))


with tempfile.TemporaryDirectory() as temp:
    os.chdir(temp)
    Path('site/sub').mkdir(parents=True)
    Path('site/sub/index.txt').write_text('hello')
    Path('site/empty').mkdir()
    sitefiles.files('file_zip', {'path': 'site', 'target': 'site.tar.gz'})
    with tarfile.open('site.tar.gz') as archive:
        names = archive.getnames()
        assert 'site' in names and 'site/sub' in names and 'site/sub/index.txt' in names and 'site/empty' in names
        assert archive.getmember('site/sub').isdir() and archive.getmember('site/empty').isdir()
        assert archive.extractfile('site/sub/index.txt').read() == b'hello'
    sitefiles.files('file_unzip', {'path': 'site.tar.gz', 'target': 'unpacked'})
    assert Path('unpacked/site/sub/index.txt').read_text() == 'hello'
    assert Path('unpacked/site/empty').is_dir()
    assert stat.S_IMODE(Path('unpacked/site/sub/index.txt').stat().st_mode) == 0o600
    assert stat.S_IMODE(Path('unpacked/site/sub').stat().st_mode) == 0o700
    # Plain TAR, bzip2 and xz archives are created and extracted transparently.
    for suffix in ('tar', 'tar.bz2', 'tbz2', 'tar.xz', 'txz'):
        target = f'site-format.{suffix}'
        sitefiles.files('file_zip', {'path': 'site', 'target': target})
        with tarfile.open(target) as archive:
            assert archive.extractfile('site/sub/index.txt').read() == b'hello'
        folder = f'format-{suffix.replace(".", "-")}'
        sitefiles.files('file_unzip', {'path': target, 'target': folder})
        assert Path(folder, 'site/sub/index.txt').read_text() == 'hello'
        assert Path(folder, 'site/empty').is_dir()
        assert stat.S_IMODE(Path(folder, 'site/sub/index.txt').stat().st_mode) == 0o600
        assert stat.S_IMODE(Path(folder, 'site/sub').stat().st_mode) == 0o700
    Path('broken.tar.bz2').write_bytes(b'not-bzip2')
    rejected('file_unzip', 'broken.tar.bz2', 'broken-bz2')
    Path('broken.tar.xz').write_bytes(b'not-xz')
    rejected('file_unzip', 'broken.tar.xz', 'broken-xz')
    rejected('file_zip', 'site', 'site.tar.gz')
    rejected('file_zip', 'site', 'site/in-source.tgz')
    rejected('file_unzip', 'site.tar.gz', 'unpacked')
    sitefiles.files('file_zip', {'path': 'site/sub/index.txt', 'target': 'single.tgz'})
    sitefiles.files('file_unzip', {'path': 'single.tgz', 'target': 'single'})
    assert Path('single/index.txt').read_text() == 'hello'
    Path('site/sub/.env').write_text('private')
    rejected('file_zip', 'site', 'protected.tar.gz')
    Path('site/sub/.env').unlink()
    Path('site/link').symlink_to('sub/index.txt')
    rejected('file_zip', 'site', 'link.tar.gz')
    Path('site/link').unlink()
    os.link('site/sub/index.txt', 'site/sub/hard')
    rejected('file_zip', 'site', 'hard.tar.gz')
    Path('site/sub/hard').unlink()
    os.mkfifo('site/pipe')
    rejected('file_zip', 'site', 'pipe.tar.gz')
    Path('site/pipe').unlink()
    assert not any(Path(name).exists() for name in ('protected.tar.gz', 'hard.tar.gz', 'link.tar.gz', 'pipe.tar.gz'))
    with patch.object(sitefiles, 'COPY_ENTRY_LIMIT', 2):
        rejected('file_zip', 'site', 'too-many.tar.gz')
    with patch.object(sitefiles, 'TAR_LIMIT', 1024):
        Path('big').write_bytes(b'x' * 2048)
        rejected('file_zip', 'big', 'too-big-file.tgz')

    # Archive paths cannot escape or access protected paths.
    for index, name in enumerate(['../outside', '/absolute', 'a/../../escape', r'a\escape', 'dir/.env', 'a//b']):
        archive = f'bad-{index}.tar.gz'
        fixture(archive, [(name, b'bad')])
        rejected('file_unzip', archive, f'dest-{index}')
        assert not Path(f'dest-{index}').exists()
    assert not Path('outside').exists() and not Path('escape').exists()
    fixture('dot-prefix.tgz', [('./site/file.txt', b'ok')])
    sitefiles.files('file_unzip', {'path': 'dot-prefix.tgz', 'target': 'dot'})
    assert Path('dot/site/file.txt').read_text() == 'ok'
    fixture('duplicate.tgz', [('same', b'one'), ('same', b'two')])
    rejected('file_unzip', 'duplicate.tgz', 'duplicates')
    fixture('conflict.tgz', [('a', b'file'), ('a/b', b'child')])
    rejected('file_unzip', 'conflict.tgz', 'conflict')
    bad_link = tarfile.TarInfo('link')
    bad_link.type = tarfile.SYMTYPE
    bad_link.linkname = '../outside'
    fixture('symlink.tgz', [(bad_link, b'')])
    rejected('file_unzip', 'symlink.tgz', 'symlink')
    bad_hard = tarfile.TarInfo('hard')
    bad_hard.type = tarfile.LNKTYPE
    bad_hard.linkname = 'site/sub/index.txt'
    fixture('hardlink.tgz', [(bad_hard, b'')])
    rejected('file_unzip', 'hardlink.tgz', 'hardlink')
    bad_device = tarfile.TarInfo('dev')
    bad_device.type = tarfile.CHRTYPE
    bad_device.devmajor = 1
    bad_device.devminor = 3
    fixture('device.tgz', [(bad_device, b'')])
    rejected('file_unzip', 'device.tgz', 'device')
    Path('broken.tar.gz').write_bytes(b'not-a-gzip-archive')
    rejected('file_unzip', 'broken.tar.gz', 'broken')
    fixture('truncated-source.tgz', [('file.txt', b'x' * 4096)])
    raw = Path('truncated-source.tgz').read_bytes()
    Path('truncated.tgz').write_bytes(raw[:len(raw)//2])
    rejected('file_unzip', 'truncated.tgz', 'truncated')
    with patch.object(sitefiles, 'COPY_ENTRY_LIMIT', 2):
        fixture('many.tgz', [('one', b'1'), ('two', b'2'), ('three', b'3')])
        rejected('file_unzip', 'many.tgz', 'many')
    with patch.object(sitefiles, 'TAR_LIMIT', 1024):
        fixture('large-member.tgz', [('big', b'x' * 2048)])
        rejected('file_unzip', 'large-member.tgz', 'large-member')
        fixture('two-members.tgz', [('a', b'x' * 700), ('b', b'y' * 700)])
        rejected('file_unzip', 'two-members.tgz', 'two-members')
    assert not Path('many').exists() and not Path('large-member').exists() and not Path('two-members').exists()
    assert not list(Path('.').rglob('.hera-upload-*'))
print('sitefiles tar OK')
