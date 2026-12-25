"""Validate a pasted PEM certificate chain and private key before installing it for a site."""
import os
import subprocess
import tempfile
from pathlib import Path

MAX_PEM = 65536


def require(ok, message):
    if not ok:
        raise ValueError(message)


def openssl(*args, input=None):
    try:
        return subprocess.run(['openssl', *args], input=input if input is not None else b'',
                              capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        raise ValueError('OpenSSL tidak tersedia untuk memeriksa sertifikat.') from None


def validate(data, domain, directory, aliases=None):
    require(isinstance(domain, str) and domain, 'Domain situs tidak valid.')
    hosts = [domain]
    if aliases is not None:
        require(isinstance(aliases, list) and len(aliases) <= 10
                and all(isinstance(item, str) and item for item in aliases), 'Alias domain tidak valid.')
        hosts.extend(aliases)
    require(isinstance(data, dict) and set(data) == {'certificate', 'private_key'},
            'Permintaan sertifikat tidak valid.')
    certificate, private_key = data['certificate'], data['private_key']
    for value in (certificate, private_key):
        require(isinstance(value, str) and 1 <= len(value.encode('utf-8')) <= MAX_PEM
                and '\0' not in value, 'Sertifikat atau kunci privat tidak valid.')
    require('-----BEGIN CERTIFICATE-----' in certificate and '-----END CERTIFICATE-----' in certificate,
            'Sertifikat harus berupa PEM.')
    require('-----BEGIN ' in private_key and 'PRIVATE KEY-----' in private_key,
            'Kunci privat harus berupa PEM.')
    with tempfile.TemporaryDirectory(dir=directory, prefix='cert-') as tmp:
        cert, key = Path(tmp) / 'cert.pem', Path(tmp) / 'key.pem'
        cert.write_text(certificate, encoding='utf-8')
        key.write_text(private_key, encoding='utf-8')
        os.chmod(cert, 0o600)
        os.chmod(key, 0o600)
        leaf = openssl('x509', '-in', str(cert), '-noout', '-pubkey')
        require(leaf.returncode == 0 and leaf.stdout, 'Sertifikat tidak valid.')
        private = openssl('pkey', '-in', str(key), '-pubout')
        require(private.returncode == 0 and private.stdout, 'Kunci privat tidak valid.')
        require(leaf.stdout.strip() == private.stdout.strip(), 'Kunci privat tidak cocok dengan sertifikat.')
        for hostname in hosts:
            host = openssl('x509', '-in', str(cert), '-noout', '-checkhost', hostname)
            output = (host.stdout + host.stderr).decode('utf-8', 'replace')
            require(host.returncode == 0 and 'does match certificate' in output
                    and 'does NOT match certificate' not in output,
                    'Sertifikat tidak cocok dengan domain situs atau alias.')
        expiry = openssl('x509', '-in', str(cert), '-noout', '-checkend', '0')
        require(expiry.returncode == 0, 'Sertifikat sudah kedaluwarsa.')
        return certificate.encode('utf-8'), private_key.encode('utf-8')
