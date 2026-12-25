"""Run rendered OpenLiteSpeed configuration in an isolated Docker container and exercise HTTP behavior."""
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import time

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / 'lab'))
import ols
import sitelogs
import stagingauth

IMAGE = 'litespeedtech/openlitespeed@sha256:76ee2596f0ff936092932e872ec6813b5419c3d5dcc073d7a23c8c68c407fd29'
ROOT = Path('/var/lib/hera-lab/ols-runtime')
LOGS = ROOT / 'logs'


def docker(*args, check=True):
    result = subprocess.run(['docker', *args], capture_output=True, text=True, timeout=90)
    if check and result.returncode != 0:
        raise RuntimeError((args, result.returncode, result.stdout[-1000:], result.stderr[-1000:]))
    return result


def render(blocked=False):
    htpasswd = ROOT / 'protect.htpasswd'
    model = dict(name='hp_panel_91', domain='shop.test', socket='/run/hera/hp_panel_91/php.sock',
                 gateway=str(ROOT / 'docroot' / 'front.php'), docroot='/data/www', fallback='index.php',
                 cert=None, restore=None, staging=False,
                 htpasswd=None,
                 redirects=[{'from': '/promo', 'to': '/baru', 'status': 301},
                            {'from': '/lama/*', 'to': 'https://example.org/base', 'status': 302}],
                 protect=[{'path': '/members', 'htpasswd': str(htpasswd)}],
                 aliases=['www.shop.test'],
                 blocked_ips=['127.0.0.0/8'] if blocked else [])
    for relative, text in ols.render([model], ROOT).items():
        target = ROOT / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    for folder in (LOGS, ROOT / 'log', ROOT / 'empty'):
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o777)


def start():
    name = 'hera-ols-runtime-' + secrets.token_hex(4)
    script = f"""groupadd --system hera-nginx 2>/dev/null || true
useradd --system -M -g hera-nginx -d /nonexistent -s /usr/sbin/nologin hera-nginx 2>/dev/null || true
mkdir -p /run/hera-sites/swap
chmod 0777 /run/hera-sites /run/hera-sites/swap
chmod 0777 {ROOT}/log {LOGS}
cp {ROOT}/httpd_config.conf /usr/local/lsws/conf/httpd_config.conf
cd /usr/local/lsws && bin/lswsctrl start >/dev/null 2>&1
exec sleep 120"""
    cid = docker('run', '-d', '--network', 'none', '--name', name, '-v', f'{ROOT}:{ROOT}',
                 '--entrypoint', 'sh', IMAGE, '-c', script).stdout.strip()
    for _ in range(60):
        probe = docker('exec', cid, 'sh', '-c',
                       "curl -sS --max-time 2 -o /dev/null -H 'Host: shop.test' http://127.0.0.1:18788/", check=False)
        if probe.returncode == 0:
            return cid
        time.sleep(.25)
    logs = docker('exec', cid, 'sh', '-c',
                  f'tail -50 {ROOT}/log/error.log; tail -50 {LOGS}/hp_panel_91.error.log; tail -50 /usr/local/lsws/logs/error.log',
                  check=False).stdout
    docker('rm', '-f', cid, check=False)
    raise RuntimeError('OpenLiteSpeed runtime did not start: ' + logs)


def request(cid, path, auth=None, host='shop.test'):
    options = f" -u '{auth}'" if auth else ''
    cmd = (f"curl -sS --max-time 4 -o /dev/null -D - -w '\\nHTTP %{{http_code}}\\n' "
           f"-H 'Host: {host}'{options} 'http://127.0.0.1:18788{path}'")
    result = docker('exec', cid, 'sh', '-c', cmd, check=False)
    assert result.returncode == 0, (path, result.returncode, result.stderr)
    lines = result.stdout.splitlines()
    code = next(line.split()[1] for line in reversed(lines) if line.startswith('HTTP '))
    headers = {line.split(':', 1)[0].lower(): line.split(':', 1)[1].strip()
               for line in lines if line.lower().startswith(('location:', 'www-authenticate:'))}
    return int(code), headers


def main():
    for old in docker('ps', '-aq', '--filter', 'name=hera-ols-runtime-', check=False).stdout.split():
        docker('rm', '-f', old, check=False)
    shutil.rmtree(ROOT, ignore_errors=True)
    for path in (LOGS, ROOT / 'docroot'):
        path.mkdir(parents=True, exist_ok=True)
    (ROOT / 'docroot' / 'front.php').write_text('<?php echo "ok";')
    htpasswd = ROOT / 'protect.htpasswd'
    htpasswd.write_text('tester:' + stagingauth.hash_password('Password123!') + '\n')
    htpasswd.chmod(0o644)
    ols.LOGS = LOGS
    container = None
    try:
        render()
        container = start()
        assert request(container, '/')[0] == 503
        assert request(container, '/', host='www.shop.test')[0] == 503
        code, headers = request(container, '/promo', host='www.shop.test')
        assert code == 301 and headers.get('location') == 'http://www.shop.test/baru', (code, headers)
        code, headers = request(container, '/promo')
        assert code == 301 and headers.get('location') == 'http://shop.test/baru', (code, headers)
        code, headers = request(container, '/lama/a/b?x=1')
        assert code == 302 and headers.get('location') == 'https://example.org/base/a/b?x=1', (code, headers)
        assert request(container, '/tidak-ada')[0] == 503
        for path in ('/members', '/members/anak'):
            code, headers = request(container, path)
            assert code == 401 and 'Basic realm="Protected"' in headers.get('www-authenticate', ''), (path, code, headers)
        assert request(container, '/members', 'tester:salah')[0] == 401
        assert request(container, '/members', 'tester:Password123!')[0] == 503
        assert request(container, '/membership')[0] == 503
        # Flush buffered access logs by stopping the worker, then read with the panel parser.
        docker('stop', container)
        container = None
        access = LOGS / 'hp_panel_91.access.log'
        assert access.is_file() and access.stat().st_size > 0
        sitelogs.ROOT = LOGS
        site = {'linux_user': 'hp_panel_91', 'volume': str(ROOT / 'docroot')}
        result = sitelogs.read(site, 'access')
        assert result['summary']['requests'] >= 7 and result['summary']['errors'] >= 5, result['summary']
        assert 'GET /promo HTTP/1.1" 301' in result['text'] and 'GET /members HTTP/1.1" 401' in result['text']
        assert sitelogs.read(site, 'error')['kind'] == 'error'
        (LOGS / 'hp_panel_91.access.log').unlink(missing_ok=True)
        (LOGS / 'hp_panel_91.error.log').unlink(missing_ok=True)

        render(blocked=True)
        container = start()
        assert request(container, '/')[0] == 403
        assert request(container, '/promo')[0] == 403
        print('PASS OpenLiteSpeed runtime: redirects, directory auth, IP deny and per-site logs')
    finally:
        if container:
            docker('rm', '-f', container, check=False)
        for old in docker('ps', '-aq', '--filter', 'name=hera-ols-runtime-', check=False).stdout.split():
            docker('rm', '-f', old, check=False)
        shutil.rmtree(ROOT, ignore_errors=True)


if __name__ == '__main__':
    main()
