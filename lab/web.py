"""Local-only Nginx frontend and minimal PHP-FPM filesystem for the lab."""
import os
import pwd
import re
import subprocess
import tempfile
import threading
from pathlib import Path

import aliases
import dirprotect
import ipblock
import phpconfig
import redirects
import routing
import sysinfo

frontend = 'hera-nginx'
address = '127.0.0.1:18787'
FPM_BINARIES = {'8.2': '/usr/sbin/php-fpm8.2', '8.3': '/usr/sbin/php-fpm8.3', '8.4': '/usr/sbin/php-fpm8.4', '8.5': '/usr/sbin/php-fpm8.5'}
PHP_EXTENSIONS = {'8.2': '/usr/lib/php/20220829', '8.3': '/usr/lib/php/20230831', '8.4': '/usr/lib/php/20240924', '8.5': '/usr/lib/php/20250925'}
# useradd fails when another process holds /etc/passwd, so agent threads take turns.
account_lock = threading.Lock()


def prepare_root(base, site, names, settings=None):
    settings = phpconfig.validate(settings) if settings is not None else phpconfig.defaults()
    fpm = FPM_BINARIES[settings['version']]
    extensions = PHP_EXTENSIONS[settings['version']]
    root = base / 'php' / site['linux_user']
    for folder in ('tmp', 'proc', 'dev', 'run/fpm', 'run/db', 'data', 'etc', 'app'):
        (root / folder).mkdir(parents=True, exist_ok=True)
    (root / 'tmp').chmod(0o1777)
    modules = 'mysqlnd mysqli pdo pdo_mysql mbstring ctype fileinfo iconv tokenizer dom xml simplexml xmlreader xmlwriter exif'.split()
    limits = sysinfo.php_limits()
    has_opcache = (Path(extensions) / 'opcache.so').is_file()
    cache = (f'zend_extension=/opcache.so\n' if has_opcache else '') + f'''opcache.enable=1
opcache.memory_consumption={limits['opcache_mb']}
opcache.interned_strings_buffer={limits['interned_mb']}
opcache.max_accelerated_files={limits['max_files']}
opcache.validate_timestamps=1
opcache.revalidate_freq=2
opcache.jit_buffer_size=0
'''
    (root / 'etc/php.ini').write_text(cache + 'date.timezone=UTC\nlog_errors=On\nerror_log=/data/php-errors.log\n' +
        ''.join(f'extension=/{mod}.so\n' for mod in modules))
    extra_modules = ['opcache'] if has_opcache else []
    for module in [m + '.so' for m in modules + extra_modules]:
        subprocess.run(['install', '-m644', extensions + '/' + module, root / module], check=True)
    (root / 'app/check.php').write_bytes(Path(__file__).with_name('check.php').read_bytes())
    (root / 'app/front.php').write_bytes(Path(__file__).with_name('front.php').read_bytes())
    libs = subprocess.check_output(['ldd', fpm, *(str(root / (m + '.so')) for m in modules + extra_modules)], text=True)
    paths = [part for part in libs.split() if part.startswith('/') and not part.endswith(':')]
    for path in [fpm, '/usr/share/zoneinfo/UTC', *set(paths)]:
        subprocess.run(['install', '-D', '-m755', path, root / path[1:]], check=True)
    (root / 'etc/fpm.conf').write_text(f"""[global]
daemonize = no
error_log = /tmp/fpm.log
[site]
listen = /run/fpm/php.sock
listen.mode = 0666
pm = ondemand
pm.max_children = {limits['max_children']}
pm.process_idle_timeout = 15s
pm.max_requests = 200
request_terminate_timeout = 15s
security.limit_extensions = .php
env[HERA_DB] = {site['database']}
env[HERA_PEERS] = {','.join(n for n in names if n != site['database']) or ','}
env[HERA_SITE] = {site['site']}
env[HERA_RUNTIME] = {site['backend']}
{phpconfig.fpm_lines(settings)}php_admin_flag[display_errors] = off
php_admin_flag[expose_php] = off
""")
    return root


def install_front(base, name):
    """Install the shared generic front controller into an existing site runtime root."""
    if not isinstance(name, str) or re.fullmatch(r'hp_panel_[1-9][0-9]{0,11}', name) is None:
        raise ValueError('Identitas situs tidak valid.')
    folder = Path(base) / 'php' / name / 'app'
    if folder.is_symlink() or not folder.is_dir():
        return False
    target = folder / 'front.php'
    data = Path(__file__).with_name('front.php').read_bytes()
    if target.is_symlink():
        target.unlink()
    elif target.is_file():
        try:
            info = target.stat()
            if target.read_bytes() == data and info.st_uid == 0 and info.st_mode & 0o022 == 0 \
                    and info.st_mode & 0o044 == 0o044:
                return True
        except OSError:
            pass
    fd, temporary = tempfile.mkstemp(prefix='.front-', dir=folder)
    try:
        os.fchmod(fd, 0o644)
        with os.fdopen(fd, 'wb') as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
    return True


def refresh_php_config(base, site, settings):
    """Rewrite the PHP-FPM pool values in a site root; the caller rebuilds or restarts the runtime."""
    settings = phpconfig.validate(settings)
    path = Path(base) / 'php' / site['linux_user'] / 'etc/fpm.conf'
    if path.is_symlink() or not path.is_file():
        raise ValueError('Konfigurasi pool PHP situs tidak ditemukan.')
    text = path.read_text()
    values = {'memory_limit': f"{settings['memory_limit']}M",
              'upload_max_filesize': f"{settings['upload_max_filesize']}M",
              'post_max_size': f"{settings['post_max_size']}M",
              'max_execution_time': str(settings['max_execution_time'])}
    for key, value in values.items():
        pattern = re.compile(rf'(?m)^php_admin_value\[{re.escape(key)}\] = .*$')
        line = f'php_admin_value[{key}] = {value}'
        if pattern.search(text):
            text = pattern.sub(lambda _match: line, text, count=1)
        else:
            text = text.rstrip('\n') + '\n' + line + '\n'
    path.write_text(text)


def sockets(sites, suffix="lab"):
    with account_lock:
        try:
            user = pwd.getpwnam(frontend)
        except KeyError:
            subprocess.run(['useradd', '--system', '-U', '-M', '-s', '/usr/sbin/nologin', frontend], check=True)
            user = pwd.getpwnam(frontend)
    if user.pw_uid == 0 or user.pw_shell != '/usr/sbin/nologin':
        raise ValueError('Unexpected frontend user')
    rules = Path(f'/etc/tmpfiles.d/hera-{suffix}.conf')
    rules.write_text(''.join(
        f"d {Path(s['socket']).parent} 0710 {s['linux_user']} {frontend} -\n" for s in sites))
    subprocess.run(['systemd-tmpfiles', '--create', rules], check=True)


def stagingauth_map(site):
    """Staging sites ask for a login unless the request carries the probe secret."""
    import stagingauth
    if not stagingauth.htpasswd(site['linux_user']).exists():
        return ''
    return f'    map $http_x_hera_probe $hera_auth_{site["linux_user"]} {{ "{stagingauth.probe_key()}" off; default "Staging"; }}\n'


def stagingauth_rules(site):
    import stagingauth
    file = stagingauth.htpasswd(site['linux_user'])
    if not file.exists():
        return 'return 403;'    # no credentials yet: closed, never open
    return (f'auth_basic $hera_auth_{site["linux_user"]};\n        auth_basic_user_file {file};\n'
            '        add_header X-Robots-Tag "noindex, nofollow" always;')


def panel_model(site, private=None):
    """What a frontend needs to know about one panel site. Both Nginx and OpenLiteSpeed render from this, so the
    two cannot disagree about the generic PHP gateway, document root, fallback, certificates, restore guard
    or staging login."""
    import siteops
    import public_site
    import stagingauth
    version = siteops.active(site['linux_user'])
    docroot = f'/data/.hera-releases/{version}' if version else '/data/www'
    cert = public_site.certificate(site)
    htpasswd = stagingauth.htpasswd(site['linux_user'])
    try:
        redirect_rules = redirects.load(site['linux_user'])
    except (OSError, ValueError):
        redirect_rules = []
    try:
        protect_config = dirprotect.load(site['linux_user'])
    except (OSError, ValueError):
        protect_config = dirprotect.empty()
    protect = []
    if protect_config['paths'] and protect_config['users']:
        htpasswd = dirprotect.htpasswd(site['linux_user'])
        if htpasswd.is_file():
            protect = [dict(path=path, htpasswd=str(htpasswd)) for path in protect_config['paths']]
    try:
        blocked_ips = ipblock.load(site['linux_user'])
    except (OSError, ValueError):
        blocked_ips = []
    try:
        host_aliases = aliases.load(site['linux_user'], site['domain'])
    except (OSError, ValueError):
        host_aliases = []
    try:
        fallback = routing.load(site['linux_user'])
    except (OSError, ValueError):
        fallback = routing.NONE
    return dict(name=site['linux_user'], domain=site['domain'], socket=site['socket'],
                gateway='/app/front.php', docroot=docroot, fallback=fallback,
                cert=cert if (cert/'fullchain.pem').exists() else None,
                restore=private[1] if private and site['linux_user'] == private[0] else None,
                staging=bool(site.get('staging')), htpasswd=htpasswd if htpasswd.exists() else None,
                redirects=redirect_rules, protect=protect, blocked_ips=blocked_ips, aliases=host_aliases)


def frontend_for(base, units, sites, panel=False, private=None):
    """Write and load the configuration of the web server this installation chose."""
    import webserver
    if panel and webserver.name() == 'openlitespeed':
        import ols
        return ols.apply(base, units, sites, private)
    return nginx(base, units, sites, panel=panel, private=private)


def nginx(base, units, sites, panel=False, private=None):
    address = "127.0.0.1:18788" if panel else "127.0.0.1:18787"
    config = base / ('sites.conf' if panel else 'nginx.conf')
    body = """daemon off;
worker_processes 1;
pid /run/hera-nginx/nginx.pid;
error_log stderr;
events { worker_connections 256; }
http {
    access_log off;
    include /etc/nginx/mime.types;
    server_tokens off;
    client_body_temp_path /run/hera-nginx/body;
    fastcgi_temp_path /run/hera-nginx/fcgi;
    proxy_temp_path /run/hera-nginx/proxy;
    uwsgi_temp_path /run/hera-nginx/uwsgi;
    scgi_temp_path /run/hera-nginx/scgi;
""" + f"    server {{ listen {address} default_server; return 404; }}\n"
    for site in sites:
        if panel:
            model = panel_model(site, private)
            gateway, cert = model['gateway'], model['cert']
            docroot, fallback = model['docroot'], model['fallback']
            server_names = ' '.join([site['domain']] + list(model.get('aliases', [])))
            https = ''
            if cert:
                https = f'''listen 127.0.0.1:18443 ssl;
        ssl_certificate {cert}/fullchain.pem;
        ssl_certificate_key {cert}/privkey.pem;
        ssl_protocols TLSv1.2 TLSv1.3;'''
            guard = ''
            if model['restore']:
                secret = model['restore']
                guard = f'if ($http_x_hera_restore != "{secret}") {{ return 503; }}'
            hide = '            fastcgi_param HTTP_X_HERA_RESTORE "";\n'
            redirect_locations = ''
            for rule in model.get('redirects', []):
                if rule['from'].endswith('/*'):
                    prefix_base = rule['from'][:-2]
                    destination = rule['to'].rstrip('/') + '/$1'
                    flag = 'permanent' if rule['status'] == 301 else 'redirect'
                    redirect_locations += (
                        f'        location ^~ {prefix_base}/ {{\n'
                        f'            rewrite ^{re.escape(prefix_base)}/(.*)$ {destination} {flag};\n'
                        f'        }}\n'
                    )
                    continue
                suffix = '' if '?' in rule['to'] else '$is_args$args'
                redirect_locations += (
                    f'        location = {rule["from"]} {{ return {rule["status"]} {rule["to"]}{suffix}; }}\n'
                )
            protect_root = False
            for rule in model.get('protect', []):
                auth = (f'auth_basic "Hera Panel";\n'
                        f'            auth_basic_user_file {rule["htpasswd"]};')
                if rule['path'] == '/':
                    protect_root = True
                    guard += '\n        ' + auth.replace('            ', '        ')
                    continue
                locations = ''
                for location in (f'location = {rule["path"]}',
                                 f'location ^~ {rule["path"]}/'):
                    locations += f'''        {location} {{
            {auth}
            include /etc/nginx/fastcgi_params;
            fastcgi_param SCRIPT_FILENAME {gateway};
            fastcgi_param HERA_DOCROOT {docroot};
            fastcgi_param HERA_FALLBACK {fallback};
{hide}            fastcgi_pass unix:{site["socket"]};
        }}
'''
                redirect_locations += locations
            if model.get('blocked_ips'):
                redirect_locations = ''.join(
                    f'        deny {address};\n' for address in model['blocked_ips']
                ) + redirect_locations
            if site.get('staging'):
                guard += '\n        ' + stagingauth_rules(site)
                hide += '            fastcgi_param HTTP_X_HERA_PROBE "";\n'
                body += stagingauth_map(site)
            body += f'''    server {{
        {https}
        listen {address};
        server_name {server_names};
        access_log /var/log/hera-sites/{site['linux_user']}.access.log combined;
        error_log /var/log/hera-sites/{site['linux_user']}.error.log warn;
        {guard}
{redirect_locations}        location / {{
            include /etc/nginx/fastcgi_params;
            fastcgi_param SCRIPT_FILENAME {gateway};
            fastcgi_param HERA_DOCROOT {docroot};
            fastcgi_param HERA_FALLBACK {fallback};
{hide}            fastcgi_pass unix:{site['socket']};
        }}
    }}
'''
            continue
        entry = '/data/www/public/index.php' if site['site'] == 'laravel' else '/data/www/index.php'
        app = ''
        if (Path(site['volume']) / 'www').is_dir():
            app = f"""        location = / {{
            include /etc/nginx/fastcgi_params;
            fastcgi_param SCRIPT_FILENAME {entry};
            fastcgi_pass unix:{site['socket']};
        }}
"""
            if site['site'] != 'laravel':
                app += f"""        location ~ ^/(wp-includes|wp-content/themes)/.+[.](css|js|png|svg|webp|woff2|jpg|gif)$ {{
            root /var/cache/hera-apps/wordpress;
            disable_symlinks on;
        }}
"""
        probe = '/__hera' if app else '/'
        body += f"""    server {{
        listen {address};
        server_name {site['site']}.hera.test;
{app}        location = {probe} {{
            include /etc/nginx/fastcgi_params;
            fastcgi_param SCRIPT_FILENAME /app/index.php;
            fastcgi_pass unix:{site['socket']};
        }}
        location / {{ return 404; }}
    }}
"""
    if panel and '18443 ssl;' in body:
        body += '    server { listen 127.0.0.1:18443 ssl default_server; ssl_reject_handshake on; return 404; }\n'
    service = 'hera-sites' if panel else 'hera-nginx'
    body = body.replace('/run/hera-nginx/', '/run/' + service + '/')
    unit = service + '.service'
    if panel:
        runtime = Path('/run/hera-sites')
        subprocess.run(['install','-d','-o',frontend,'-g',frontend,runtime],check=True)
        candidate = config.with_suffix('.new')
        fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o640)
        with os.fdopen(fd, 'w') as out:
            os.fchown(out.fileno(), 0, pwd.getpwnam(frontend).pw_gid)
            os.fchmod(out.fileno(), 0o640)
            out.write(body + '}\n')
            out.flush()
            os.fsync(out.fileno())
        subprocess.run(['runuser','-u',frontend,'--','nginx','-t','-e','stderr','-c',candidate],check=True)
        candidate.replace(config)
        directory = os.open(config.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    else:
        candidate = config.with_suffix('.new')
        fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o640)
        with os.fdopen(fd, 'w') as out:
            os.fchmod(out.fileno(), 0o640)
            out.write(body + '}\n')
            out.flush()
            os.fsync(out.fileno())
        candidate.replace(config)
        directory = os.open(config.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    log_paths = 'ReadWritePaths=/var/log/hera-sites\n' if panel else ''
    (units / unit).write_text(f"""[Unit]
Description=Hera lab loopback frontend
[Service]
User={frontend}
Group={frontend}
RuntimeDirectory={service}
ExecReload=/bin/kill -HUP $MAINPID
ExecStartPre=/usr/sbin/nginx -e stderr -t -c {config}
ExecStart=/usr/sbin/nginx -e stderr -c {config}
ProtectSystem=strict
ProtectHome=yes
InaccessiblePaths=/srv/hera/sites {base}/homes {base}/php
{log_paths}PrivateTmp=yes
PrivateDevices=yes
NoNewPrivileges=yes
CapabilityBoundingSet=
RestrictAddressFamilies=AF_INET AF_UNIX
Restart=on-failure
[Install]
WantedBy=multi-user.target
""")
    for args in [('daemon-reload',), ('enable', unit), ('reload-or-restart' if panel else 'restart', unit)]:
        subprocess.run(['systemctl', *args], check=True)
