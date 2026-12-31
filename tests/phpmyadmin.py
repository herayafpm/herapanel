"""Rendered configuration checks for the optional loopback phpMyAdmin service."""
from pathlib import Path
import socket
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import phpmyadmin


secret = 'a' * 32
php = phpmyadmin.render_php(secret)
assert f"$cfg['blowfish_secret'] = '{secret}';" in php
assert "$cfg['Servers'][$i]['auth_type'] = 'cookie';" in php
assert "$cfg['Servers'][$i]['socket'] = '/run/hera-db/mariadb.sock';" in php
assert "$cfg['Servers'][$i]['AllowNoPassword'] = false;" in php
assert "$cfg['Servers'][$i]['AllowRoot'] = false;" in php
assert "$cfg['TempDir'] = '/var/lib/hera-phpmyadmin/tmp';" in php
nginx = phpmyadmin.render_nginx()
assert 'listen 127.0.0.1:19444;' in nginx and 'root /usr/share/phpmyadmin;' in nginx
assert 'fastcgi_pass unix:/run/hera-phpmyadmin-php/phpmyadmin.sock;' in nginx
assert 'location ^~ /setup/ { return 404; }' in nginx and 'location ~ /\\. { return 404; }' in nginx
fpm = phpmyadmin.render_fpm()
assert 'user = hera-phpmyadmin' in fpm and 'listen = /run/hera-phpmyadmin-php/phpmyadmin.sock' in fpm
assert 'php_admin_flag[display_errors] = off' in fpm
php_unit, web_unit = phpmyadmin.render_units()
assert 'ExecStart=/usr/sbin/php-fpm8.3 --nodaemonize --fpm-config /etc/hera-phpmyadmin/php-fpm.conf' in php_unit
assert 'RuntimeDirectory=hera-phpmyadmin-php' in php_unit and 'ReadWritePaths=/var/lib/hera-phpmyadmin' in php_unit
assert 'User=hera-phpmyadmin' in web_unit and 'RuntimeDirectory=hera-phpmyadmin-nginx' in web_unit
old_socket = phpmyadmin.SOCKET
with tempfile.TemporaryDirectory() as folder:
    phpmyadmin.SOCKET = str(Path(folder) / 'missing.sock')
    try:
        phpmyadmin.wait_ready(timeout=0)
    except RuntimeError:
        pass
    else:
        raise AssertionError('wait_ready must reject a missing socket')
    if hasattr(socket, 'AF_UNIX'):
        path = Path(folder) / 'pma.sock'
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            server.bind(str(path))
            phpmyadmin.SOCKET = str(path)
            phpmyadmin.wait_ready(timeout=1)
        except OSError:
            pass
        finally:
            server.close()
phpmyadmin.SOCKET = old_socket
print('phpmyadmin config OK')
