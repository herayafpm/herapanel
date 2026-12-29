"""Agent side of staging sites: Basic auth files, the Nginx rules around them, probes, and promotion.
Nginx itself is not available here, so the generated configuration is checked as text. No root needed."""
import importlib
import io
import os
import pwd
import subprocess
import sys
import tempfile
from pathlib import Path

LAB = Path(__file__).parent.parent / 'lab'
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
import agent  # noqa: E402
import siteops  # noqa: E402
import stagingauth  # noqa: E402
import web  # noqa: E402

tmp = Path(tempfile.mkdtemp())
agent.dbpath = str(tmp / 'hera.db')
agent.state = tmp / 'state'
db = agent.connect()
db.executescript((LAB.parent / 'src/schema.sql').read_text())
db.executescript("""INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-'),(2,'cust','customer','-');
INSERT INTO plans(id,manager,name,slots,disk) VALUES(1,1,'p',20,100);
INSERT INTO subscriptions(uid,plan) VALUES(2,1);""")
for n, domain in ((1, 'shop.test'), (2, 'staging.shop.test'), (3, 'other.test')):
    db.execute("INSERT INTO sites(id,domain,owner,mode) VALUES(?,?,2,'Native')", (n, domain))
    db.execute("INSERT INTO deployments(site,cpu,ram,disk,tasks,state) VALUES(?,100,256,1,32,'ready')", (n,))
db.execute("INSERT INTO stagings(site,production,password) VALUES(2,1,?)", ('ab' * 16,))
sys.stderr = io.StringIO()


def check(condition, message):
    if not condition:
        raise AssertionError(message)


# Not root in CI: the group and ownership calls are stubbed, as in the other tests.
stagingauth.ROOT = tmp / 'agent-state'
stagingauth.ROOT.mkdir()
stagingauth.frontend_gid = lambda: os.getgid()
os.fchown = lambda fd, uid, gid: None

# ---- the descriptor knows which sites are staging ----
rows = {r['site']: agent.descriptor(r) for r in db.execute(agent.query)}
check(rows[2]['staging'] is True and rows[1]['staging'] is False, 'only the linked site is flagged as staging')

# ---- password -> htpasswd ----
check(stagingauth.sync(db) is True, 'a new password is written')
file = stagingauth.htpasswd('hp_panel_2')
line = file.read_text().strip()
user, hashed = line.split(':', 1)
check(user == 'staging' and hashed.startswith('$6$'), f'sha512-crypt entry for the staging user: {line[:20]}')
salt = hashed.split('$')[2]
expected = subprocess.run(['openssl', 'passwd', '-6', '-salt', salt, '-stdin'], input='ab' * 16 + '\n', text=True, capture_output=True).stdout.strip()
check(hashed == expected, 'the stored hash is the hash of the panel password')
check(oct(file.stat().st_mode & 0o777) == '0o640', 'not world readable')
check(db.execute("SELECT password FROM stagings WHERE site=2").fetchone()[0] is None, 'the plain password is removed from the database')
check(stagingauth.sync(db) is False, 'nothing to do the second time')

# A rotation that lands while the old password is being hashed is kept for the next round.
db.execute("UPDATE stagings SET password=? WHERE site=2", ('cd' * 16,))
real = stagingauth.hash_password


def hashing_while_rotated(password):
    out = real(password)
    db.execute("UPDATE stagings SET password=? WHERE site=2", ('ef' * 16,))
    return out


stagingauth.hash_password = hashing_while_rotated
stagingauth.sync(db)
stagingauth.hash_password = real
check(db.execute("SELECT password FROM stagings WHERE site=2").fetchone()[0] == 'ef' * 16, 'the newer password is not lost')
check(stagingauth.sync(db) is True and db.execute("SELECT password FROM stagings WHERE site=2").fetchone()[0] is None, 'and is hashed next time')

# Something the panel would never generate is dropped, never turned into a login.
db.execute("UPDATE stagings SET password='short:ugly' WHERE site=2")
before = file.read_text()
stagingauth.sync(db)
check(file.read_text() == before and db.execute("SELECT password FROM stagings WHERE site=2").fetchone()[0] is None, 'a malformed password is discarded')

key = stagingauth.probe_key()
check(len(key) == 32 and key == stagingauth.probe_key(), 'one stable probe secret')

# ---- Nginx rules ----
class Done:
    returncode = 0


calls = []
web.subprocess = type('S', (), {'run': staticmethod(lambda *a, **k: calls.append(a[0]) or Done())})
web.pwd = type('P', (), {'getpwnam': staticmethod(lambda name: type('U', (), {'pw_gid': os.getgid()})())})
siteops.active = lambda name: ''
import public_site  # noqa: E402
public_site.certificate = lambda site: tmp / 'nocert'
base, units = tmp / 'base', tmp / 'units'
base.mkdir()
units.mkdir()
sites = [agent.descriptor(db.execute(agent.query + ' WHERE d.site=?', (n,)).fetchone()) for n in (1, 2, 3)]


def render():
    web.nginx(base, units, sites, panel=True)
    return (base / 'sites.conf').read_text()


def block(text, domain):
    start = text.index(f'server_name {domain};')
    return text[text.rindex('server {', 0, start):text.index('    }\n', start)]


text = render()
staging = block(text, 'staging.shop.test')
check('auth_basic $hera_auth_hp_panel_2;' in staging, 'staging asks for a login')
check(f'auth_basic_user_file {file};' in staging, 'against the htpasswd the agent wrote')
check('X-Robots-Tag "noindex, nofollow" always' in staging, 'and tells search engines to stay away')
check('fastcgi_param HTTP_X_HERA_PROBE "";' in staging, 'the probe secret never reaches the application')
check('fastcgi_param HTTP_X_HERA_RESTORE "";' in staging, 'the restore header never reaches the application')
front = (LAB / 'front.php').read_text()
check("unset($_SERVER['HTTP_X_HERA_RESTORE'], $_SERVER['HTTP_X_HERA_PROBE']" in front
      and "putenv('HTTP_X_HERA_RESTORE');" in front, 'the shared front controller clears agent headers')
check(f'map $http_x_hera_probe $hera_auth_hp_panel_2 {{ "{key}" off; default "Staging"; }}' in text, 'the probe secret stands in for the login')
check('server {' in text and text.index('map $http_x_hera_probe') < text.index('server_name staging.shop.test'), 'the map sits before its server block, at http level')
for domain in ('shop.test', 'other.test'):
    plain = block(text, domain)
    check('auth_basic' not in plain and 'X-Hera-Probe'.lower() not in plain.lower() and 'return 403' not in plain, f'{domain} is not affected')
check(key not in plain, 'the probe secret appears only in the staging map')

# No htpasswd yet: closed, not open.
file.unlink()
text = render()
staging = block(text, 'staging.shop.test')
check('return 403;' in staging and 'auth_basic' not in staging and 'map $http_x_hera_probe' not in text, 'missing credentials fail closed')
stagingauth.sync(db)    # nothing pending: the file stays missing
db.execute("UPDATE stagings SET password=? WHERE site=2", ('12' * 16,))
check(stagingauth.sync(db) and file.exists() and 'auth_basic' in block(render(), 'staging.shop.test'), 'and open to the login once the file exists')

# ---- probes send the secret only to staging sites ----
sent = []


class Conn:
    def __init__(self, *a, **k):
        pass

    def request(self, method, path, headers=None):
        sent.append(headers)

    def getresponse(self):
        return type('R', (), {'status': 200, 'read': lambda self, n: b'x'})()

    def close(self):
        pass


agent.HTTPConnection = Conn
agent.probe(sites[1])
agent.probe(sites[0])
check(sent[0].get('X-Hera-Probe') == key, 'the agent probe of a staging site carries the secret')
check('X-Hera-Probe' not in sent[1], 'and a production probe does not')

import monitor  # noqa: E402
sent.clear()
monitor.HTTPConnection = Conn
monitor.PROBE_KEY = str(stagingauth.ROOT / 'probe.key')
monitor.fetch('staging.shop.test', True)
monitor.fetch('shop.test')
check(sent[0].get('X-Hera-Probe') == key and 'X-Hera-Probe' not in sent[1], 'the monitor does the same')
check([s['staging'] for s in monitor.load_sites(agent.dbpath)] == [False, True, False], 'and knows which sites are staging')

# ---- promotion ----
importlib.reload(siteops)
siteops.ROOT = tmp / 'root'
siteops.ROOT.mkdir()
STAGE, TREE = 'a' * 40, 'b' * 40
(siteops.ROOT / 'hp_panel_2.release').write_text(STAGE + '-' + '1' * 10)
(siteops.ROOT / 'hp_panel_1.release').write_text('c' * 40 + '-' + '2' * 10)
git_calls = []
reachable = {'value': True}


def fake_git(name, *args):
    git_calls.append(args)
    if 'merge-base' in args:
        if not reachable['value']:
            raise subprocess.CalledProcessError(1, ['git'])
        return b''
    return (TREE + '\n').encode()    # head of the production branch


siteops.git = fake_git
siteops.local = lambda name, kind, f, commit: {'release': commit + '-' + 'e' * 10}
siteops.subprocess = type('S', (), {'run': staticmethod(lambda *a, **k: None), 'TimeoutExpired': subprocess.TimeoutExpired,
                                    'CalledProcessError': subprocess.CalledProcessError, 'PIPE': subprocess.PIPE})
reloads = []
site1 = sites[0]
job = {'site': 1}
auth_calls = []
promote = lambda data=None: siteops.promote(db, job, agent.query, agent.descriptor, data or {}, site1, lambda s: reloads.append(1), lambda: auth_calls.append(1))

result = promote()
check(result['release'].startswith(STAGE), f'production now serves the staging commit: {result}')
check((siteops.ROOT / 'hp_panel_1.release').read_text().startswith(STAGE), 'through the usual release pointer')
check(any('--is-ancestor' in a and STAGE in a and TREE in a for a in git_calls), 'after checking it is part of the production branch')
check((siteops.ROOT / 'hp_panel_1.previous').read_text().startswith('c' * 40), 'the old release stays available for rollback')

before = (siteops.ROOT / 'hp_panel_1.release').read_text()
reachable['value'] = False
(siteops.ROOT / 'hp_panel_2.release').write_text('d' * 40 + '-' + '3' * 10)
try:
    promote()
    raise AssertionError('a commit outside the production branch must be refused')
except ValueError as error:
    check('Gabungkan' in str(error), f'with a reason the admin can act on: {error}')
check((siteops.ROOT / 'hp_panel_1.release').read_text() == before, 'and production is untouched')

(siteops.ROOT / 'hp_panel_2.release').unlink()
try:
    promote()
    raise AssertionError('a staging site with no release cannot be promoted')
except ValueError as error:
    check('belum punya rilis' in str(error), str(error))
db.execute("UPDATE deployments SET state='queued' WHERE site=2")
try:
    promote()
    raise AssertionError('a staging site that is not ready cannot be promoted')
except ValueError as error:
    check('belum siap' in str(error), str(error))
db.execute("UPDATE deployments SET state='ready' WHERE site=2")
try:
    siteops.promote(db, {'site': 3}, agent.query, agent.descriptor, {}, sites[2], lambda s: None, lambda: None)
    raise AssertionError('a site without staging cannot promote')
except ValueError as error:
    check('tidak punya staging' in str(error), str(error))

# A client cannot choose the commit: the payload's own commit is ignored.
(siteops.ROOT / 'hp_panel_2.release').write_text(STAGE + '-' + '1' * 10)
reachable['value'] = True
git_calls.clear()
promote({'commit': 'f' * 40})
check(not any('f' * 40 in a for call in git_calls for a in call), 'the commit always comes from the staging site, never from the request')

info = siteops.staging_info(db, job, agent.query, agent.descriptor)
check(info == {'site': 2, 'domain': 'staging.shop.test', 'release': STAGE + '-' + '1' * 10}, f'info tells production about its staging site: {info}')
check(siteops.staging_info(db, {'site': 3}, agent.query, agent.descriptor) is None, 'and others about nothing')
# An identity marker written before the staging flag existed must keep matching after an upgrade.
marker = tmp / 'old.json'
old = agent.descriptor(db.execute(agent.query + ' WHERE d.site=3').fetchone())
legacy = {k: v for k, v in old.items() if k != 'staging'}
marker.write_text(__import__('json').dumps(legacy))
check(agent.marker_matches(marker, old), 'a marker without runtime flags still matches the site')
check(agent.marker_matches(marker, dict(old, staging=True)), 'and the staging flag never counts as identity')
marker.write_text(__import__('json').dumps(dict(legacy, domain='evil.test')))
check(not agent.marker_matches(marker, old), 'a changed domain is still an identity mismatch')
marker.write_text(__import__('json').dumps({'linux_user': old['linux_user']}))
check(not agent.marker_matches(marker, old), 'and so is a marker with missing identity keys')

# File operations use the same stable identity as provisioning, not runtime fields.
from unittest.mock import patch
volume_marker = siteops.ROOT / (old['linux_user'] + '.json')
volume_marker.write_text(__import__('json').dumps(agent.siteid.identity(old)))
with patch.object(Path, 'is_mount', return_value=True):
    siteops.check_volume(dict(old, staging=True))
    volume_marker.write_text(__import__('json').dumps(dict(agent.siteid.identity(old), domain='evil.test')))
    try:
        siteops.check_volume(old)
        raise AssertionError('a different site must not pass the volume check')
    except ValueError:
        pass
volume_marker.write_text(__import__('json').dumps(agent.siteid.identity(old)))
with patch.object(Path, 'is_mount', return_value=False):
    try:
        siteops.check_volume(old)
        raise AssertionError('an unmounted volume must not pass the volume check')
    except ValueError:
        pass

# A legacy reused ID must not inherit a removed site's backup or external configuration.
agent.state.mkdir(exist_ok=True)
siteops.BACKUPS = tmp / 'backups'
siteops.CONFIG = tmp / 'config'
siteops.BACKUPS.mkdir()
siteops.CONFIG.mkdir()
agent.check_site_artifacts(old)
retained = siteops.BACKUPS / old['linux_user']
retained.mkdir()
try:
    agent.check_site_artifacts(old)
    raise AssertionError('retained backup must block provisioning without a marker')
except RuntimeError:
    pass
retained.rmdir()
config = siteops.CONFIG / (old['linux_user'] + '.repository')
config.touch()
try:
    agent.check_site_artifacts(old)
    raise AssertionError('retained repository settings must block provisioning without a marker')
except RuntimeError:
    pass
config.unlink()
new_marker = agent.state / (old['linux_user'] + '.json')
new_marker.write_text(__import__('json').dumps(dict(agent.siteid.identity(old), domain='evil.test')))
try:
    agent.check_site_artifacts(old)
    raise AssertionError('a marker for a different domain must block provisioning')
except RuntimeError:
    pass
new_marker.write_text(__import__('json').dumps(agent.siteid.identity(old)))
retained.mkdir()
agent.check_site_artifacts(old)
legacy = siteops.BACKUPS / 'hp_panel_93'
legacy.mkdir()
(siteops.CONFIG / 'hp_panel_110.repository').touch()
(siteops.CONFIG / 'hp_panel_999.unrelated').touch()
agent.reserve_retained_ids(db)
reserved = {row[0] for row in db.execute('SELECT id FROM retired_site_ids')}
check({93, 110}.issubset(reserved) and 999 not in reserved, 'retained legacy IDs are reserved at startup')
print('agent staging OK')
