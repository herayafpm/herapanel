"""Cloudflare DNS on the agent: connecting from the panel, the record editor, the A record and ACME flow, and
cleanup when a site is deleted. Cloudflare is replaced by an in-memory fake that checks the bearer token.
No root needed (credential files are owned by the test user)."""
import io
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.parse
from pathlib import Path

LAB = Path(__file__).parent.parent / 'lab'
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
import cfdns  # noqa: E402
import public_site  # noqa: E402
import sitepurge  # noqa: E402

ZONE, TOKEN = 'a' * 32, 'tok_' + 'x' * 30
DOMAIN = 'app.example.com'
SITE = dict(linux_user='hp_panel_9', domain=DOMAIN)
IP = '93.184.216.34'


def check(condition, message):
    if not condition:
        print('FAIL:', message)
        sys.exit(1)


def refused(fn, *args, contains=None, **kwargs):
    try:
        fn(*args, **kwargs)
    except ValueError as error:
        check(TOKEN not in str(error), 'an error never contains the token')
        check(contains is None or contains in str(error), f'{error!r} should contain {contains!r}')
        return str(error)
    check(False, f'{fn.__name__}{args} should have been refused')


tmp = Path(tempfile.mkdtemp())
cfdns.CONFIG = public_site.config = tmp
cfdns.OWNER = os.getuid()


class Fake:
    """The bits of the Cloudflare API this agent uses."""

    def __init__(self):
        self.zone_name, self.zone_read, self.seq, self.log = 'example.com', True, 0, []
        self.records = {}

    def add(self, type_, name, content, comment=None, proxied=False, priority=None, ttl=1):
        self.seq += 1
        rid = f'{self.seq:032x}'
        self.records[rid] = dict(id=rid, type=type_, name=name, content=content, comment=comment,
                                 proxied=proxied, ttl=ttl, **({'priority': priority} if priority is not None else {}))
        return rid

    def open(self, request, timeout=None):
        url = urllib.parse.urlsplit(request.full_url)
        method, query = request.get_method(), dict(urllib.parse.parse_qsl(url.query))
        self.log.append((method, url.path, request.data))
        if request.get_header('Authorization') != 'Bearer ' + TOKEN:
            raise urllib.error.HTTPError(request.full_url, 401, 'no', {}, io.BytesIO(b'{"secret":"' + TOKEN.encode() + b'"}'))
        path = url.path.removeprefix('/client/v4')
        m = re.fullmatch(rf'/zones/{ZONE}(/dns_records)?(?:/([0-9a-f]{{32}}))?', path)
        if not m:
            raise urllib.error.HTTPError(request.full_url, 404, 'no', {}, io.BytesIO(b'{}'))
        if not m[1]:
            if not self.zone_read:
                raise urllib.error.HTTPError(request.full_url, 403, 'no', {}, io.BytesIO(b'{}'))
            return self.reply({'name': self.zone_name})
        body = json.loads(request.data) if request.data else None
        if method == 'GET':
            rows = list(self.records.values())
            if 'name' in query:
                rows = [r for r in rows if r['name'] == query['name']]
            if 'name.exact' in query:
                rows = [r for r in rows if r['name'] == query['name.exact']]
            if 'name.endswith' in query:
                rows = [r for r in rows if r['name'].endswith(query['name.endswith'])]
            return self.reply([dict(r) for r in rows], info={'total_pages': 1})
        if method == 'POST':
            rid = self.add(body['type'], body['name'], body['content'], body.get('comment'), body.get('proxied', False),
                           body.get('priority'), body.get('ttl', 1))
            return self.reply(dict(self.records[rid]))
        if method == 'PATCH':
            self.records[m[2]].update(body)
            return self.reply(dict(self.records[m[2]]))
        if method == 'DELETE':
            del self.records[m[2]]
            return self.reply({'id': m[2]})
        raise AssertionError(method)

    def reply(self, result, info=None):
        raw = json.dumps({'success': True, 'result': result, 'result_info': info or {}}).encode()

        class Response(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        return Response(raw)


cf = Fake()
cfdns.opener = cf
GOOD = dict(zone_id=ZONE, token=TOKEN, email='admin@example.org', ipv4=IP)
writes = lambda: [e for e in cf.log if e[0] != 'GET']

# ---- connecting from the panel ----
for field, value, text in [('zone_id', 'xyz', 'ID zona'), ('token', 'short', 'token'), ('token', TOKEN + ' ', 'token'),
                           ('email', 'not-an-email', 'Email'), ('ipv4', '10.0.0.5', 'publik'), ('ipv4', '999.1.1.1', 'IPv4'),
                           ('ipv4', 16909060, 'IPv4'), ('proxied', 'yes', 'proxy'), ('ipv4', None, 'IPv4')]:
    refused(cfdns.setup, SITE, dict(GOOD, **{field: value}), public_site.profile, contains=text)
check(not list(tmp.iterdir()), 'refused input writes nothing')
refused(cfdns.setup, dict(SITE, domain='app.test'), GOOD, public_site.profile, contains='publik')
refused(cfdns.setup, SITE, dict(GOOD, token='tok_' + 'y' * 30), public_site.profile, contains='ditolak')
check(not list(tmp.iterdir()), 'a token that Cloudflare rejects is not saved')
cf.zone_name = 'other.org'
refused(cfdns.setup, SITE, GOOD, public_site.profile, contains='zona')
check(not list(tmp.iterdir()), 'a zone that does not contain the domain is refused')
cf.zone_name, cf.zone_read = 'example.com', False
check('terhubung' in cfdns.setup(SITE, GOOD, public_site.profile)['message'], 'a token scoped without Zone:Read still connects')
cf.zone_read = True
ini, profile = tmp / 'hp_panel_9.ini', tmp / 'hp_panel_9.json'
check(oct(ini.stat().st_mode & 0o777) == '0o600' and oct(profile.stat().st_mode & 0o777) == '0o600', 'both files are 0600')
check(TOKEN in ini.read_text() and TOKEN not in profile.read_text(), 'the token is only in the ini file')
saved = public_site.profile(SITE)
check(saved['provider'] == 'cloudflare' and saved['proxied'] is False and saved['zone_id'] == ZONE, f'{saved}')
check(TOKEN not in json.dumps(public_site.status(SITE)), 'status never carries the token')
check(public_site.status(SITE)['zone'] == ZONE and public_site.status(SITE)['proxied'] is False, 'status shows zone and proxy')
check(cfdns.token_of(SITE) == TOKEN, 'the agent reads it back from the file')
# Connecting again (a new token, the proxy switched on) replaces the files in place.
cfdns.setup(SITE, dict(GOOD, proxied=True), public_site.profile)
check(public_site.profile(SITE)['proxied'] is True, 'reconnecting changes the settings')
cfdns.setup(SITE, GOOD, public_site.profile)
# A site with another provider is not silently switched.
profile.write_text(json.dumps(dict(provider='powerdns', domain=DOMAIN, zone='example.com', ipv4=IP)))
refused(cfdns.setup, SITE, GOOD, public_site.profile, contains='penyedia DNS lain')
profile.write_text(json.dumps(dict(provider='cloudflare', domain=DOMAIN, zone_id=ZONE, ipv4=IP, email='admin@example.org', proxied=False)))
# A credentials file that others can read, or a symlink, is refused.
ini.chmod(0o640)
refused(cfdns.token_of, SITE, contains='Kredensial')
ini.chmod(0o600)
elsewhere = tmp / 'elsewhere'
elsewhere.write_text(f'dns_cloudflare_api_token = {TOKEN}\n')
elsewhere.chmod(0o600)
ini.unlink()
ini.symlink_to(elsewhere)
refused(cfdns.token_of, SITE, contains='Kredensial')
ini.unlink()
cfdns.write_private(ini, f'dns_cloudflare_api_token = {TOKEN}\n')
planted = tmp / 'planted'
planted.write_text('keep')
(tmp / 'hp_panel_9.ini.tmp').symlink_to(planted)
cfdns.write_private(ini, f'dns_cloudflare_api_token = {TOKEN}\n')
check(planted.read_text() == 'keep', 'a planted symlink is never written through')

# ---- the A record and HTTPS ----
auth_calls = []
auth = lambda: auth_calls.append(1)
reloaded = []
cf.records.clear()
check('tersimpan' in public_site.apply(SITE, 'dns', reloaded.append, auth)['message'], 'the A record is published')
a = [r for r in cf.records.values() if r['type'] == 'A']
check(len(a) == 1 and a[0]['content'] == IP and a[0]['name'] == DOMAIN and a[0]['comment'] == 'hera:hp_panel_9' and a[0]['proxied'] is False,
      f'tagged DNS-only A record: {a}')
public_site.apply(SITE, 'dns', reloaded.append, auth)
check(len([r for r in cf.records.values() if r['type'] == 'A']) == 1 and len(auth_calls) == 1, 'publishing twice creates nothing new')
other = cf.add('CNAME', DOMAIN, 'elsewhere.example.net')
refused(public_site.apply, SITE, 'dns', reloaded.append, auth, contains='Tidak ditimpa')
del cf.records[other]
# An A record that exists with the wrong proxy setting is a conflict, not something to overwrite.
rid = a[0]['id']
cf.records[rid]['proxied'] = True
refused(public_site.apply, SITE, 'dns', reloaded.append, auth, contains='Tidak ditimpa')
cf.records[rid]['proxied'] = False
# Proxy on: the record is orange-clouded and ACME does not depend on the public answer.
profile.write_text(json.dumps(dict(provider='cloudflare', domain=DOMAIN, zone_id=ZONE, ipv4=IP, email='admin@example.org', proxied=True)))
cf.records.clear()
public_site.apply(SITE, 'dns', reloaded.append, auth)
check(next(iter(cf.records.values()))['proxied'] is True, 'with proxy on the A record is proxied')
ran = []
public_site.subprocess.run = lambda args, **k: ran.append(args)
public_site.install = lambda site, source: None
public_site.socket.gethostbyname_ex = lambda name: (_ for _ in ()).throw(AssertionError('the public answer is not checked behind the proxy'))
public_site.apply(SITE, 'https', reloaded.append, auth)
check(ran and ran[0][0] == 'certbot' and reloaded, 'ACME runs and the site is reloaded')
check(not any(TOKEN in str(arg) for call in ran for arg in call), 'the token is not on the certbot command line')
profile.write_text(json.dumps(dict(provider='cloudflare', domain=DOMAIN, zone_id=ZONE, ipv4=IP, email='admin@example.org', proxied=False)))
cf.records.clear()

# ---- listing: our records are editable, everything else is shown but read-only ----
mx = cf.add('MX', DOMAIN, 'mail.example.com', priority=10)
spf = cf.add('TXT', DOMAIN, 'v=spf1 include:_spf.example.com ~all')
dkim = cf.add('TXT', f'sel._domainkey.{DOMAIN}', 'v=DKIM1; p=abc')
outside = cf.add('A', 'www.example.com', IP)
sibling = cf.add('A', 'appx.example.com', IP)
mine = cf.add('A', DOMAIN, IP, comment='hera:hp_panel_9')
foreign = cf.add('A', f'blog.{DOMAIN}', IP, comment='hera:hp_panel_8')
view = cfdns.listing(SITE, public_site.profile)
byid = {r['id']: r for r in view['records']}
check(set(byid) == {mx, spf, dkim, mine, foreign}, f'only the domain and its subdomains are listed: {sorted(r["name"] for r in view["records"])}')
check(byid[mine]['managed'] and not byid[mx]['managed'] and not byid[spf]['managed'] and not byid[foreign]['managed'],
      "only this site's own records are editable, even other sites' tagged ones are not")
check(TOKEN not in json.dumps(view), 'the listing has no token')

# ---- adding ----
before = len(writes())
def add(**record):
    return cfdns.change(SITE, dict(action='add', **record), public_site.profile, auth)
count = len(auth_calls)
out = add(type='TXT', name=f'_acme.{DOMAIN}', content='hello world')
check(out['message'] == 'Record ditambahkan.' and any(r['content'] == 'hello world' and r['managed'] for r in out['records']), 'a TXT record is added and tagged')
add(type='MX', name=f'mail.{DOMAIN}', content='mx.example.net', priority=20)
add(type='A', name=f'www.{DOMAIN}', content='93.184.216.35', proxied=True, ttl=300)
add(type='AAAA', name=f'v6.{DOMAIN}', content='2606:2800:220:1:248:1893:25c8:1946')
add(type='CNAME', name=f'cdn.{DOMAIN}', content='cdn.example.net')
check(len(auth_calls) == count + 5, 'the admin session is re-checked before every write')
sent = json.loads([w for w in writes() if w[0] == 'POST'][-1][2])
check(sent['comment'] == 'hera:hp_panel_9', 'the tag is always set by the agent')
tampered = add(type='TXT', name=f'tag.{DOMAIN}', content='x', comment='hera:hp_panel_8')
check(json.loads([w for w in writes() if w[0] == 'POST'][-1][2])['comment'] == 'hera:hp_panel_9', 'a comment sent by the browser is ignored')
bad = [
    (dict(type='NS', name=DOMAIN, content='ns.example.net'), 'Jenis'),
    (dict(type='A', name='www.example.com', content=IP), 'subdomain'),
    (dict(type='A', name='appx.example.com', content=IP), 'subdomain'),
    (dict(type='A', name=f'*.{DOMAIN}', content=IP), 'subdomain'),
    (dict(type='A', name=f'x.{DOMAIN}', content='10.1.1.1'), 'publik'),
    (dict(type='A', name=f'x.{DOMAIN}', content='2606:2800:220:1::1'), 'publik'),
    (dict(type='AAAA', name=f'x.{DOMAIN}', content=IP), 'publik'),
    (dict(type='A', name=f'x.{DOMAIN}', content=IP, ttl=5), 'TTL'),
    (dict(type='A', name=f'x.{DOMAIN}', content=IP, proxied='yes'), 'proxy'),
    (dict(type='MX', name=DOMAIN, content='mx.example.net', priority=-1), 'MX'),
    (dict(type='MX', name=DOMAIN, content='mx.example.net', priority=10, proxied=True), 'MX'),
    (dict(type='TXT', name=DOMAIN, content='x' * 256), 'TXT'),
    (dict(type='TXT', name=DOMAIN, content='a\nb'), 'TXT'),
    (dict(type='TXT', name=DOMAIN, content='v', proxied=True), 'TXT'),
    (dict(type='CNAME', name=f'c.{DOMAIN}', content=f'c.{DOMAIN}'), 'CNAME'),
    (dict(type='CNAME', name=f'c.{DOMAIN}', content='bad host'), 'CNAME'),
    (dict(type='CNAME', name=DOMAIN, content='x.example.net'), 'CNAME'),       # the apex already has records
    (dict(type='A', name=f'cdn.{DOMAIN}', content=IP), 'CNAME'),               # a CNAME is there already
    (dict(type='A', name=DOMAIN, content=IP), 'sama'),                         # exact duplicate
]
n = len(writes())
for record, text in bad:
    try:
        add(**record)
    except ValueError as error:
        check(text in str(error), f'{record}: {error}')
    else:
        check(False, f'{record} should be refused')
check(len(writes()) == n, 'refused records never reach Cloudflare')

# ---- changing and deleting ----
def change(**data):
    return cfdns.change(SITE, data, public_site.profile, auth)
out = change(action='update', id=mine, type='A', name=DOMAIN, content='93.184.216.40', ttl=120)
check(cf.records[mine]['content'] == '93.184.216.40' and cf.records[mine]['comment'] == 'hera:hp_panel_9', 'our record is updated and stays tagged')
for rid in (mx, spf, dkim, foreign):
    for action in ('update', 'delete'):
        refused(change, action=action, id=rid, type='A', name=DOMAIN, content=IP, contains='bukan buatan')
check(mx in cf.records and spf in cf.records and dkim in cf.records and foreign in cf.records, 'MX, SPF, DKIM and other sites\' records are untouched')
for rid in (outside, sibling, 'f' * 32):
    refused(change, action='delete', id=rid, contains='tidak ditemukan')
check(outside in cf.records and sibling in cf.records, 'records outside the domain are untouched')
refused(change, action='delete', id='../zones', contains='ID record')
refused(change, action='delete', id=5, contains='ID record')
refused(change, action='update', id=mine, type='A', name='www.example.com', content=IP, contains='subdomain')
refused(change, action='move', id=mine, contains='Tindakan')
change(action='delete', id=mine)
check(mine not in cf.records, 'our record is deleted')

# ---- a failing Cloudflare never leaks and never half-applies ----
cfdns.opener = type('Down', (), {'open': lambda self, r, timeout=None: (_ for _ in ()).throw(urllib.error.URLError('boom ' + TOKEN))})()
refused(cfdns.listing, SITE, public_site.profile, contains='tidak dapat dihubungi')
cfdns.opener = cf

# ---- deleting the site ----
mine1 = cf.add('A', DOMAIN, IP, comment='hera:hp_panel_9')
mine2 = cf.add('TXT', f'x.{DOMAIN}', 'bye', comment='hera:hp_panel_9')
removed = cfdns.cleanup(SITE, public_site.profile)
check(removed >= 2 and mine1 not in cf.records and mine2 not in cf.records, f'the records this panel made are deleted ({removed})')
check({mx, spf, dkim, outside, sibling, foreign} <= set(cf.records), 'and nothing else in the zone')
check(not ini.exists() and not profile.exists(), 'the credentials are gone too')
check(cfdns.cleanup(SITE, public_site.profile) == 0, 'a site without a profile has nothing to clean up')

# The purge step removes the credentials even when Cloudflare is down, and says so.
cfdns.setup(SITE, GOOD, public_site.profile)
(tmp / 'hp_panel_9.key').write_text('powerdns key')
down = type('Down', (), {'open': lambda self, r, timeout=None: (_ for _ in ()).throw(urllib.error.URLError('down'))})()
cfdns.opener = down
out = io.StringIO()
real = sys.stdout
sys.stdout = out
try:
    sitepurge.dns(SITE)
finally:
    sys.stdout = real
check('FAILED' in out.getvalue() and TOKEN not in out.getvalue(), f'the leftover records are reported without the token: {out.getvalue()!r}')
check(not list(tmp.glob('hp_panel_9.*')), f'no credential survives the purge: {list(tmp.glob("*"))}')
check(any(name == 'dns' for name, _ in sitepurge.STEPS) and [n for n, _ in sitepurge.STEPS].index('dns') < [n for n, _ in sitepurge.STEPS].index('account'),
      'the purge runs the DNS step before the account is removed')

print('agent cloudflare OK')
