"""Run OpenLiteSpeed in Docker against the lab site's real PHP-FPM socket and generic front controller."""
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
ROOT = Path('/var/lib/hera-lab/ols-php')
SITE_ROOT = Path('/var/lib/hera-lab/php/hp_panel_3')
VOLUME = Path('/srv/hera/sites/hp_panel_3')
SOCKET = Path('/run/hera/hp_panel_3/php.sock')


def docker(*args, check=True):
    result = subprocess.run(['docker', *args], capture_output=True, text=True, timeout=90)
    if check and result.returncode != 0:
        raise RuntimeError((args, result.returncode, result.stdout[-1000:], result.stderr[-1000:]))
    return result


def main():
    group = grp.getgrnam('hera-nginx')
    user = pwd.getpwnam('hp_panel_3')
    assert SOCKET.is_socket() and (SITE_ROOT / 'app' / 'front.php').is_file(), 'Site PHP-FPM runtime is not ready'
    for old in docker('ps', '-aq', '--filter', 'name=hera-ols-php-', check=False).stdout.split():
        docker('rm', '-f', old, check=False)
    shutil.rmtree(ROOT, ignore_errors=True)
    for path in (ROOT, ROOT / 'logs', ROOT / 'log'):
        path.mkdir(parents=True, exist_ok=True)
    htpasswd = ROOT / 'protect.htpasswd'
    htpasswd.write_text('tester:' + stagingauth.hash_password('Password123!') + '\n')
    htpasswd.chmod(0o644)
    ols.LOGS = ROOT / 'logs'
    suffix = secrets.token_hex(5)
    php_name = f'ols-{suffix}.php'
    txt_name = f'ols-{suffix}.txt'
    members = VOLUME / 'www' / f'members-{suffix}'
    create = os.geteuid() == 0
    fixtures = [VOLUME / 'www' / php_name, VOLUME / 'www' / txt_name]
    if create:
        assert (VOLUME / 'www').is_dir(), 'Site www folder is not ready'
        (VOLUME / 'www' / php_name).write_text("<?php echo json_encode(['site' => getenv('HERA_SITE'), 'php' => PHP_VERSION, 'sapi' => PHP_SAPI]);")
        (VOLUME / 'www' / txt_name).write_text('static-' + suffix)
        members.mkdir()
        (members / 'index.php').write_text("<?php echo json_encode(['protected' => true, 'uri' => $_SERVER['REQUEST_URI'] ?? '']);")
        for path in [*fixtures, members / 'index.php', members]:
            os.chown(path, user.pw_uid, user.pw_gid)
            path.chmod(0o644 if path.is_file() else 0o755)
        fixtures.append(members)
    model = dict(name='hp_panel_3', domain='selaras.example', socket=str(SOCKET),
                 gateway='/app/front.php', docroot='/data/www', fallback='404',
                 cert=None, restore=None, staging=False, htpasswd=None, redirects=[],
                 protect=[{'path': f'/members-{suffix}', 'htpasswd': str(htpasswd)}], blocked_ips=[],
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
            assert rc == 0 and status == 200 and body, (rc, status, head, error, body[:500])
            status, head, body, rc, error = request('/', host='www.selaras.example')
            assert rc == 0 and status == 200 and body, (rc, status, error, body[:300])
            status, head, body, rc, error = request('/' + php_name)
            assert rc == 0 and status == 200, (rc, status, head, error, body[:300])
            data = json.loads(body)
            assert data.get('site') == 'selaras.example' and data.get('sapi') == 'fpm-fcgi' and data.get('php'), data
            status, head, body, rc, error = request('/' + txt_name)
            assert rc == 0 and status == 200 and body == 'static-' + suffix, (rc, status, head, error, body[:300])
            status, _, _, rc, error = request('/missing-' + suffix)
            assert rc == 0 and status == 404, (rc, status, error)
            protected = '/members-' + suffix
            for path in (protected, protected + '/child'):
                status, head, _, rc, error = request(path)
                assert rc == 0 and status == 401 and 'Basic realm="Protected"' in head, (path, rc, status, head, error)
                status, _, _, rc, error = request(path, 'tester:salah')
                assert rc == 0 and status == 401, (path, rc, status, error)
            status, head, body, rc, error = request(protected, 'tester:Password123!')
            assert rc == 0 and status == 200, (rc, status, head, error, body[:500])
            data = json.loads(body)
            assert data == {'protected': True, 'uri': protected}, data
            status, head, body, rc, error = request(protected + '/child', 'tester:Password123!')
            assert rc == 0 and status == 404, (rc, status, head, error, body[:300])
            print('PASS OpenLiteSpeed Docker to real PHP-FPM: generic gateway, static/PHP routing, fallback and directory auth')
        except BaseException:
            print('debug logs:', docker('exec', container, 'sh', '-c',
                                        f'tail -40 {ROOT}/logs/hp_panel_3.access.log; tail -40 {ROOT}/logs/hp_panel_3.error.log; tail -40 {ROOT}/log/error.log',
                                        check=False).stdout)
            raise
    finally:
        docker('rm', '-f', container, check=False)
        shutil.rmtree(ROOT, ignore_errors=True)
        if create:
            for path in reversed(fixtures):
                try:
                    if path.is_dir():
                        shutil.rmtree(path)
                    else:
                        path.unlink(missing_ok=True)
                except OSError:
                    pass


if __name__ == '__main__':
    main()
