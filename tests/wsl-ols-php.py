"""Run OpenLiteSpeed in Docker against the lab site's real PHP-FPM socket and application root."""
from pathlib import Path
import grp
import json
import secrets
import shutil
import stat
import subprocess
import sys
import time

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / 'lab'))
import ols
import stagingauth

IMAGE = 'litespeedtech/openlitespeed@sha256:76ee2596f0ff936092932e872ec6813b5419c3d5dcc073d7a23c8c68c407fd29'
ROOT = Path('/var/lib/hera-lab/ols-php')
SITE_ROOT = Path('/var/lib/hera-lab/php/hp_panel_3')
SOCKET = Path('/run/hera/hp_panel_3/php.sock')


def docker(*args, check=True):
    result = subprocess.run(['docker', *args], capture_output=True, text=True, timeout=90)
    if check and result.returncode != 0:
        raise RuntimeError((args, result.returncode, result.stdout[-1000:], result.stderr[-1000:]))
    return result


def main():
    group = grp.getgrnam('hera-nginx')
    assert SOCKET.is_socket() and (SITE_ROOT / 'app' / 'index.php').is_file(), 'Site PHP-FPM runtime is not ready'
    for old in docker('ps', '-aq', '--filter', 'name=hera-ols-php-', check=False).stdout.split():
        docker('rm', '-f', old, check=False)
    shutil.rmtree(ROOT, ignore_errors=True)
    for path in (ROOT, ROOT / 'logs', ROOT / 'log'):
        path.mkdir(parents=True, exist_ok=True)
    htpasswd = ROOT / 'protect.htpasswd'
    htpasswd.write_text('tester:' + stagingauth.hash_password('Password123!') + '\n')
    htpasswd.chmod(0o644)
    ols.LOGS = ROOT / 'logs'
    model = dict(name='hp_panel_3', domain='selaras.example', socket=str(SOCKET), entry='/app/index.php',
                 cert=None, restore=None, staging=False, htpasswd=None, wordpress=False, redirects=[],
                 protect=[{'path': '/members', 'htpasswd': str(htpasswd)}], blocked_ips=[],
                 aliases=['www.selaras.example'])
    for relative, text in ols.render([model], ROOT).items():
        target = ROOT / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    for folder in (ROOT / 'logs', ROOT / 'log', ROOT / 'empty'):
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o777)
    name = 'hera-ols-php-' + secrets.token_hex(4)
    script = f"""set -e
getent group {group.gr_gid} >/dev/null || groupadd -g {group.gr_gid} hera-nginx
getent passwd hera-nginx >/dev/null || useradd -u 2500 -g {group.gr_gid} -M -s /usr/sbin/nologin hera-nginx
mkdir -p /run/hera-sites/swap
chmod 0777 /run/hera-sites /run/hera-sites/swap
cp {ROOT}/httpd_config.conf /usr/local/lsws/conf/httpd_config.conf
cd /usr/local/lsws && bin/lswsctrl start >/dev/null 2>&1
exec sleep 120"""
    container = docker('run', '-d', '--network', 'none', '--name', name,
                       '-v', f'{ROOT}:{ROOT}', '-v', f'{SOCKET.parent}:{SOCKET.parent}',
                       '-v', f'{SITE_ROOT / "app"}:/app:ro', '--entrypoint', 'sh', IMAGE, '-c', script).stdout.strip()
    try:
        time.sleep(2)
        for _ in range(80):
            probe = docker('exec', container, 'sh', '-c',
                           "curl -sS --max-time 3 -o /dev/null -H 'Host: selaras.example' http://127.0.0.1:18788/",
                           check=False)
            if probe.returncode == 0:
                break
            time.sleep(.25)
        else:
            logs = docker('exec', container, 'sh', '-c',
                          f'tail -50 {ROOT}/log/error.log; tail -50 {ROOT}/logs/hp_panel_3.error.log; tail -50 /usr/local/lsws/logs/error.log',
                          check=False).stdout
            raise RuntimeError('OLS PHP container did not start: ' + logs)

        def request(path, auth=None, host='selaras.example'):
            credential = f" -u '{auth}'" if auth else ''
            result = docker('exec', container, 'sh', '-c',
                            f"curl -sS --max-time 6 -D - -H 'Host: {host}'{credential} "
                            f"'http://127.0.0.1:18788{path}'", check=False)
            head, separator, rest = result.stdout.partition('\r\n\r\n')
            if not separator:
                head, _, rest = result.stdout.partition('\n\n')
            body = rest
            status = int(head.splitlines()[0].split()[1]) if head else 0
            return status, head, body.strip(), result.returncode, result.stderr

        try:
            status, head, body, rc, error = request('/')
            assert rc == 0 and status == 200, (rc, status, head, error, body[:500])
            data = json.loads(body)
            assert data.get('site') == 'selaras.example' and data.get('sapi') == 'fpm-fcgi' and data.get('php'), data
            status, head, body, rc, error = request('/', host='www.selaras.example')
            assert rc == 0 and status == 200 and json.loads(body)['site'] == 'selaras.example', (rc, status, error, body[:300])
            for path in ('/members', '/members/child'):
                status, head, _, rc, error = request(path)
                assert rc == 0 and status == 401 and 'Basic realm="Protected"' in head, (path, rc, status, head, error)
                status, _, _, rc, error = request(path, 'tester:salah')
                assert rc == 0 and status == 401, (path, rc, status, error)
                status, head, body, rc, error = request(path, 'tester:Password123!')
                assert rc == 0 and status == 200, (path, rc, status, head, error, body[:500])
                assert json.loads(body)['site'] == 'selaras.example', body[:300]
            status, _, _, rc, error = request('/resources/anything')
            assert rc == 0 and status == 403, (rc, status, error)
            print('PASS OpenLiteSpeed Docker to real PHP-FPM: JSON app, alias, directory auth forwarding and refusal')
        except BaseException:
            print('debug logs:', docker('exec', container, 'sh', '-c',
                                        f'tail -40 {ROOT}/logs/hp_panel_3.access.log; tail -40 {ROOT}/logs/hp_panel_3.error.log; tail -40 {ROOT}/log/error.log',
                                        check=False).stdout)
            raise
    finally:
        docker('rm', '-f', container, check=False)
        shutil.rmtree(ROOT, ignore_errors=True)


if __name__ == '__main__':
    main()
