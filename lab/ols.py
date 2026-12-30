"""OpenLiteSpeed frontend for the lab, rendered from the same site model as Nginx (web.panel_model).

Every request is rewritten to the generic PHP front controller (/app/front.php) reached over FastCGI on the
per-site PHP-FPM socket. The document root and fallback are passed as request environment variables; static
files, PHP scripts and fallback routing are handled identically by lab/front.php with the same isolation.
The production systemd/VPS service and staging login are still untested: see deploy/OPENLITESPEED.md."""
import ipaddress
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

BIN = '/usr/local/lsws/bin/openlitespeed'
LSWS_ROOT = Path('/usr/local/lsws')
GATEWAY_DIR = Path('/app')       # host path checked by OpenLiteSpeed before FastCGI; PHP-FPM sees it in its chroot
FRONTEND = 'hera-nginx'          # the unprivileged identity the web workers drop to (shared with Nginx)
LOGS = Path('/var/log/hera-sites')
PUBLIC, PROBE, SECURE = 18788, 18789, 18443
KEEP = 3


def default_config():
    """OpenLiteSpeed reads its active config from its installed default path (runtime ignores -c)."""
    return LSWS_ROOT / 'conf' / 'httpd_config.conf'


def prepare_lsws(gid=None):
    """Create OLS runtime/log directories and make them writable by the frontend group."""
    for folder in ('logs', 'cgid', 'autoupdate', 'tmp'):
        path = LSWS_ROOT / folder
        path.mkdir(parents=True, exist_ok=True)
        try:
            os.chown(path, 0, gid) if gid is not None else None
        except OSError:
            pass
        path.chmod(0o775)
    log = LSWS_ROOT / 'logs' / 'error.log'
    log.touch(exist_ok=True)
    try:
        os.chown(log, 0, gid) if gid is not None else None
    except OSError:
        pass
    log.chmod(0o660)

def prepare_gateway(gid=None):
    """Expose lab/front.php at the /app host path OpenLiteSpeed checks for rewritten /front.php requests.

    PHP-FPM mounts the site root as its chroot, so its /app/front.php is per-site; OpenLiteSpeed still needs the
    generic host file that vhost docRoot /app/ points at before it forwards the request to FastCGI.
    """
    source = Path(__file__).with_name('front.php')
    target = GATEWAY_DIR / 'front.php'
    if GATEWAY_DIR.is_symlink():
        raise ValueError('Unsafe gateway directory')
    GATEWAY_DIR.mkdir(mode=0o755, parents=True, exist_ok=True)
    data = source.read_bytes()
    if target.is_symlink():
        target.unlink()
    elif target.is_file():
        try:
            info = target.stat()
            if (target.read_bytes() == data and info.st_uid == 0
                    and (gid is None or info.st_gid == gid) and info.st_mode & 0o777 == 0o640):
                return
        except OSError:
            pass
    fd, temporary = tempfile.mkstemp(prefix='.front-', dir=GATEWAY_DIR)
    try:
        os.fchmod(fd, 0o640)
        if gid is not None:
            os.fchown(fd, 0, gid)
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
    gateway = Path(safe(PATH, model['gateway'], 'gateway path'))
    docroot = safe(PATH, model['docroot'], 'document root')
    fallback = model['fallback']
    if not isinstance(fallback, str) or re.fullmatch(
            r'(?:404|[A-Za-z0-9_@+-][A-Za-z0-9._@+-]*(?:/[A-Za-z0-9_@+-][A-Za-z0-9._@+-]*)*\.php)',
            fallback) is None:
        raise ValueError('Unsafe fallback')
    gateway_uri = '/' + gateway.name
    label = name + ('-probe' if probe else '')
    protect = model.get('protect', [])
    protect_paths = []
    protect_auth = ''
    realm = ''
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
    rules = []
    if model['restore']:
        # A restore in progress answers only to the agent's private header.
        rules += [f'RewriteCond %{{HTTP:X-Hera-Restore}} !^{safe(TOKEN, model["restore"], "restore token")}$',
                  'RewriteRule .* - [F]']
    rules += [f'RewriteRule ^ - [E=HERA_DOCROOT:{docroot}]',
              f'RewriteRule ^ - [E=HERA_FALLBACK:{fallback}]']
    locked = model['staging'] and not probe
    if locked and not model['htpasswd']:
        rules += ['RewriteRule .* - [F]']      # no credentials yet: closed, never open
    else:
        for rule in model.get('redirects', []):
            flag = 'R=301' if rule['status'] == 301 else 'R=302'
            if rule['from'].endswith('/*'):
                base = rule['from'][:-2]
                destination = rule['to'].rstrip('/') + '/$1'
                rules += [f'RewriteRule ^{re.escape(base)}/(.*)$ {destination} [{flag},L,QSA]']
            else:
                query = '' if '?' in rule['to'] else ',QSA'
                rules += [f"RewriteRule ^{re.escape(rule['from'])}$ {rule['to']} [{flag},L{query}]"]
        for path in sorted((item for item in protect_paths if item != '/'), key=len, reverse=True):
            rules += [f'RewriteRule ^{re.escape(path)}(?:/.*)?$ - [L]']
        rules += [f'RewriteRule ^{re.escape(gateway_uri)}$ - [L]',
                  f'RewriteRule .* {gateway_uri} [L,QSA]']
    auth = noindex = ''
    if locked and model['htpasswd']:
        realm = f'''realm hera-{name} {{
  userDB {{
    location {safe(PATH, str(model['htpasswd']), 'htpasswd path')}
  }}
}}
''' + realm
        auth = f'  realm hera-{name}\n  authName Staging\n  required valid-user\n'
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
  location {gateway.parent}/
  allowBrowse 1
{auth}{protect_auth if protect_root else ''}{noindex}}}
scriptHandler {{
  add fcgi:hera-{label} php
}}
'''
    for path in protect_paths:
        if path == '/':
            continue
        contexts += f'''context {path} {{
  location {gateway}
  allowBrowse 1
{protect_auth}{noindex}}}
'''
    return f'''docRoot {gateway.parent}/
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
accesslog {root}/log/access.log {{
  useServer 0
  rollingSize 5M
  keepDays 7
  compressArchive 0
}}
tuning {{
  maxConnections 256
  maxSSLConnections 128
}}
# Pin OLS's implicit per-IP defaults so upgrades cannot change them: no request/bandwidth throttling, no
# soft-limit ban below the hard cap, and a 60s ban when one IP exceeds 100 concurrent connections. This keeps
# one client from monopolising maxConnections while still tolerating ordinary browsers/NAT traffic.
perClientConnLimit {{
  staticReqPerSec 0
  dynReqPerSec 0
  outBandwidth 0
  inBandwidth 0
  softLimit 10000
  hardLimit 100
  gracePeriod 15
  banPeriod 60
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
ExecStart={bin} -n
ProtectSystem=strict
ProtectHome=yes
InaccessiblePaths=/srv/hera/sites {base}/homes {base}/php
ReadWritePaths={root} {logs} /usr/local/lsws
PrivateTmp=yes
PrivateDevices=yes
BindPaths=/dev/shm
NoNewPrivileges=yes
CapabilityBoundingSet=CAP_SETUID CAP_SETGID CAP_CHOWN CAP_FOWNER CAP_DAC_OVERRIDE
SuccessExitStatus=255
RestrictAddressFamilies=AF_INET AF_UNIX
IPAddressAllow=localhost
IPAddressDeny=any
Restart=on-failure
[Install]
WantedBy=multi-user.target
'''


def apply(base, units, sites, private=None):
    """Write a new revision, check it, switch to it, restart. The previous revision comes back if anything fails."""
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
    prepare_lsws(gid)
    prepare_gateway(gid)
    default_path = default_config()
    default_path.parent.mkdir(parents=True, exist_ok=True)
    previous_default = default_path.read_bytes() if default_path.exists() else None
    revision = root / 'revisions' / str(time.time_ns())
    revision.mkdir(mode=0o750)
    for folder in ('log', 'empty'):
        created = revision / folder
        created.mkdir(mode=0o775 if folder == 'log' else 0o755)
        if folder == 'log':
            if gid is not None:
                try:
                    os.chown(created, 0, gid)
                except OSError:
                    pass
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

    def install_default(text):
        temp = default_path.with_name(default_path.name + '.hera-new')
        temp.unlink(missing_ok=True)
        temp.write_text(text)
        temp.chmod(0o640)
        if gid is not None:
            try:
                os.chown(temp, 0, gid)
            except OSError:
                pass
        os.replace(temp, default_path)

    unit = Path(units) / 'hera-sites.service'
    previous_unit = unit.read_text() if unit.exists() else None
    point(str(revision))
    try:
        install_default(config.read_text())
        unit.write_text(UNIT.format(bin=BIN, config=current / 'httpd_config.conf',
                                    base=base, root=root, logs=LOGS))
        for args in (('daemon-reload',), ('enable', 'hera-sites.service'), ('restart', 'hera-sites.service')):
            subprocess.run(['systemctl', *args], check=True)
    except BaseException:
        if previous:
            point(previous)
        else:
            current.unlink(missing_ok=True)
        if previous_default is None:
            default_path.unlink(missing_ok=True)
        else:
            default_path.write_bytes(previous_default)
            default_path.chmod(0o640)
        if previous_unit is None:
            unit.unlink(missing_ok=True)
        else:
            unit.write_text(previous_unit)
        subprocess.run(['systemctl', 'daemon-reload'], check=False)
        subprocess.run(['systemctl', 'restart', 'hera-sites.service'], check=False)
        shutil.rmtree(revision, ignore_errors=True)
        raise
    revisions = sorted((p for p in (root / 'revisions').iterdir() if p.is_dir()), key=lambda p: p.name)
    for old in revisions[:-KEEP]:
        if str(old) != os.readlink(current):
            shutil.rmtree(old, ignore_errors=True)
