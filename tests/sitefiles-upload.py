"""Resume and cancellation tests with disposable upload fixtures."""
import base64
import hashlib
import os
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import sitefiles


def rejected(kind, args):
    try:
        sitefiles.files(kind, args)
    except (ValueError, OSError):
        return
    raise AssertionError(f'{kind} unexpectedly succeeded')


with tempfile.TemporaryDirectory() as temp:
    os.chdir(temp)
    Path('www').mkdir()
    data = b'abcdef'
    params = {'path': 'www/file.txt', 'upload': 'a' * 64, 'size': len(data)}
    chunk = lambda raw: base64.b64encode(raw).decode()
    assert sitefiles.files('upload_start', params) == {'offset': 0}
    assert sitefiles.files('upload_chunk', {**params, 'offset': 0, 'content': chunk(data[:3])}) == {'offset': 3}
    # Resuming reads the existing offset; an out-of-date offset must not alter it.
    assert sitefiles.files('upload_start', params) == {'offset': 3}
    rejected('upload_chunk', {**params, 'offset': 0, 'content': chunk(b'bad')})
    assert sitefiles.files('upload_start', params) == {'offset': 3}
    assert sitefiles.files('upload_chunk', {**params, 'offset': 3, 'content': chunk(data[3:])}) == {'offset': 6}
    sitefiles.files('upload_finish', params)
    assert Path('www/file.txt').read_bytes() == data
    sitefiles.files('upload_cancel', params)  # Never remove an already published file.
    assert Path('www/file.txt').read_bytes() == data
    rejected('upload_start', params)

    # Cancellation removes only the matching partial transfer.
    first = {'path': 'www/next.txt', 'upload': 'b' * 64, 'size': len(data)}
    second = {**first, 'upload': 'c' * 64}
    sitefiles.files('upload_start', first)
    sitefiles.files('upload_chunk', {**first, 'offset': 0, 'content': chunk(data[:3])})
    sitefiles.files('upload_start', second)
    sitefiles.files('upload_chunk', {**second, 'offset': 0, 'content': chunk(data[:2])})
    sitefiles.files('upload_cancel', first)
    assert sitefiles.files('upload_start', first) == {'offset': 0}
    assert sitefiles.files('upload_start', second) == {'offset': 2}
    sitefiles.files('upload_cancel', first)
    sitefiles.files('upload_cancel', second)
    assert not Path('www/next.txt').exists()

    rejected('upload_start', {'path': '../outside', 'upload': 'd' * 64, 'size': 1})
    rejected('upload_start', {'path': 'www/.env', 'upload': 'd' * 64, 'size': 1})
    rejected('upload_start', {'path': 'www/large', 'upload': 'd' * 64, 'size': 10 * 1024**3 + 1})
    # A temporary symlink cannot redirect a transfer or cancellation outside the site.
    protected = Path('www/protected')
    protected.write_text('keep')
    args = {'path': 'www/other', 'upload': 'd' * 64, 'size': 1}
    identity = hashlib.sha256(f"{args['path']}:{args['upload']}:{args['size']}".encode()).hexdigest()
    part = Path('www') / ('.hera-upload-' + identity)
    part.symlink_to('protected')
    rejected('upload_start', args)
    sitefiles.files('upload_cancel', args)
    assert protected.read_text() == 'keep' and not part.exists()
print('sitefiles upload OK')
