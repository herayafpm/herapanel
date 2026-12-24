"""Single-file GZIP compress and extract against disposable files."""
import gzip
import os
from pathlib import Path
import stat
import sys
import tempfile
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import sitefiles


def rejected(kind, source, target):
    try:
        sitefiles.files(kind, {'path': source, 'target': target})
    except (ValueError, OSError, EOFError):
        return
    raise AssertionError(f'{kind} accepted {source!r} -> {target!r}')


assert not sitefiles.is_gzip_archive('arsip.tar.gz')
assert not sitefiles.is_gzip_archive('arsip.tgz')
assert sitefiles.is_gzip_archive('catatan.txt.gz') and sitefiles.is_gzip_archive('CATATAN.GZ')

with tempfile.TemporaryDirectory() as temp:
    os.chdir(temp)
    Path('catatan.txt').write_text('halo gzip\n' * 100, encoding='utf-8')
    assert sitefiles.files('file_zip', {'path': 'catatan.txt', 'target': 'catatan.txt.gz'}) == {}
    with gzip.open('catatan.txt.gz', 'rt', encoding='utf-8') as archive:
        assert archive.read() == 'halo gzip\n' * 100
    assert sitefiles.files('file_unzip', {'path': 'catatan.txt.gz', 'target': 'salinan.txt'}) == {}
    assert Path('salinan.txt').read_text() == 'halo gzip\n' * 100
    assert stat.S_IMODE(Path('salinan.txt').stat().st_mode) == 0o600
    # Nested output path uses an existing parent directory and no target overwrite.
    Path('folder').mkdir()
    assert sitefiles.files('file_unzip', {'path': 'catatan.txt.gz', 'target': 'folder/isi.txt'}) == {}
    assert Path('folder/isi.txt').read_text() == 'halo gzip\n' * 100
    rejected('file_unzip', 'catatan.txt.gz', 'folder/isi.txt')
    rejected('file_zip', 'catatan.txt', 'catatan.txt')
    rejected('file_zip', 'folder', 'folder.gz')
    Path('link.gz').symlink_to('catatan.txt.gz')
    rejected('file_unzip', 'link.gz', 'link-out.txt')
    rejected('file_unzip', 'catatan.txt.gz', 'missing/isi.txt')
    Path('bukan.txt.gz').write_bytes(b'not gzip data')
    rejected('file_unzip', 'bukan.txt.gz', 'rusak.txt')
    raw = Path('catatan.txt.gz').read_bytes()
    Path('potong.txt.gz').write_bytes(raw[:len(raw) // 2])
    rejected('file_unzip', 'potong.txt.gz', 'potong.txt')
    with patch.object(sitefiles, 'GZIP_LIMIT', 900):
        rejected('file_zip', 'catatan.txt', 'terlalu-besar.gz')
        Path('kecil.txt').write_text('ok')
        Path('kecil.txt.gz').write_bytes(gzip.compress(b'x' * 2048))
        rejected('file_unzip', 'kecil.txt.gz', 'besar.txt')
    assert not any(p.name.startswith('.hera-upload-') for p in Path('.').rglob('*'))
    assert Path('catatan.txt').read_text() == 'halo gzip\n' * 100
print('sitefiles gzip OK')
