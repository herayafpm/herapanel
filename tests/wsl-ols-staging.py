"""Exercise OpenLiteSpeed staging login, closed staging and the credential-free probe listener in Docker."""
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / 'lab'))
import ols
import stagingauth

IMAGE = 'litespeedtech/openlitespeed@sha256:76ee2596f0ff936092932e872ec6813b5419c3d5dcc073d7a23c8c68c407fd29'
ROOT = Path('/var/lib/hera-lab/ols-staging')
LOGS = ROOT / 'logs'
PUBLIC_PORT = 18788
PROBE_PORT = 18789


def docker(*args, check=True):
    result = subprocess.run(['docker', *args], capture_output=True, text=True, timeout=90)
    if check and result.returncode != 0:
        raise RuntimeError((args, result.returncode, result.stdout[-1000:], result.stderr[-1000:]))
    return result


def render(htpasswd):
    model = dict(name='hp_panel_3', domain='staging.selaras.example', socket='/run/hera/hp_panel_3/php.sock',
                 gateway=str(ROOT / 'docroot' / 'front.php'), docroot='/data/www', fallback='index.php',
                 cert=None, restore=None, staging=True, htpasswd=str(htpasswd) if htpasswd else None,
                 redirects=[], protect=[], blocked_ips=[])
    for relative, text in ols.render([model], ROOT).items():
        target = ROOT / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    for folder in (LOGS, ROOT / 'log', ROOT / 'empty'):
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o777)


def start():
    name = 'hera-ols-staging-' + secrets.token_hex(4)
    script = f"""set -e
groupadd --system hera-nginx 2>/dev/null || true
useradd --system -M -g hera-nginx -d /nonexistent -s /usr/sbin/nologin hera-nginx 2>/dev/null || true
mkdir -p /run/hera-sites/swap
chmod 0777 /run/hera-sites /run/hera-sites/swap
chmod 0777 {ROOT}/log {LOGS}
cp {ROOT}/httpd_config.conf /usr/local/lsws/conf/httpd_config.conf
cd /usr/local/lsws && bin/lswsctrl start >/dev/null 2>&1
exec sleep 120"""
    container = docker('run', '-d', '--network', 'none', '--name', name, '-v', f'{ROOT}:{ROOT}',
                       '--entrypoint', 'sh', IMAGE, '-c', script).stdout.strip()
    for _ in range(60):
        probe = docker('exec', container, 'sh', '-c',
                       f"curl -sS --max-time 2 -o /dev/null -w '%{{http_code}}' -H 'Host: staging.selaras.example' "
                       f"http://127.0.0.1:{PUBLIC_PORT}/", check=False)
        if probe.returncode == 0 and probe.stdout.strip():
            return container
        time.sleep(.25)
    logs = docker('exec', container, 'sh', '-c',
                  f'tail -50 {ROOT}/log/error.log; tail -50 {LOGS}/hp_panel_3.error.log; tail -50 /usr/local/lsws/logs/error.log',
                  check=False).stdout
    docker('rm', '-f', container, check=False)
    raise RuntimeError('OpenLiteSpeed staging container did not start: ' + logs)


def request(container, port, path='/', auth=None, headers=None):
    options = f" -u '{auth}'" if auth else ''
    for key, value in (headers or {}).items():
        options += f" -H '{key}: {value}'"
    result = docker('exec', container, 'sh', '-c',
                    f"curl -sS --max-time 4 -o /dev/null -D - -w '\\nHTTP %{{http_code}}\\n' "
                    f"-H 'Host: staging.selaras.example'{options} http://127.0.0.1:{port}{path}", check=False)
    lines = result.stdout.splitlines()
    code = next((int(line.split()[1]) for line in reversed(lines) if line.startswith('HTTP ')), 0)
    headers = {line.split(':', 1)[0].lower(): line.split(':', 1)[1].strip()
               for line in lines if line.lower().startswith(('location:', 'www-authenticate:'))}
    assert result.returncode == 0, (path, result.returncode, result.stderr)
    return code, headers


def main():
    for old in docker('ps', '-aq', '--filter', 'name=hera-ols-staging-', check=False).stdout.split():
        docker('rm', '-f', old, check=False)
    shutil.rmtree(ROOT, ignore_errors=True)
    (ROOT / 'docroot').mkdir(parents=True, exist_ok=True)
    (ROOT / 'docroot' / 'front.php').write_text('<?php echo "gateway";\n')
    htpasswd = ROOT / 'staging.htpasswd'
    htpasswd.write_text('staging:' + stagingauth.hash_password('StagingPass123!') + '\n')
    htpasswd.chmod(0o644)
    ols.LOGS = LOGS
    container = None
    try:
        render(htpasswd)
        container = start()
        code, auth_headers = request(container, PUBLIC_PORT)
        assert code == 401 and 'Basic realm="Staging"' in auth_headers.get('www-authenticate', ''), (code, auth_headers)
        code, _ = request(container, PUBLIC_PORT, auth='staging:salah')
        assert code == 401, code
        code, _ = request(container, PUBLIC_PORT, headers={'X-Hera-Probe': 'wrong'})
        assert code == 401, code
        code, _ = request(container, PUBLIC_PORT, auth='staging:StagingPass123!')
        assert code == 503, code
        code, _ = request(container, PROBE_PORT)
        assert code == 503, code
        code, _ = request(container, PROBE_PORT, headers={'X-Hera-Probe': 'ignored-on-probe'})
        assert code == 503, code
        docker('rm', '-f', container, check=False)
        container = None

        render(None)
        container = start()
        code, _ = request(container, PUBLIC_PORT)
        assert code == 403, code
        code, _ = request(container, PUBLIC_PORT, auth='staging:StagingPass123!')
        assert code == 403, code
        code, _ = request(container, PROBE_PORT)
        assert code == 503, code
        print('PASS OpenLiteSpeed staging: 401 login, Basic auth to gateway, closed 403, probe listener without credentials')
    finally:
        if container:
            docker('rm', '-f', container, check=False)
        for old in docker('ps', '-aq', '--filter', 'name=hera-ols-staging-', check=False).stdout.split():
            docker('rm', '-f', old, check=False)
        shutil.rmtree(ROOT, ignore_errors=True)


if __name__ == '__main__':
    main()
