"""OpenLiteSpeed frontend: the generated configuration, its safety checks, the revision switch with rollback, and the
web-server choice that the probes follow. OpenLiteSpeed itself is not installed here, so the configuration is checked
as text and the binary is faked. No root needed."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

LAB = Path(__file__).parent.parent / 'lab'
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
tmp = Path(tempfile.mkdtemp())
os.environ['HERA_WEB_SERVER_FILE'] = str(tmp / 'web_server')
import ols  # noqa: E402
import web  # noqa: E402
import webserver  # noqa: E402


def check(ok, what):
    if not ok:
        raise AssertionError(what)


def raises(fn, what):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError('ValueError expected: ' + what)


def model(name='hp_panel_1', domain='shop.test', **extra):
    return dict(dict(name=name, domain=domain, socket=f'/run/hera/{name}/php.sock', gateway='/app/front.php',
                     docroot='/data/www', fallback='index.php', cert=None, restore=None, staging=False,
                     htpasswd=None, redirects=[], protect=[], blocked_ips=[], aliases=[]), **extra)


root = tmp / 'rev'
shop = model()
text = ols.render([shop], root)
vh = text['vhosts/hp_panel_1/vhconf.conf']
conf = text['httpd_config.conf']

# One site: FastCGI to its own socket, every request through the generic PHP gateway.
check('address UDS://run/hera/hp_panel_1/php.sock' in vh, 'FastCGI to the site socket')
check('docRoot /app/' in vh and '[E=HERA_DOCROOT:/data/www]' in vh and '[E=HERA_FALLBACK:index.php]' in vh, 'gateway and site document root')
check('RewriteRule .* /front.php [L,QSA]' in vh and 'RewriteRule ^/front\\.php$ - [L]' in vh, 'all routes reach the front controller')
check('maxConns 3' in vh and 'allowSymbolLink 0' in vh, 'limits and no symlinks')
check('persistConn 0' in vh and 'persistConn 1' not in vh, 'no persistent FastCGI connections that can exhaust PHP-FPM children')
check('context / {\n  location /app/\n  allowBrowse 1\n}' in vh, 'site root context uses a browsable location')
check('scriptHandler {\n  add fcgi:hera-hp_panel_1 php\n}' in vh, 'site root script handler')
check('realm' not in vh and 'X-Robots-Tag' not in vh, 'a normal site asks for nothing')
aliased = ols.render([model(aliases=['www.shop.test', 'blog.shop.test'])], root)['httpd_config.conf']
check('  map hp_panel_1 shop.test\n  map hp_panel_1 www.shop.test\n  map hp_panel_1 blog.shop.test\n' in aliased, 'aliases map to the same vhost')
raises(lambda: ols.render([model(aliases=['bad alias'])], root), 'invalid alias')
check('map hera-default *' in conf and 'vhosts/hera-default' in ' '.join(text), 'an unknown host reaches an empty, closed site')
check('docRoot %s/empty/' % root in text['vhosts/hera-default/vhconf.conf'], 'the default site serves an empty folder')
check('listener hera-public' in conf and 'address 127.0.0.1:18788' in conf and 'address 127.0.0.1:18789' in conf, 'public and probe listeners')
check('hera-secure' not in conf, 'no secure listener without a certificate')
check('map hp_panel_1 shop.test' in conf, 'the domain maps to its own site')
check(f'user {ols.FRONTEND}' in conf and f'group {ols.FRONTEND}' in conf, 'workers drop to the frontend identity')

# Two sites never share a processor, socket or handler.
two = ols.render([shop, model('hp_panel_2', 'other.test')], root)
check('hera-hp_panel_2' in two['vhosts/hp_panel_2/vhconf.conf'] and 'hera-hp_panel_2' not in two['vhosts/hp_panel_1/vhconf.conf'], 'each site has its own processor')
check('php.sock' in two['vhosts/hp_panel_2/vhconf.conf'] and '/hp_panel_1/' not in two['vhosts/hp_panel_2/vhconf.conf'], 'and its own socket')

# Generic PHP sites can use a release document root and a custom relative fallback.
custom = ols.render([model(docroot='/data/.hera-releases/' + 'a' * 40 + '-' + 'b' * 10, fallback='public/index.php')], root)['vhosts/hp_panel_1/vhconf.conf']
check('[E=HERA_DOCROOT:/data/.hera-releases/' + 'a' * 40 + '-' + 'b' * 10 + ']' in custom, 'release document root')
check('[E=HERA_FALLBACK:public/index.php]' in custom, 'custom fallback')
check('[E=HERA_FALLBACK:404]' in ols.render([model(fallback='404')], root)['vhosts/hp_panel_1/vhconf.conf'], 'fallback can be disabled')

# Restore guard: only the agent's private header gets through.
token = 'ab' * 16
guarded = ols.render([model(restore=token)], root)['vhosts/hp_panel_1/vhconf.conf']
check(f'RewriteCond %{{HTTP:X-Hera-Restore}} !^{token}$' in guarded, 'restore guard on the header')
check(guarded.index('X-Hera-Restore') < guarded.index('RewriteRule .* /front.php'), 'checked before anything is served')
redirected = ols.render([model(redirects=[
    {'from': '/promo', 'to': '/baru', 'status': 301},
    {'from': '/lama/*', 'to': 'https://example.org/base', 'status': 302},
])], root)['vhosts/hp_panel_1/vhconf.conf']
check(r'RewriteRule ^/promo$ /baru [R=301,L,QSA]' in redirected, 'exact redirect rule')
check(r'RewriteRule ^/lama/(.*)$ https://example.org/base/$1 [R=302,L,QSA]' in redirected, 'prefix redirect rule')
check(redirected.index('RewriteRule ^/promo$') < redirected.rindex('RewriteRule .* /front.php'), 'redirects run before the fallback rewrite')
protected = ols.render([model(protect=[dict(path='/', htpasswd='/var/lib/hera-agent/hp_panel_1.protect.htpasswd')],
                              blocked_ips=['203.0.113.0/24', '2001:db8::/32'])], root)['vhosts/hp_panel_1/vhconf.conf']
check('realm hera-protect-hp_panel_1 {' in protected and 'location /var/lib/hera-agent/hp_panel_1.protect.htpasswd' in protected, 'protect realm')
check('realm hera-protect-hp_panel_1\n  authName Protected\n  required valid-user' in protected, 'root protection auth')
check('accessControl {\n  deny 203.0.113.0/24\n  deny 2001:db8::/32\n}' in protected, 'IP deny rules')
prefix_protected = ols.render([model(protect=[dict(path='/members', htpasswd='/var/lib/hera-agent/hp_panel_1.protect.htpasswd')])], root)['vhosts/hp_panel_1/vhconf.conf']
check('context /members {\n  location /app/front.php\n  allowBrowse 1\n  realm hera-protect-hp_panel_1' in prefix_protected, 'prefix protection context')
check('scriptHandler {\n  add fcgi:hera-hp_panel_1 php\n}' in prefix_protected, 'FastCGI script handler')
check(prefix_protected.index('RewriteRule ^/members(?:/.*)?$ - [L]') < prefix_protected.rindex('RewriteRule .* /front.php'), 'protected paths pass rewrite before fallback')
check('accesslog /var/log/hera-sites/hp_panel_1.access.log {' in protected, 'per-site access log')
check('errorlog /var/log/hera-sites/hp_panel_1.error.log {' in protected, 'per-site error log')
check('mime /usr/local/lsws/conf/mime.properties' in ols.render([model()], root)['httpd_config.conf'], 'mime map for runtime startup')
limit = '''perClientConnLimit {
  staticReqPerSec 0
  dynReqPerSec 0
  outBandwidth 0
  inBandwidth 0
  softLimit 10000
  hardLimit 100
  gracePeriod 15
  banPeriod 60
}
'''
check(limit in conf and conf.count('perClientConnLimit {') == 1, 'explicit per-client connection limit')
check(conf.index('tuning {') < conf.index('perClientConnLimit {'), 'per-client limit is a server-level block')
check(raises(lambda: ols.render([model(blocked_ips=['bad ip'])], root), 'invalid blocked IP') is None, 'IP validation')

# Staging: login on the public site, none on the probe site, closed while no password exists.
htpasswd = tmp / 'hp_panel_2.htpasswd'
stage = model('hp_panel_2', 'staging.shop.test', staging=True, htpasswd=htpasswd)
both = ols.render([stage], root)
public, probe = both['vhosts/hp_panel_2/vhconf.conf'], both['vhosts/hp_panel_2-probe/vhconf.conf']
check(f'location {htpasswd}' in public and 'required valid-user' in public and 'realm hera-hp_panel_2' in public, 'public staging asks for a login')
check('X-Robots-Tag: noindex, nofollow' in public and 'X-Robots-Tag: noindex, nofollow' in probe, 'and stays out of search engines')
check('realm' not in probe and 'valid-user' not in probe, 'the probe site has no login')
check('map hp_panel_2 staging.shop.test' in both['httpd_config.conf'].split('listener hera-probe')[0], 'public listener maps the login site')
check('map hp_panel_2-probe staging.shop.test' in both['httpd_config.conf'].split('listener hera-probe')[1], 'probe listener maps the probe site')
check('virtualhost hp_panel_2-probe' in both['httpd_config.conf'], 'both are declared')
closed = ols.render([model('hp_panel_2', 'staging.shop.test', staging=True)], root)['vhosts/hp_panel_2/vhconf.conf']
check('realm' not in closed and 'RewriteRule ^/$' not in closed and 'RewriteRule .* - [F]' in closed
      and 'RewriteRule .* /front.php' not in closed, 'no password yet: closed, never open')

# HTTPS: only sites with a certificate are on the secure listener, which carries its own certificate.
cert = tmp / 'tls' / 'hp_panel_1'
secured = ols.render([model(cert=cert), model('hp_panel_2', 'other.test')], root)
check('listener hera-secure' in secured['httpd_config.conf'] and 'address 127.0.0.1:18443' in secured['httpd_config.conf'], 'secure listener')
secure_part = secured['httpd_config.conf'].split('listener hera-secure')[1]
check('map hp_panel_1 shop.test' in secure_part and 'other.test' not in secure_part, 'only the site with a certificate')
check(f'keyFile {cert}/privkey.pem' in secured['vhosts/hp_panel_1/vhconf.conf'], 'per-site certificate')
check('vhssl' not in secured['vhosts/hp_panel_2/vhconf.conf'], 'no certificate, no vhssl')
check('vhssl' not in ols.render([model(cert=cert, staging=True, htpasswd=htpasswd)], root)['vhosts/hp_panel_1-probe/vhconf.conf'], 'the probe site is never on TLS')

# Nothing a customer or a file can influence may write configuration of its own.
for bad in ('shop.test\nmap evil *', 'a b.test', 'shop.test;', '-x.test', 'x' * 300, '', 'sh{op}.test'):
    raises(lambda bad=bad: ols.render([model(domain=bad)], root), 'domain ' + repr(bad))
for bad in ('HP', '1abc', 'a-b', 'a\nb', ''):
    raises(lambda bad=bad: ols.render([model(name=bad)], root), 'name ' + repr(bad))
for field, bad in (('socket', '/run/x y/php.sock'), ('socket', 'relative.sock'),
                   ('gateway', '/app/../etc/front.php'), ('gateway', '/app/front.php\n}'),
                   ('docroot', '/data/../etc'), ('docroot', '/data/www\n}'),
                   ('fallback', '../index.php'), ('fallback', 'index.html'), ('fallback', '404\n'),
                   ('restore', 'abc"; deny'), ('restore', 'zz' * 16)):
    raises(lambda f=field, b=bad: ols.render([model(**{f: b})], root), field + ' ' + repr(bad))
raises(lambda: ols.render([model(cert=Path('/tmp/a b'))], root), 'certificate path')

# ---- web server choice ----
check(webserver.name() == 'nginx' and webserver.probe_port() == 18788 and webserver.probe_needs_secret(), 'nginx by default')
webserver.write('openlitespeed')
check(webserver.name() == 'openlitespeed' and webserver.probe_port() == 18789 and not webserver.probe_needs_secret(), 'OpenLiteSpeed probes its own listener')
check(oct(webserver.FILE.stat().st_mode & 0o777) == '0o644', 'readable by the monitor')
raises(lambda: webserver.write('apache'), 'unknown server')
webserver.FILE.write_text('apache\n')
check(webserver.name() == 'nginx', 'an unknown value falls back to Nginx, never to something unexpected')
webserver.FILE.unlink()

# ---- revisions: check first, switch atomically, roll back ----
calls, state = [], dict(fail_check=False, fail_reload=False)


class Done:
    returncode = 0


def fake_run(argv, **kwargs):
    calls.append(list(argv))
    if argv[0] == ols.BIN and state['fail_check']:
        raise subprocess.CalledProcessError(1, argv)
    if argv[:2] == ['systemctl', 'restart'] and state['fail_reload'] and kwargs.get('check'):
        raise subprocess.CalledProcessError(1, argv)
    return Done()


ols.subprocess = type('S', (), {'run': staticmethod(fake_run), 'CalledProcessError': subprocess.CalledProcessError})
ols.pwd = None
ols.LSWS_ROOT = tmp / 'lsws'
ols.GATEWAY_DIR = tmp / 'app'
web.panel_model = lambda site, private=None: model(site['linux_user'], site['domain'], restore=private[1] if private else None)
os.fchown = lambda fd, uid, gid: None
base, units = tmp / 'base', tmp / 'units'
base.mkdir()
units.mkdir()
sites = [dict(linux_user='hp_panel_1', domain='shop.test')]
ols.apply(base, units, sites)
current = base / 'ols' / 'current'
first = os.readlink(current)
check(current.is_symlink() and (Path(first) / 'httpd_config.conf').exists(), 'the configuration is live through one symlink')
check([c for c in calls if c[0] == ols.BIN] == [[ols.BIN, '-t', '-c', f'{first}/httpd_config.conf']], 'checked before it was switched in')
check(calls.index([c for c in calls if c[0] == ols.BIN][0]) < calls.index(['systemctl', 'daemon-reload']), 'and the check came first')
check(f'{first}/vhosts/hp_panel_1/vhconf.conf' in (Path(first) / 'httpd_config.conf').read_text(), 'the revision points at itself')
check(f'accesslog {first}/log/access.log' in (Path(first) / 'httpd_config.conf').read_text(), 'the server access log has a writable revision path')
installed = ols.LSWS_ROOT / 'conf' / 'httpd_config.conf'
check(installed.is_file() and first in installed.read_text(), 'OpenLiteSpeed default config is copied from the live revision')
check((Path(first) / 'log').is_dir() and (Path(first) / 'empty').is_dir(), 'revision runtime log and default docroot directories exist')
check((ols.LSWS_ROOT / 'logs' / 'error.log').is_file(), 'OpenLiteSpeed logs directory is prepared')
gateway = ols.GATEWAY_DIR / 'front.php'
check(gateway.is_file() and gateway.read_bytes() == (LAB / 'front.php').read_bytes(), 'generic gateway is exposed at /app/front.php for OLS')
check(oct((Path(first) / 'httpd_config.conf').stat().st_mode & 0o777) == '0o640', 'not world readable')
unit = (units / 'hera-sites.service').read_text()
for line in ('NoNewPrivileges=yes', 'ProtectSystem=strict', 'PrivateDevices=yes', 'BindPaths=/dev/shm', 'RestrictAddressFamilies=AF_INET AF_UNIX',
             'IPAddressAllow=localhost', 'IPAddressDeny=any', 'CAP_FOWNER', 'SuccessExitStatus=255',
             f'ExecStartPre={ols.BIN} -t -c {current}/httpd_config.conf', f'ExecStart={ols.BIN} -n', 'ReadWritePaths='):
    check(line in unit, 'unit: ' + line)
check(' -c ' not in next(line for line in unit.splitlines() if line.startswith('ExecStart=')), 'runtime does not rely on ignored -c flag')

# A configuration that fails its check never goes live and leaves no revision behind.
state['fail_check'] = True
revisions = sorted(p.name for p in (base / 'ols' / 'revisions').iterdir())
raises_call = False
try:
    ols.apply(base, units, sites + [dict(linux_user='hp_panel_2', domain='other.test')])
except subprocess.CalledProcessError:
    raises_call = True
check(raises_call, 'the failed check is reported')
check(os.readlink(current) == first and sorted(p.name for p in (base / 'ols' / 'revisions').iterdir()) == revisions, 'the old revision stays and the failed one is removed')
state['fail_check'] = False

# A reload that fails puts the previous revision back and reloads it.
state['fail_reload'] = True
calls.clear()
try:
    ols.apply(base, units, sites + [dict(linux_user='hp_panel_2', domain='other.test')])
except subprocess.CalledProcessError:
    pass
else:
    raise AssertionError('reload failure must be reported')
check(os.readlink(current) == first, 'the previous revision is live again')
check(calls[-1] == ['systemctl', 'restart', 'hera-sites.service'], 'and restarted')
check(sorted(p.name for p in (base / 'ols' / 'revisions').iterdir()) == revisions, 'the failed revision is gone')
state['fail_reload'] = False

# Only a few revisions are kept, and never the live one.
for index in range(6):
    ols.apply(base, units, sites + [dict(linux_user=f'hp_panel_{index + 2}', domain=f'd{index}.test')])
kept = sorted(p.name for p in (base / 'ols' / 'revisions').iterdir())
check(len(kept) == ols.KEEP and Path(os.readlink(current)).name == kept[-1], 'old revisions are pruned')

# The private restore token reaches the configuration through the model.
ols.apply(base, units, sites, private=('hp_panel_1', token))
check(f'X-Hera-Restore}} !^{token}$' in (Path(os.readlink(current)) / 'vhosts/hp_panel_1/vhconf.conf').read_text(), 'restore guard is applied through apply()')

# The agent picks the server by the installation choice.
picked = []
web.nginx = lambda *a, **k: picked.append('nginx')
ols.apply = lambda *a, **k: picked.append('ols')
os.environ['HERA_WEB_SERVER_FILE'] = str(tmp / 'web_server')
webserver.write('nginx')
web.frontend_for(base, units, sites, panel=True)
webserver.write('openlitespeed')
web.frontend_for(base, units, sites, panel=True)
web.frontend_for(base, units, sites, panel=False)
check(picked == ['nginx', 'ols', 'nginx'], f'dispatch by choice, lab frontend stays Nginx: {picked}')
print('agent ols OK')
