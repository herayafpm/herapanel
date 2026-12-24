"""PEM certificate validation with real OpenSSL and generated temporary keys."""
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import certupload


def rejected(data, domain='example.test'):
    try:
        certupload.validate(data, domain, temp)
    except ValueError:
        return
    raise AssertionError(f'accepted invalid certificate payload: {str(data)[:80]}')


with tempfile.TemporaryDirectory() as temp:
    directory = Path(temp)

    def key(name):
        path = directory / name
        subprocess.run(['openssl', 'genrsa', '-out', str(path), '2048'], check=True, capture_output=True)
        return path.read_text()

    def cert(name, key_file, domain='example.test'):
        path = directory / name
        subprocess.run(['openssl', 'req', '-x509', '-new', '-key', str(directory / key_file), '-out', str(path),
                        '-days', '2', '-subj', '/CN=' + domain,
                        '-addext', 'subjectAltName=DNS:' + domain], check=True, capture_output=True)
        return path.read_text()

    key1 = key('key1.pem')
    key2 = key('key2.pem')
    cert1 = cert('cert1.pem', 'key1.pem')
    valid = {'certificate': cert1, 'private_key': key1}
    assert certupload.validate(valid, 'example.test', temp) == (cert1.encode(), key1.encode())
    rejected({'certificate': cert1, 'private_key': key2})
    rejected(valid, 'other.test')
    rejected({'certificate': cert1})
    rejected({'certificate': cert1, 'private_key': key1, 'extra': 'x'})
    rejected({'certificate': '', 'private_key': key1})
    rejected({'certificate': 'bukan pem', 'private_key': key1})
    rejected({'certificate': cert1, 'private_key': 'bukan pem'})
    rejected({'certificate': cert1, 'private_key': '-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n'})
    rejected({'certificate': cert1 + '\0', 'private_key': key1})
    rejected({'certificate': cert1 + 'x' * 70000, 'private_key': key1})
    # A valid chain whose leaf certificate matches remains accepted with trailing chain text.
    assert certupload.validate({'certificate': cert1 + cert1, 'private_key': key1}, 'example.test', temp)[0]
print('certupload OK')
