"""ZIP operations against disposable files; no server or mounted volume is touched."""
import os
from pathlib import Path
import stat
import struct
import sys
import tempfile
from unittest.mock import patch
import zipfile
import zlib
import warnings

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import sitefiles


def rejected(kind, source, target):
    try:
        sitefiles.files(kind, {'path': source, 'target': target})
    except (ValueError, OSError, zipfile.BadZipFile, EOFError, RuntimeError, NotImplementedError, zlib.error):
        return
    raise AssertionError(f'{kind} unexpectedly accepted {source!r}, {target!r}')


def fixture(name, entries, compression=zipfile.ZIP_STORED):
    with zipfile.ZipFile(name, 'w', compression=compression) as archive:
        for item, data in entries:
            archive.writestr(item, data)


with tempfile.TemporaryDirectory() as temp:
    os.chdir(temp)
    Path('site/sub').mkdir(parents=True)
    Path('site/sub/index.txt').write_text('hello')
    Path('site/empty').mkdir()
    sitefiles.files('file_zip', {'path': 'site', 'target': 'site.zip'})
    with zipfile.ZipFile('site.zip') as archive:
        assert archive.read('site/sub/index.txt') == b'hello'
        assert 'site/empty/' in archive.namelist()
    sitefiles.files('file_unzip', {'path': 'site.zip', 'target': 'unpacked'})
    assert Path('unpacked/site/sub/index.txt').read_text() == 'hello'
    assert Path('unpacked/site/empty').is_dir()
    assert stat.S_IMODE(Path('unpacked/site/sub/index.txt').stat().st_mode) == 0o600
    assert stat.S_IMODE(Path('unpacked/site/sub').stat().st_mode) == 0o700
    rejected('file_zip', 'site', 'site.zip')
    rejected('file_zip', 'site', 'site/in-source.zip')
    with patch.object(sitefiles, 'COPY_ENTRY_LIMIT', 1):
        rejected('file_zip', 'site', 'too-many-source.zip')
    rejected('file_unzip', 'site.zip', 'unpacked')
    assert Path('unpacked/site/sub/index.txt').read_text() == 'hello'
    sitefiles.files('file_zip', {'path': 'site/sub/index.txt', 'target': 'single.zip'})
    sitefiles.files('file_unzip', {'path': 'single.zip', 'target': 'single'})
    assert Path('single/index.txt').read_text() == 'hello'
    fixture('deflate.zip', [('deep/item.txt', b'deflated')], compression=zipfile.ZIP_DEFLATED)
    sitefiles.files('file_unzip', {'path': 'deflate.zip', 'target': 'deflated'})
    assert Path('deflated/deep/item.txt').read_text() == 'deflated'
    # Source-side protected paths, links and special files abort the entire archive.
    Path('site/sub/.env').write_text('private')
    rejected('file_zip', 'site', 'protected.zip')
    Path('site/sub/.env').unlink()
    Path('site/link').symlink_to('sub/index.txt')
    rejected('file_zip', 'site', 'link.zip')
    Path('site/link').unlink()
    os.link('site/sub/index.txt', 'site/sub/hard')
    rejected('file_zip', 'site', 'hard.zip')
    Path('site/sub/hard').unlink()
    os.mkfifo('site/pipe')
    rejected('file_zip', 'site', 'pipe.zip')
    Path('site/pipe').unlink()
    assert not any(Path(name).exists() for name in ('protected.zip', 'link.zip', 'hard.zip', 'pipe.zip'))

    # ZIP paths cannot escape or access protected paths, and no partial destination is published.
    for index, name in enumerate(['../outside', '/absolute', 'a/../../escape', r'a\escape', 'dir/.env', 'a//b']):
        archive = f'bad-{index}.zip'
        fixture(archive, [(name, b'bad')])
        rejected('file_unzip', archive, f'dest-{index}')
        assert not Path(f'dest-{index}').exists()
    assert not Path('outside').exists() and not Path('escape').exists()
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', UserWarning)
        fixture('duplicate.zip', [('same', b'one'), ('same', b'two')])
    rejected('file_unzip', 'duplicate.zip', 'duplicates')
    fixture('conflict.zip', [('a', b'file'), ('a/b', b'child')])
    rejected('file_unzip', 'conflict.zip', 'conflict')
    symlink = zipfile.ZipInfo('link')
    symlink.create_system = 3
    symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
    fixture('symlink.zip', [(symlink, b'../outside')])
    rejected('file_unzip', 'symlink.zip', 'symlink')
    zip64 = zipfile.ZipInfo('zip64-file')
    zip64.extra = struct.pack('<HHQQ', 1, 16, 1, 1)
    fixture('zip64-extra.zip', [(zip64, b'x')])
    rejected('file_unzip', 'zip64-extra.zip', 'zip64-extra')
    fixture('unsupported.zip', [('file', b'data')], compression=zipfile.ZIP_BZIP2)
    rejected('file_unzip', 'unsupported.zip', 'unsupported')
    Path('broken.zip').write_bytes(b'PK\x03\x04not-a-valid-archive')
    rejected('file_unzip', 'broken.zip', 'broken')
    raw = bytearray(Path('single.zip').read_bytes())
    eocd = raw.rfind(b'PK\x05\x06')
    struct.pack_into('<HH', raw, eocd + 8, 2001, 2001)
    Path('many.zip').write_bytes(raw)
    rejected('file_unzip', 'many.zip', 'many')
    raw = bytearray(Path('single.zip').read_bytes())
    eocd = raw.rfind(b'PK\x05\x06')
    struct.pack_into('<I', raw, eocd + 12, 2 * 1024 * 1024 + 1)
    Path('large-directory.zip').write_bytes(raw)
    rejected('file_unzip', 'large-directory.zip', 'large-directory')
    raw = bytearray(Path('single.zip').read_bytes())
    central = raw.index(b'PK\x01\x02')
    struct.pack_into('<I', raw, central + 24, sitefiles.ZIP_LIMIT + 1)
    Path('declared-large.zip').write_bytes(raw)
    rejected('file_unzip', 'declared-large.zip', 'declared-large')
    raw = bytearray(Path('single.zip').read_bytes())
    central = raw.index(b'PK\x01\x02')
    flags = struct.unpack_from('<H', raw, central + 8)[0]
    struct.pack_into('<H', raw, central + 8, flags | 1)
    Path('encrypted.zip').write_bytes(raw)
    rejected('file_unzip', 'encrypted.zip', 'encrypted')
    # Corrupted file bytes fail CRC and leave no published output.
    fixture('crc.zip', [('data', b'123456')])
    raw = bytearray(Path('crc.zip').read_bytes())
    offset = 30 + len('data')
    raw[offset] ^= 1
    Path('crc.zip').write_bytes(raw)
    rejected('file_unzip', 'crc.zip', 'crc')
    fixture('bad-deflate.zip', [('data', b'hello' * 100)], compression=zipfile.ZIP_DEFLATED)
    raw = bytearray(Path('bad-deflate.zip').read_bytes())
    raw[30 + len('data')] ^= 0xff
    Path('bad-deflate.zip').write_bytes(raw)
    rejected('file_unzip', 'bad-deflate.zip', 'bad-deflate')
    original_rename = sitefiles.rename_no_replace
    def create_collision(source_dir, source, target_dir, target):
        os.mkdir(target, dir_fd=target_dir)
        directory = os.open(target, os.O_RDONLY | os.O_DIRECTORY, dir_fd=target_dir)
        try:
            file = os.open('keep', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
            os.close(file)
        finally:
            os.close(directory)
        return original_rename(source_dir, source, target_dir, target)
    with patch.object(sitefiles, 'rename_no_replace', side_effect=create_collision):
        rejected('file_unzip', 'single.zip', 'late-collision')
    assert Path('late-collision/keep').is_file()
    with patch.object(sitefiles.os, 'fsync', side_effect=OSError('simulated sync failure')):
        rejected('file_unzip', 'single.zip', 'sync-failure')
        rejected('file_zip', 'site', 'sync-failure.zip')
    assert not Path('crc').exists() and not Path('sync-failure').exists() and not Path('sync-failure.zip').exists()
    assert not list(Path('.').rglob('.hera-upload-*'))
print('sitefiles zip OK')
