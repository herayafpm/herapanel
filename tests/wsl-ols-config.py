"""Syntax-check a rendered OpenLiteSpeed configuration with the real binary in Docker."""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import ols

temporary = tempfile.mkdtemp(prefix='hera-ols-syntax-')
try:
    root = Path(temporary)
    model = dict(name='hp_panel_1', domain='shop.test', socket='/run/hera/hp_panel_1/php.sock',
                 gateway='/app/front.php', docroot='/data/www', fallback='index.php',
                 cert=None, restore=None, staging=False, htpasswd=None,
                 redirects=[{'from': '/promo', 'to': '/baru', 'status': 301},
                            {'from': '/lama/*', 'to': 'https://example.org/base', 'status': 302}],
                 protect=[{'path': '/', 'htpasswd': '/var/lib/hera-agent/hp_panel_1.protect.htpasswd'},
                          {'path': '/members', 'htpasswd': '/var/lib/hera-agent/hp_panel_1.protect.htpasswd'}],
                 blocked_ips=['203.0.113.0/24', '2001:db8::/32'])
    for relative, text in ols.render([model], Path('/test')).items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    result = subprocess.run(['docker', 'run', '--rm', '--network', 'none', '-v', f'{root}:/test:ro',
                             '--entrypoint', '/usr/local/lsws/bin/openlitespeed',
                             'litespeedtech/openlitespeed:latest', '-t', '-c', '/test/httpd_config.conf'],
                            capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, (result.stdout[-1500:], result.stderr[-1500:])
    print('PASS OpenLiteSpeed -t accepts redirects, directory protection and IP deny configuration')
finally:
    shutil.rmtree(temporary, ignore_errors=True)
