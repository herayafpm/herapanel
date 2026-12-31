"""Optional loopback phpMyAdmin service using the local MariaDB socket and cookie authentication."""
import grp
import os
import pwd
import secrets
import subprocess
import tempfile
import time
from pathlib import Path

import sysinfo

ROOT = Path('/var/lib/hera-phpmyadmin')
CONFIG = Path('/etc/hera-phpmyadmin')
PMA = Path('/usr/share/phpmyadmin')
PMA_CONFIG = Path('/etc/phpmyadmin/config.inc.php')
READY = Path('/var/lib/hera-agent/phpmyadmin.ready')
UNITS = Path('/etc/systemd/system')
USER = 'hera-phpmyadmin'
FPM = '/usr/sbin/php-fpm8.3'
SOCKET = '/run/hera-phpmyadmin-php/phpmyadmin.sock'


def run(*args, check=True):
    return subprocess.run(args, check=check, capture_output=True, text=True, timeout=30)


def write(path, text, mode, gid=0):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        os.fchown(fd, 0, gid)
        os.fchmod(fd, mode)
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def user():
    try:
        account = pwd.getpwnam(USER)
    except KeyError:
        run('useradd', '--system', '-U', '-M', '-d', str(ROOT), '-s', '/usr/sbin/nologin', USER)
        account = pwd.getpwnam(USER)
    if account.pw_uid == 0 or account.pw_dir != str(ROOT):
        raise ValueError('Akun phpMyAdmin tidak valid.')
    return account


def render_php(secret):
    return f"""<?php
declare(strict_types=1);
$cfg['blowfish_secret'] = '{secret}';
$i = 0;
$i++;
$cfg['Servers'][$i]['auth_type'] = 'cookie';
$cfg['Servers'][$i]['host'] = 'localhost';
$cfg['Servers'][$i]['socket'] = '/run/hera-db/mariadb.sock';
$cfg['Servers'][$i]['compress'] = false;
$cfg['Servers'][$i]['AllowNoPassword'] = false;
$cfg['Servers'][$i]['AllowRoot'] = false;
$cfg['TempDir'] = '{ROOT}/tmp';
$cfg['CheckConfigurationPermissions'] = false;
$cfg['LoginCookieValidity'] = 1800;
$cfg['UploadDir'] = '';
$cfg['SaveDir'] = '';
"""


def render_nginx():
    return """daemon off;
worker_processes 1;
pid /run/hera-phpmyadmin-nginx/nginx.pid;
error_log stderr;
events { worker_connections 128; }
http {
    include /etc/nginx/mime.types;
    access_log off;
    server_tokens off;
    client_body_temp_path /run/hera-phpmyadmin-nginx/body;
    fastcgi_temp_path /run/hera-phpmyadmin-nginx/fcgi;
    proxy_temp_path /run/hera-phpmyadmin-nginx/proxy;
    uwsgi_temp_path /run/hera-phpmyadmin-nginx/uwsgi;
    scgi_temp_path /run/hera-phpmyadmin-nginx/scgi;
    server {
        listen 127.0.0.1:19444;
        server_name localhost 127.0.0.1;
        root /usr/share/phpmyadmin;
        index index.php;
        client_max_body_size 64m;
        add_header X-Content-Type-Options nosniff always;
        add_header X-Frame-Options SAMEORIGIN always;
        add_header Referrer-Policy no-referrer always;
        location ^~ /setup/ { return 404; }
        location ^~ /test/ { return 404; }
        location ~ /\\. { return 404; }
        location / { try_files $uri $uri/ /index.php?$query_string; }
        location ~ \\.php$ {
            try_files $uri =404;
            include /etc/nginx/fastcgi_params;
            fastcgi_param SCRIPT_FILENAME $document_root$fastcgi_script_name;
            fastcgi_param HTTPS off;
            fastcgi_pass unix:""" + SOCKET + """;
        }
    }
}
"""


def render_fpm():
    return f"""[global]
daemonize = no
error_log = syslog
syslog.ident = hera-phpmyadmin

[phpmyadmin]
user = {USER}
group = {USER}
listen = {SOCKET}
listen.owner = {USER}
listen.group = {USER}
listen.mode = 0600
pm = ondemand
pm.max_children = {2 if sysinfo.light() else 4}
pm.process_idle_timeout = 20s
clear_env = yes
php_admin_value[session.save_path] = {ROOT}/sessions
php_admin_value[upload_tmp_dir] = {ROOT}/tmp
php_admin_flag[display_errors] = off
php_admin_flag[expose_php] = off
php_admin_value[memory_limit] = 128M
"""


def render_units():
    php = f"""[Unit]
Description=Hera phpMyAdmin PHP runtime
After=hera-db.service
Wants=hera-db.service
[Service]
ExecStart={FPM} --nodaemonize --fpm-config {CONFIG}/php-fpm.conf
RuntimeDirectory=hera-phpmyadmin-php
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths={ROOT}
PrivateTmp=yes
NoNewPrivileges=yes
Restart=on-failure
RestartSec=2
[Install]
WantedBy=multi-user.target
"""
    web = f"""[Unit]
Description=Hera phpMyAdmin loopback web
Wants=hera-phpmyadmin-php.service
After=network.target hera-phpmyadmin-php.service
[Service]
User={USER}
Group={USER}
ExecStartPre=/usr/sbin/nginx -t -e stderr -c {CONFIG}/nginx.conf
ExecStart=/usr/sbin/nginx -e stderr -c {CONFIG}/nginx.conf
RuntimeDirectory=hera-phpmyadmin-nginx
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
NoNewPrivileges=yes
Restart=on-failure
[Install]
WantedBy=multi-user.target
"""
    return php, web


def wait_ready(timeout=15.0):
    deadline = time.monotonic() + timeout
    while not Path(SOCKET).is_socket():
        if time.monotonic() >= deadline:
            raise RuntimeError('Socket phpMyAdmin belum siap.')
        time.sleep(0.05)


def ensure():
    if not (PMA / 'index.php').is_file() or not Path(FPM).is_file():
        READY.unlink(missing_ok=True)
        return False
    account = user()
    group = grp.getgrgid(account.pw_gid)
    for folder in (ROOT, ROOT / 'tmp', ROOT / 'sessions'):
        folder.mkdir(mode=0o700, exist_ok=True)
        os.chown(folder, account.pw_uid, account.pw_gid)
        folder.chmod(0o700)
    secret_path = CONFIG / 'blowfish'
    CONFIG.mkdir(mode=0o755, parents=True, exist_ok=True)
    if not secret_path.is_file() or len(secret_path.read_text().strip()) != 32:
        write(secret_path, secrets.token_hex(16), 0o600)
    secret = secret_path.read_text().strip()
    php_config = render_php(secret)
    nginx_config = render_nginx()
    fpm_config = render_fpm()
    php_unit, web_unit = render_units()
    write(CONFIG / 'nginx.conf', nginx_config, 0o644)
    write(CONFIG / 'php-fpm.conf', fpm_config, 0o644)
    write(UNITS / 'hera-phpmyadmin-php.service', php_unit, 0o644)
    write(UNITS / 'hera-phpmyadmin.service', web_unit, 0o644)
    PMA_CONFIG.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    write(PMA_CONFIG, php_config, 0o640, group.gr_gid)
    run('systemctl', 'daemon-reload')
    for unit in ('hera-phpmyadmin-php.service', 'hera-phpmyadmin.service'):
        run('systemctl', 'enable', unit)
        run('systemctl', 'restart', unit)
    run('systemctl', 'is-active', '--quiet', 'hera-phpmyadmin-php.service')
    run('systemctl', 'is-active', '--quiet', 'hera-phpmyadmin.service')
    wait_ready()
    READY.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    READY.write_text('http://127.0.0.1:19444/\n')
    READY.chmod(0o644)
    return True


def stop_ready():
    READY.unlink(missing_ok=True)
