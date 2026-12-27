"""Run OpenLiteSpeed staging in Docker against the lab site's real PHP-FPM socket and generic front controller.

This complements `wsl-ols-staging.py` (no PHP-FPM: gateway 503) and `wsl-ols-php.py` (production site): here a valid
staging login must reach the real PHP application and the credential-free probe listener must serve it. Unlike Nginx,
OpenLiteSpeed staging never uses `X-Hera-Probe` on the public listener (the agent probes the separate listener), so the
test checks that an injected header never bypasses the login and that normal agent-style probes carry no header.
"""
from pathlib import Path
import grp
import json
import os
import pwd
import secrets
import shutil
import subprocess
import sys
import time

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / 'lab'))
import ols
import stagingauth

IMAGE = 'litespeedtech/openlitespeed@sha256:76ee2596f0ff936092932e872ec6813b5419c3d5dcc073d7a23c8c68c407fd29'
ROOT = Path('/var/lib/hera-lab/ols-staging-php')
SITE_ROOT = Path('/var/lib/hera-lab/php/hp_panel_3')
VOLUME = Path('/srv/hera/sites/hp_panel_3')
SOCKET = Path('/run/hera/hp_panel_3/php.sock')
PUBLIC_PORT = 18788
PROBE_PORT = 18789


def docker(*args, check=True):
    result = subprocess.run(['docker', *args], capture_output=True, text=True, timeout=90)
    if check and result.returncode != 0:
        raise RuntimeError((args, result.returncode, result.stdout[-1000:], result.stderr[-1000:]))
    return result


def main():
    group = grp.getgrnam('hera-nginx')
    user = pwd.getpwnam('hp_panel_3')
    assert SOCKET.is_socket() and (SITE_ROOT / 'app' / 'front.php').is_file(), 'Site PHP-FPM runtime is not ready'
    for old in docker('ps', '-aq', '--filter', 'name=hera-ols-staging-php-', check=False).stdout.split():
        docker('rm', '-f', old, check=False)
    shutil.rmtree(ROOT, ignore_errors=True)
    for path in (ROOT, ROOT / 'logs', ROOT / 'log'):
        path.mkdir(parents=True, exist_ok=True)
    ols.LOGS = ROOT / 'logs'
    suffix = secrets.token_hex(5)
    php_name = f'staging-{suffix}.php'
    txt_name = f'staging-{suffix}.txt'
    fixtures = [VOLUME / 'www' / php_name, VOLUME / 'www' / txt_name]
    if os.geteuid() == 0:
        assert (VOLUME / 'www').is_dir(), 'Site www folder is not ready'
        (VOLUME / 'www' / php_name).write_text(
            "<?php echo json_encode(["
            "'sapi' => PHP_SAPI, 'php' => PHP_VERSION, 'uri' => $_SERVER['REQUEST_URI'] ?? '', "
            "'probe' => $_SERVER['HTTP_X_HERA_PROBE'] ?? null, "
            "'auth' => $_SERVER['PHP_AUTH_USER'] ?? null]);")
        (VOLUME / 'www' / txt_name).write_text('static-staging-' + suffix)
        for path in fixtures:
            os.chown(path, user.pw_uid, user.pw_gid)
            path.chmod(0o644)
    htpasswd = ROOT / 'staging.htpasswd'
    htpasswd.write_text('staging:' + stagingauth.hash_password('StagingPass123!') + '\n')
    htpasswd.chmod(0o644)
    model = dict(name='hp_panel_3', domain='staging.selaras.example', socket=str(SOCKET),
                 gateway='/app/front.php', docroot='/data/www', fallback='404',
                 cert=None, restore=None, staging=True, htpasswd=str(htpasswd), redirects=[],
                 protect=[], blocked_ips=[], aliases=[])
    for relative, text in ols.render([model], ROOT).items():
        target = ROOT / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    for folder in (ROOT / 'logs', ROOT / 'log', ROOT / 'empty'):
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o777)
    name = 'hera-ols-staging-php-' + secrets.token_hex(4)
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
                           "curl -sS --max-time 3 -o /dev/null -H 'Host: staging.selaras.example' "
                           f"http://127.0.0.1:{PROBE_PORT}/", check=False)
            if probe.returncode == 0:
                break
            time.sleep(.25)
        else:
            logs = docker('exec', container, 'sh', '-c',
                          f'tail -50 {ROOT}/log/error.log; tail -50 {ROOT}/logs/hp_panel_3.error.log; tail -50 /usr/local/lsws/logs/error.log',
                          check=False).stdout
            raise RuntimeError('OpenLiteSpeed staging PHP container did not start: ' + logs)

        def request(path, port=PUBLIC_PORT, auth=None, headers=None):
            options = ''
            if auth:
                options += f" -u '{auth}'"
            for key, value in (headers or {}).items():
                options += f" -H '{key}: {value}'"
            result = docker('exec', container, 'sh', '-c',
                            f"curl -sS --max-time 6 -D - -H 'Host: staging.selaras.example'{options} "
                            f"'http://127.0.0.1:{port}{path}'", check=False)
            head, separator, rest = result.stdout.partition('\r\n\r\n')
            if not separator:
                head, _, rest = result.stdout.partition('\n\n')
            status = int(head.splitlines()[0].split()[1]) if head else 0
            return status, head, rest.strip(), result.returncode, result.stderr

        try:
            for path in ('/', '/' + php_name):
                status, head, _, rc, error = request(path)
                assert rc == 0 and status == 401 and 'Basic realm="Staging"' in head, (path, rc, status, head, error)
            status, head, _, rc, error = request('/' + php_name, auth='staging:salah')
            assert rc == 0 and status == 401 and 'Basic realm="Staging"' in head, (rc, status, head, error)
            secret_header = {'X-Hera-Probe': '0123456789abcdef0123456789abcdef'}
            status, head, _, rc, error = request('/' + php_name, headers=secret_header)
            assert rc == 0 and status == 401 and 'Basic realm="Staging"' in head, (rc, status, head, error)

            credential = 'staging:StagingPass123!'
            status, head, body, rc, error = request('/' + php_name, auth=credential)
            assert rc == 0 and status == 200 and body, (rc, status, head, error, body[:500])
            assert 'noindex, nofollow' in head.lower(), head
            data = json.loads(body)
            assert data.get('sapi') == 'fpm-fcgi' and data.get('php'), data
            assert data.get('uri') == '/' + php_name, data
            assert data.get('probe') is None, data

            status, head, body, rc, error = request('/' + php_name, auth=credential, headers={'X-Hera-Probe': 'bukan-rahasia'})
            assert rc == 0 and status == 200 and body, (rc, status, head, error, body[:300])
            data = json.loads(body)
            assert data.get('sapi') == 'fpm-fcgi', data

            status, _, body, rc, error = request('/' + txt_name, auth=credential)
            assert rc == 0 and status == 200 and body == 'static-staging-' + suffix, (rc, status, error, body[:300])

            status, head, body, rc, error = request('/' + php_name, port=PROBE_PORT)
            assert rc == 0 and status == 200 and body, (rc, status, head, error, body[:500])
            assert 'noindex, nofollow' in head.lower(), head
            data = json.loads(body)
            assert data.get('sapi') == 'fpm-fcgi' and data.get('uri') == '/' + php_name, data
            assert data.get('probe') is None, data

            print('PASS OpenLiteSpeed staging to real PHP-FPM: Basic auth 401/200, noindex, probe listener, header cannot bypass')
        except BaseException:
            print('debug logs:', docker('exec', container, 'sh', '-c',
                                        f'tail -40 {ROOT}/logs/hp_panel_3.access.log; tail -40 {ROOT}/logs/hp_panel_3.error.log; tail -40 {ROOT}/log/error.log',
                                        check=False).stdout)
            raise
    finally:
        docker('rm', '-f', container, check=False)
        shutil.rmtree(ROOT, ignore_errors=True)
        for path in reversed(fixtures):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


if __name__ == '__main__':
    main()
