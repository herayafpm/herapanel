"""OpenLiteSpeed frontend for the lab, rendered from the same site model as Nginx (web.panel_model).

PHP is reached over FastCGI on the per-site PHP-FPM socket, exactly like Nginx, so site isolation does not change:
the per-site systemd or Podman service stays the only thing that runs customer code. LSAPI and LSPHP are not used.

A configuration is written as a whole new revision, checked, and only then switched in with one atomic symlink swap.
If the check or the reload fails, the previous revision stays (or is put back). The rendered redirect, directory
protection, IP deny, per-site log and FastCGI configuration has been syntax-checked with the real `openlitespeed -t`
binary in Docker and exercised with a real OpenLiteSpeed runtime in Docker, including PHP-FPM site sockets; the
production systemd/VPS service and WordPress/static/staging routing are still untested: see deploy/OPENLITESPEED.md."""
import ipaddress
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

BIN = '/usr/local/lsws/bin/openlitespeed'
FRONTEND = 'hera-nginx'          # the unprivileged identity the web workers drop to (shared with Nginx)
LOGS = Path('/var/log/hera-sites')
PUBLIC, PROBE, SECURE = 18788, 18789, 18443
KEEP = 3

NAME = re.compile(r'[a-z][a-z0-9_]{0,31}')
DOMAIN = re.compile(r'[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?')
PATH = re.compile(r'/[A-Za-z0-9._~/@+-]+')
TOKEN = re.compile(r'[0-9a-f]{16,64}')
ASSET = r'^/(wp-includes|wp-content/themes)/.+\.(css|js|png|svg|webp|woff2|jpg|gif)$'


def safe(pattern, value, what):
    """Everything that ends up in a configuration file is checked first: a newline or brace here would let one
    value write a rule of its own."""
    if not isinstance(value, str) or not pattern.fullmatch(value) or '..' in value:
        raise ValueError(f'Unsafe {what}')
    return value


def vhost(model, root, probe=False):
    """One virtual host. A staging site has two: the public one asks for the login, the probe one (on its own
    loopback listener) does not, so the agent and the monitor never need a secret."""
    name = safe(NAME, model['name'], 'site name')
    host = safe(DOMAIN, model['domain'], 'domain')
    socket = safe(PATH, model['socket'], 'socket path')
    entry = Path(safe(PATH, model['entry'], 'entry path'))
    label = name + ('-probe' if probe else '')
    rules = []
    if model['restore']:
        # A restore in progress answers only to the agent's private header.
        rules += [f'RewriteCond %{{HTTP:X-Hera-Restore}} !^{safe(TOKEN, model["restore"], "restore token")}$',
                  'RewriteRule .* - [F]']
    locked = model['staging'] and not probe
    if locked and not model['htpasswd']:
        rules += ['RewriteRule .* - [F]']      # no credentials yet: closed, never open
    else:
        rules += ['RewriteRule ^/$ /index.php [L]']
        if model['wordpress']:
            rules += [f'RewriteCond %{{REQUEST_URI}} {ASSET}', 'RewriteRule .* - [L]']
        for rule in model.get('redirects', []):
            flag = 'R=301' if rule['status'] == 301 else 'R=302'
            if rule['from'].endswith('/*'):
                base = rule['from'][:-2]
                destination = rule['to'].rstrip('/') + '/$1'
                rules += [f'RewriteRule ^{re.escape(base)}/(.*)$ {destination} [{flag},L,QSA]']
            else:
                query = '' if '?' in rule['to'] else ',QSA'
                rules += [f"RewriteRule ^{re.escape(rule['from'])}$ {rule['to']} [{flag},L{query}]"]
        rules += ['RewriteRule .* - [F]']      # everything else, including a direct /index.php, is refused
    auth = noindex = ''
    realm = ''
    if locked and model['htpasswd']:
        realm = f'''realm hera-{name} {{
  userDB {{
    location {safe(PATH, str(model['htpasswd']), 'htpasswd path')}
  }}
}}
'''
        auth = f'  realm hera-{name}\n  authName Staging\n  required valid-user\n'
    protect = model.get('protect', [])
    protect_paths = []
    protect_auth = ''
    if protect:
        realm += f'''realm hera-protect-{name} {{
  userDB {{
    location {safe(PATH, str(protect[0]['htpasswd']), 'protect htpasswd path')}
  }}
}}
'''
        protect_paths = [item['path'] if item['path'] == '/' else safe(PATH, item['path'], 'protect path')
                         for item in protect]
        protect_auth = f'  realm hera-protect-{name}\n  authName Protected\n  required valid-user\n'
    protect_root = '/' in protect_paths
    if protect_paths and not locked:
        allowed = [f'RewriteRule ^{re.escape(path)}(?:/.*)?$ - [L]'
                   for path in sorted((item for item in protect_paths if item != '/'), key=len, reverse=True)]
        if allowed:
            rules = rules[:-1] + allowed + rules[-1:]
    access_control = ''
    if model.get('blocked_ips'):
        deny = ''.join(f'  deny {ipaddress.ip_network(value, strict=False)}\n'
                       for value in model['blocked_ips'])
        access_control = f'accessControl {{\n{deny}}}\n'
    if model['staging']:
        noindex = '  extraHeaders X-Robots-Tag: noindex, nofollow\n'
    ssl = ''
    if model['cert'] and not probe:
        cert = safe(PATH, str(model['cert']), 'certificate path')
        ssl = f'''vhssl {{
  keyFile {cert}/privkey.pem
  certFile {cert}/fullchain.pem
  certChain 1
}}
'''
    contexts = f'''context / {{
  location {entry.parent}/
  allowBrowse 1
{auth}{protect_auth if protect_root else ''}{noindex}}}
scriptHandler {{
  add fcgi:hera-{label} php
}}
'''
    if model['wordpress']:
        for part in ('wp-includes', 'wp-content/themes'):
            contexts += f'''context /{part}/ {{
  location /opt/hera/releases/wordpress/{part}/
  allowBrowse 1
{auth}{protect_auth if protect_root else ''}{noindex}}}
'''
    for path in protect_paths:
        if path == '/':
            continue
        contexts += f'''context {path} {{
  location {entry}
  allowBrowse 1
{protect_auth}{noindex}}}
'''
    return f'''docRoot {entry.parent}/
vhDomain {host}
enableGzip 0
enableBr 0
allowSymbolLink 0
{access_control}extprocessor hera-{label} {{
  type fcgi
  address UDS:/{socket}
  maxConns 3
  initTimeout 15
  retryTimeout 0
  persistConn 0
  respBuffer 0
  autoStart 0
}}
{realm}{ssl}rewrite {{
  enable 1
  rules <<<END_rules
{chr(10).join(rules)}
END_rules
}}
accesslog {LOGS / name}.access.log {{
  useServer 0
  rollingSize 0
  keepDays 7
  compressArchive 1
}}
errorlog {LOGS / name}.error.log {{
  useServer 0
  logLevel WARN
  rollingSize 0
  keepDays 7
  compressArchive 1
}}
{contexts}'''


def render(models, root):
    """Every file of one configuration revision, by path relative to the revision. Pure."""
    files, public, probe, secure = {}, [], [], []
    for model in models:
        name = safe(NAME, model['name'], 'site name')
        host = safe(DOMAIN, model['domain'], 'domain')
        domains = [host] + [safe(DOMAIN, item, 'alias') for item in model.get('aliases', [])]
        files[f'vhosts/{name}/vhconf.conf'] = vhost(model, root)
        for domain in domains:
            public.append((name, domain))
        if model['staging']:
            files[f'vhosts/{name}-probe/vhconf.conf'] = vhost(model, root, probe=True)
            for domain in domains:
                probe.append((name + '-probe', domain))
        else:
            for domain in domains:
                probe.append((name, domain))
        if model['cert']:
            for domain in domains:
                secure.append((name, domain, model['cert']))
    files['vhosts/hera-default/vhconf.conf'] = f'docRoot {root}/empty/\nenableGzip 0\nallowSymbolLink 0\n'
    members = [m['name'] for m in models] + [m['name'] + '-probe' for m in models if m['staging']] + ['hera-default']
    text = f'''serverName hera
user {FRONTEND}
group {FRONTEND}
priority 0
inMemBufSize 16M
swappingDir /run/hera-sites/swap
mime /usr/local/lsws/conf/mime.properties
indexFiles index.php
errorlog {root}/log/error.log {{
  logLevel WARN
  rollingSize 5M
  keepDays 7
}}
tuning {{
  maxConnections 256
  maxSSLConnections 128
}}
'''
    for name in members:
        text += f'''virtualhost {name} {{
  vhRoot {root}/vhosts/{name}/
  configFile {root}/vhosts/{name}/vhconf.conf
  allowSymbolLink 0
  enableScript 1
  restrained 1
}}
'''
    def listener(label, port, maps, tls=None):
        body = f'listener {label} {{\n  address 127.0.0.1:{port}\n  secure {1 if tls else 0}\n'
        if tls:
            body += f'  keyFile {tls}/privkey.pem\n  certFile {tls}/fullchain.pem\n'
        body += ''.join(f'  map {n} {h}\n' for n, h in maps)
        return body + '  map hera-default *\n}\n'
    text += listener('hera-public', PUBLIC, public)
    text += listener('hera-probe', PROBE, probe)
    if secure:
        # OpenLiteSpeed wants a default certificate on a secure listener; the first site's stands in. A visitor who
        # asks for an unknown name sees that site's certificate: a difference from Nginx, which refuses the handshake.
        text += listener('hera-secure', SECURE, [(n, h) for n, h, _ in secure], tls=secure[0][2])
    files['httpd_config.conf'] = text
    return files


def write(path, text, gid):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o640)
    with os.fdopen(fd, 'w') as out:
        if gid is not None:
            os.fchown(out.fileno(), 0, gid)
        os.fchmod(out.fileno(), 0o640)
        out.write(text)
        out.flush()
        os.fsync(out.fileno())


UNIT = '''[Unit]
Description=Hera lab loopback frontend (OpenLiteSpeed)
[Service]
RuntimeDirectory=hera-sites hera-sites/swap
ExecStartPre={bin} -t -c {config}
ExecStart={bin} -n -c {config}
ExecReload=/bin/kill -USR1 $MAINPID
ProtectSystem=strict
ProtectHome=yes
InaccessiblePaths=/srv/hera/sites {base}/homes {base}/php
ReadWritePaths={root}/log
PrivateTmp=yes
PrivateDevices=yes
NoNewPrivileges=yes
CapabilityBoundingSet=CAP_SETUID CAP_SETGID CAP_CHOWN CAP_DAC_OVERRIDE
RestrictAddressFamilies=AF_INET AF_UNIX
Restart=on-failure
[Install]
WantedBy=multi-user.target
'''


def apply(base, units, sites, private=None):
    """Write a new revision, check it, switch to it, reload. The previous revision comes back if anything fails."""
    import web
    models = [web.panel_model(site, private) for site in sites]
    root = Path(base) / 'ols'
    for folder in ('revisions', 'log', 'empty'):
        (root / folder).mkdir(parents=True, exist_ok=True)
    gid = None
    try:
        import pwd
        gid = pwd.getpwnam(FRONTEND).pw_gid
    except KeyError:
        pass
    revision = root / 'revisions' / str(time.time_ns())
    revision.mkdir(mode=0o750)
    try:
        for relative, text in render(models, revision).items():
            target = revision / relative
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
            write(target, text, gid)
        config = revision / 'httpd_config.conf'
        subprocess.run([BIN, '-t', '-c', str(config)], check=True, timeout=60)
    except BaseException:
        shutil.rmtree(revision, ignore_errors=True)
        raise
    current = root / 'current'
    previous = os.readlink(current) if current.is_symlink() else None

    def point(target):
        temp = root / 'current.new'
        temp.unlink(missing_ok=True)
        os.symlink(target, temp)
        os.replace(temp, current)
    unit = Path(units) / 'hera-sites.service'
    point(str(revision))
    try:
        unit.write_text(UNIT.format(bin=BIN, config=current / 'httpd_config.conf', base=base, root=root))
        for args in (('daemon-reload',), ('enable', 'hera-sites.service'), ('reload-or-restart', 'hera-sites.service')):
            subprocess.run(['systemctl', *args], check=True)
    except BaseException:
        if previous:
            point(previous)
            subprocess.run(['systemctl', 'reload-or-restart', 'hera-sites.service'], check=False)
        else:
            current.unlink(missing_ok=True)
        shutil.rmtree(revision, ignore_errors=True)
        raise
    revisions = sorted((p for p in (root / 'revisions').iterdir() if p.is_dir()), key=lambda p: p.name)
    for old in revisions[:-KEEP]:
        if str(old) != os.readlink(current):
            shutil.rmtree(old, ignore_errors=True)
