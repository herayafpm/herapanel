"""Module planner and installer, with a fake runner: no apt, no systemd. Checks the planning rules, the apply order,
failure handling and resume, dry run, and the agent side against the real schema. No root needed."""
import copy
import json
import os
import sqlite3
import stat
import sys
import tempfile
from pathlib import Path

LAB = Path(__file__).parent.parent / 'lab'
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
tmp = Path(tempfile.mkdtemp())
os.environ['HERA_MODULES_STATE'] = str(tmp / 'modules.json')
os.environ['HERA_WEB_SERVER_FILE'] = str(tmp / 'web_server')
os.environ['HERA_RAM_MB'] = '8192'
import modules  # noqa: E402

catalog = modules.load_catalog()
fresh = lambda: dict(profile=None, modules={}, history=[])
names = lambda p: [(s['module'], s['action']) for s in p['steps']]


def raises(fn, text):
    try:
        fn()
    except modules.PlanError as error:
        assert text in str(error), error
        return
    raise AssertionError('PlanError expected: ' + text)


# Catalog validation.
bad = copy.deepcopy(catalog)
bad['modules']['php']['requires'] = ['native']
raises(lambda: modules.validate(bad), 'melingkar')
bad = copy.deepcopy(catalog)
bad['modules']['git']['requires'] = ['tidak-ada']
raises(lambda: modules.validate(bad), 'tidak ada')
bad = copy.deepcopy(catalog)
bad['modules']['git']['install']['packages'] = ['--force-yes']
raises(lambda: modules.validate(bad), 'paket tidak valid')
bad = copy.deepcopy(catalog)
bad['modules']['git']['install']['packages'] = ['git; rm -rf /']
raises(lambda: modules.validate(bad), 'paket tidak valid')
bad = copy.deepcopy(catalog)
bad['modules']['git']['check'] = [{'shell': 'x'}]
raises(lambda: modules.validate(bad), 'kesehatan')
bad = copy.deepcopy(catalog)
bad['modules']['core']['available'] = False
raises(lambda: modules.validate(bad), 'wajib')
bad = copy.deepcopy(catalog)
bad['profiles']['standard']['install'].append('hantu')
raises(lambda: modules.validate(bad), 'Profil standard')

# Planning: dependencies first, reasons, profiles.
p = modules.plan(catalog, fresh(), dict(add=['roundcube']))
order = [s['module'] for s in p['steps']]
assert order.index('webserver') < order.index('php') < order.index('roundcube'), order
assert order.index('mail') < order.index('roundcube'), order
assert next(s for s in p['steps'] if s['module'] == 'mail')['reason'].startswith('dependensi'), p['steps']
assert next(s for s in p['steps'] if s['module'] == 'roundcube')['reason'] == 'diminta'
assert p['ok'] and p['disk_mb'] > 0, p

minimal = modules.plan(catalog, fresh(), dict(profile='minimal'))
required = {m for m, c in catalog['modules'].items() if c.get('required')}
assert {s['module'] for s in minimal['steps']} == required, minimal['steps']
web = modules.plan(catalog, fresh(), dict(profile='standard'))
assert {'mariadb', 'git', 'phpmyadmin'} <= {s['module'] for s in web['steps']}
assert 'mail' not in {s['module'] for s in web['steps']}
assert 'container' not in {s['module'] for s in web['steps']}
assert {'php8.3-fpm', 'php8.3-opcache', 'php8.4-fpm', 'php8.4-opcache', 'phpmyadmin', 'git'} <= set(web['packages']), web['packages']
full = modules.plan(catalog, fresh(), dict(profile='full'))
assert {'mail', 'roundcube', 'powerdns', 'reseller'} <= {s['module'] for s in full['steps']}
pdns_plan = modules.plan(catalog, fresh(), dict(add=['powerdns']))
pdns_step = next(s for s in pdns_plan['steps'] if s['module'] == 'powerdns')
assert pdns_plan['ok'] and pdns_step['action'] == 'install' and 'powerdns' not in pdns_plan['manual'], pdns_plan
assert 'pdns-server' in pdns_plan['packages'] and 'pdns-backend-sqlite3' in pdns_plan['packages'], pdns_plan
assert ['python3', '/opt/hera/deploy/install-powerdns.py'] in [
    a for a in (catalog['modules']['powerdns'].get('install') or {}).get('scripts', [])], catalog['modules']['powerdns']
raises(lambda: modules.plan(catalog, fresh(), dict(profile='ngawur')), 'Profil')
raises(lambda: modules.plan(catalog, fresh(), dict(add=['hantu'])), 'tidak dikenal')
raises(lambda: modules.plan(catalog, fresh(), dict(add=['git'], remove=['git'])), 'sekaligus')

# Small-RAM gates: the basic profile fits 1 GiB; optional heavy modules are blocked or warned.
base_1g = modules.plan(catalog, fresh(), dict(profile='standard'), memory_mb=1024)
assert base_1g['ok'] and not base_1g['blocked'], base_1g
blocked_container = modules.plan(catalog, fresh(), dict(add=['container']), memory_mb=2048)
assert not blocked_container['ok'] and any(b['module'] == 'container' and 'RAM minimal 3584' in b['reason']
                                           for b in blocked_container['blocked']), blocked_container
# A 4 GB VPS commonly reports ~3.9 GiB; allow the module with a warning below the recommended 4096 MiB.
allowed_4g = modules.plan(catalog, fresh(), dict(add=['container']), memory_mb=3915)
assert allowed_4g['ok'] and 'container' in [s['module'] for s in allowed_4g['steps']], allowed_4g
assert any('RAM disarankan 4096' in w for w in allowed_4g['warnings']), allowed_4g
allowed_container = modules.plan(catalog, fresh(), dict(add=['container']), memory_mb=4096)
assert allowed_container['ok'] and 'container' in [s['module'] for s in allowed_container['steps']], allowed_container
blocked_mail = modules.plan(catalog, fresh(), dict(add=['mail']), memory_mb=1024)
assert not blocked_mail['ok'] and any(b['module'] == 'mail' for b in blocked_mail['blocked']), blocked_mail
warned_mail = modules.plan(catalog, fresh(), dict(add=['mail']), memory_mb=2048)
assert warned_mail['ok'] and any('RAM disarankan 4096' in w for w in warned_mail['warnings']), warned_mail
assert modules.plan(catalog, fresh(), dict(profile='standard'), memory_mb=1024)['memory_mb'] == 1024

# An unavailable module is blocked, with its reason, and never planned.
gone = copy.deepcopy(catalog)
gone['modules']['git']['available'] = False
gone['modules']['git']['availability'] = 'Belum tersedia di uji ini.'
ols = modules.plan(gone, fresh(), dict(add=['git']))
assert not ols['ok'] and ols['blocked'][0]['module'] == 'git' and ols['blocked'][0]['reason'], ols
assert 'git' not in [s['module'] for s in ols['steps']]

# OpenLiteSpeed is a choice made at installation: it replaces Nginx as the required web server.
assert catalog['modules']['openlitespeed']['experimental'] and catalog['modules']['openlitespeed'].get('available', True)
pick = modules.plan(catalog, fresh(), dict(profile='standard', web_server='openlitespeed'))
ids = [s['module'] for s in pick['steps']]
assert 'openlitespeed' in ids and 'webserver' not in ids, ids
assert ids.index('openlitespeed') < ids.index('php'), 'PHP now waits for OpenLiteSpeed, not Nginx'
assert pick['web_server'] == 'openlitespeed' and 'openlitespeed' in pick['manual'], pick
assert pick['warnings'] and 'Eksperimental' in pick['warnings'][0], 'experimental modules carry a warning'
assert modules.plan(catalog, fresh(), dict(profile='standard'))['warnings'] == [], 'Nginx plans carry none'
default = modules.plan(catalog, fresh(), dict(profile='standard'))
assert default['web_server'] == 'nginx' and 'webserver' in [s['module'] for s in default['steps']] and 'openlitespeed' not in [s['module'] for s in default['steps']]
raises(lambda: modules.plan(catalog, fresh(), dict(profile='standard', web_server='apache')), 'Web server')
assert 'web_server' not in json.dumps(catalog), 'the catalog itself is never rewritten by a choice'
assert catalog['modules']['webserver']['required'] and 'webserver' in catalog['modules']['php']['requires']

# Both at once are in conflict, and a running server is never swapped by a plan.
state = fresh()
for mid in ('core', 'webserver'):
    modules.record(state, mid, True)
conflict = modules.plan(catalog, state, dict(add=['openlitespeed']))
assert not conflict['ok'] and any('Bertentangan' in b['reason'] for b in conflict['blocked']), conflict
swap = modules.plan(catalog, state, dict(web_server='openlitespeed', profile='standard'))
assert not swap['ok'] and any('migrasi' in b['reason'] for b in swap['blocked']), swap
assert not [s for s in swap['steps'] if s['module'] == 'openlitespeed'], 'nothing is planned for the swap'
same = modules.plan(catalog, state, dict(web_server='nginx', add=['git']))
assert same['ok'] and [s['module'] for s in same['steps']][-1] == 'git', same
state = fresh()
for mid in ('core', 'openlitespeed'):
    modules.record(state, mid, True)
assert modules.current_web_server(catalog, state) == 'openlitespeed'
after = modules.plan(catalog, state, dict(add=['git']))
assert after['web_server'] == 'openlitespeed' and 'webserver' not in [s['module'] for s in after['steps']], 'a running OpenLiteSpeed stays the choice'
back = modules.plan(catalog, state, dict(web_server='nginx'))
assert not back['ok'] and any('migrasi' in b['reason'] for b in back['blocked']), back
assert '--web-server openlitespeed' in modules.command_for(dict(profile='standard', web_server='openlitespeed'))

# Installed state: nothing to do, enable versus install, and disabling rules.
state = fresh()
for mid in modules.closure(catalog, ['roundcube', 'backup']):
    modules.record(state, mid, True)
idle = modules.plan(catalog, state, dict(add=['roundcube']))
assert idle['steps'] == [] and idle['ok'] and idle['summary'] == 'Tidak ada perubahan.', idle
off = modules.plan(catalog, state, dict(remove=['mail']))
assert not off['ok'] and any('Roundcube' in b['reason'] for b in off['blocked']), off
both = modules.plan(catalog, state, dict(remove=['roundcube', 'mail']))
assert both['ok'] and names(both) == [('roundcube', 'disable'), ('mail', 'disable')], names(both)
core = modules.plan(catalog, state, dict(remove=['core']))
assert not core['ok'] and 'wajib' in core['blocked'][0]['reason']
never = modules.plan(catalog, state, dict(remove=['git']))
assert not never['ok'] and 'belum terpasang' in never['blocked'][0]['reason']
used = modules.plan(catalog, state, dict(remove=['roundcube']), {'roundcube': ['2 domain email memakai webmail.']})
assert not used['ok'] and '2 domain' in used['blocked'][0]['reason'], used
state['modules']['roundcube']['enabled'] = False
again = modules.plan(catalog, state, dict(add=['roundcube']))
assert names(again) == [('roundcube', 'enable')], again

# Detection follows the installation choice: an OpenLiteSpeed unit named hera-sites must not be recorded
# as the Nginx module (and a stray OLS binary must not appear on an Nginx installation).
original_health = modules.health
seen = []
def detect_health(catalog, mid, runner=modules.run):
    seen.append(mid)
    return (mid == 'openlitespeed', '')
modules.health = detect_health
try:
    modules.webserver.write('openlitespeed')
    state = fresh()
    found = modules.detect(catalog, state, runner=lambda argv: 0)
    assert found == ['openlitespeed'] and 'webserver' not in seen and 'openlitespeed' in seen, (found, seen)
    modules.webserver.write('nginx')
    state = fresh()
    seen.clear()
    found = modules.detect(catalog, state, runner=lambda argv: 0)
    assert found == [] and 'webserver' in seen and 'openlitespeed' not in seen, (found, seen)
finally:
    modules.health = original_health

# Required modules cannot be asked away by naming a profile either.
assert all(m in {s['module'] for s in modules.plan(catalog, fresh(), dict(profile='minimal'))['steps']} for m in required)

# The command shown to the admin repeats the request exactly and cannot be shaped by it.
command = modules.command_for(dict(profile='standard', add=['mail'], remove=['git']))
assert command.startswith('sudo python3 ') and '--checkpoint' in command and '--profile standard' in command and '--add mail' in command and '--remove git' in command, command

# A checkpoint must be created and verified before the risky apply runs.
class FakeRunner:
    def __init__(self, backup_ok=True, listed=True):
        self.calls = []
        self.backup_ok = backup_ok
        self.listed = listed
    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        class Done:
            returncode = 0
            stderr = ''
            stdout = ''
        if 'backup' in argv:
            if not self.backup_ok:
                Done.returncode = 1
                Done.stdout = '{"error":"disk penuh"}'
            else:
                Done.stdout = json.dumps({'snapshot': 'a' * 64})
        elif 'list' in argv:
            Done.stdout = ('a' * 64) if self.listed else 'b' * 64
        return Done()
fake_runner = FakeRunner()
checkpoint_id = modules.create_checkpoint(runner=fake_runner, out=lambda *_: None)
assert checkpoint_id == 'a' * 64 and len(fake_runner.calls) == 2
assert fake_runner.calls[0][-3:] == ['panelstate.py', 'backup', '--keep'] or 'backup' in fake_runner.calls[0]
try:
    modules.create_checkpoint(runner=FakeRunner(backup_ok=False), out=lambda *_: None)
    raise AssertionError('failed backup accepted as checkpoint')
except RuntimeError as error:
    assert 'gagal' in str(error).lower()
try:
    modules.create_checkpoint(runner=FakeRunner(listed=False), out=lambda *_: None)
    raise AssertionError('unlisted snapshot accepted as checkpoint')
except RuntimeError as error:
    assert 'tidak terverifikasi' in str(error)
import shlex  # noqa: E402
assert shlex.split(modules.command_for(dict(add=['mail; reboot'])))[-1] == 'mail; reboot', 'quoted as one argument'

# Apply with a fake runner.
ran, saved = [], []
runner = lambda argv: ran.append(argv)
healthy = lambda mid: (True, '')
base = fresh()
modules.record(base, 'core', True)
simple = modules.plan(catalog, base, dict(add=['git', 'backup']))
state = copy.deepcopy(base)
log = []
ok, message = modules.apply(catalog, state, simple, runner, healthy, out=log.append, save=lambda s: saved.append(json.dumps(s)))
assert ok, message
apt = [a[-1] for a in ran if a[0] == 'apt-get']
assert apt == ['git', 'restic'], ran
assert all(state['modules'][m]['enabled'] for m in ('git', 'backup', 'core')), state
assert 'git' in state['modules'] and 'backup' in state['modules'], state
assert len(saved) >= 2, 'state is saved after every module'
assert all(h['result'] == 'ok' and h['actor'] == 'cli' for h in state['history'])

# A blocked or manual plan never runs anything.
ran.clear()
ok, message = modules.apply(catalog, fresh(), ols, runner, healthy, out=log.append, save=lambda s: None)
assert not ok and not ran and 'ditahan' in message
manual = modules.plan(catalog, fresh(), dict(profile='minimal'))
assert manual['manual'], manual
ok, message = modules.apply(catalog, fresh(), manual, runner, healthy, out=log.append, save=lambda s: None)
assert not ok and not ran and 'manual' in message, message

# Failure stops at the failing module, keeps what finished, and a second run resumes from there.
state, ran = fresh(), []
for mid in ('core', 'webserver', 'php', 'native', 'backup', 'monitoring'):
    modules.record(state, mid, True)
state['modules'].pop('backup')
chain = modules.plan(catalog, state, dict(add=['mariadb', 'git']))
assert names(chain)[0][1] == 'install' and len(chain['steps']) == 2, chain
fail_on = {'mariadb'}
sick = lambda mid: (mid not in fail_on, 'service: mariadb')
saved = []
ok, message = modules.apply(catalog, state, chain, runner, sick, out=log.append, save=lambda s: saved.append(copy.deepcopy(s)))
assert not ok and 'MariaDB' in message and 'mariadb' not in state['modules'], (message, state['modules'].keys())
assert state['history'][-1]['result'] == 'gagal' and 'git' not in state['modules']
assert saved, 'state saved on failure'
fail_on.clear()
resume = modules.plan(catalog, state, dict(add=['mariadb', 'git']))
assert [s['module'] for s in resume['steps']] == [s['module'] for s in chain['steps']], 'resume keeps unfinished steps'
ok, message = modules.apply(catalog, state, resume, runner, sick, out=log.append, save=lambda s: None)
assert ok and 'mariadb' in state['modules'] and 'git' in state['modules'], message

# A command that fails stops the run too.
state, boom = copy.deepcopy(base), lambda argv: (_ for _ in ()).throw(RuntimeError('apt gagal'))
ok, message = modules.apply(catalog, state, simple, boom, healthy, out=log.append, save=lambda s: None)
assert not ok and 'apt gagal' in message and set(state['modules']) == {'core'}, (message, state['modules'])

# Dry run runs and records nothing, but still shows the commands.
state, ran, log = copy.deepcopy(base), [], []
ok, message = modules.apply(catalog, state, simple, runner, healthy, dry_run=True, out=log.append, save=lambda s: saved.append('dry'))
assert ok and not ran and set(state['modules']) == {'core'} and not state['history'] and 'uji coba' in message
assert any('apt-get' in line for line in log), log

# A module provided by another one is not installed twice.
state, ran = fresh(), []
for mid in ('core', 'webserver', 'php', 'native', 'backup', 'monitoring'):
    modules.record(state, mid, True)
mail = modules.plan(catalog, state, dict(add=['roundcube']))
modules.apply(catalog, state, mail, runner, healthy, out=log.append, save=lambda s: None)
assert sum(1 for a in ran if 'install-mail-wsl.py' in ' '.join(a)) == 1, ran
assert 'roundcube' in state['modules'] and 'mail' in state['modules']

# Disabling a module runs its own cleanup script and stops its services.
state = fresh()
modules.record(state, 'phpmyadmin', True)
off_admin = modules.plan(catalog, state, dict(remove=['phpmyadmin']), memory_mb=4096)
assert off_admin['ok'] and names(off_admin) == [('phpmyadmin', 'disable')], off_admin
admin_commands = modules.commands(catalog, off_admin['steps'][0])
assert any('phpmyadmin.stop_ready' in ' '.join(argv) for argv in admin_commands), admin_commands
assert any('hera-phpmyadmin.service' in argv for argv in admin_commands), admin_commands
ran = []
ok, _ = modules.apply(catalog, state, off_admin, lambda argv: ran.append(argv), lambda mid: (True, ''), out=log.append, save=lambda s: None)
assert ok and state['modules']['phpmyadmin']['enabled'] is False and any('phpmyadmin.stop_ready' in ' '.join(argv) for argv in ran), ran

# State file: atomic, private, survives a round trip, and a lock excludes a second runner.
path = tmp / 'sub' / 'state.json'
state = fresh()
modules.record(state, 'git', True)
modules.save_state(state, path)
assert stat.S_IMODE(path.stat().st_mode) == 0o600
assert modules.load_state(path)['modules']['git']['enabled'] is True
assert modules.load_state(tmp / 'none.json')['modules'] == {}
assert not [f for f in path.parent.iterdir() if f.name.startswith('.modules-')], 'no temp files left'
first = modules.lock()
try:
    try:
        modules.lock()
        raise AssertionError('second lock must fail')
    except modules.Locked:
        pass
finally:
    first.close()
modules.lock().close()

# Health checks come from the catalog and a failing one names itself.
ok, detail = modules.health(catalog, 'git', lambda argv: 1)
assert not ok and detail
assert modules.passes({'service': 'nginx'}, lambda argv: 3) is False
assert modules.passes({'service': 'nginx'}, lambda argv: 0) is True
assert modules.passes({'file': str(path)}) and not modules.passes({'file': str(tmp / 'x')})

# Dashboard info never carries install scripts.
shown = json.dumps(modules.info(catalog, 'mail'))
assert 'install-mail-wsl' not in shown and 'scripts' not in shown, shown

# Agent side against the real schema.
db = sqlite3.connect(':memory:')
db.row_factory = sqlite3.Row
db.executescript((LAB.parent / 'src/schema.sql').read_text())
db.execute("INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-'),(2,'r','reseller','-')")
state = fresh()
modules.record(state, 'git', True)
modules.refresh(db, catalog, state, runner=lambda argv: 0)
rows = {r['id']: r for r in db.execute('SELECT * FROM modules')}
assert set(rows) == set(catalog['modules']) and rows['git']['installed'] == 1 and rows['mail']['installed'] == 0
assert json.loads(rows['git']['info'])['name'] == catalog['modules']['git']['name']
modules.refresh(db, catalog, state, runner=lambda argv: 0)
assert db.execute('SELECT count(*) FROM modules').fetchone()[0] == len(catalog['modules']), 'refresh upserts'
db.execute('INSERT INTO module_plans(actor,request) VALUES(1,?)', (json.dumps(dict(profile='standard', add=[], remove=[])),))
db.execute('INSERT INTO module_plans(actor,request) VALUES(1,?)', (json.dumps(dict(add=['hantu'])),))
modules.process(db, catalog, state, lambda: {})
done, error = db.execute('SELECT state,result FROM module_plans ORDER BY id').fetchall()
assert done['state'] == 'done' and json.loads(done['result'])['command'].startswith('sudo python3 '), done['result']
assert error['state'] == 'error' and 'error' in json.loads(error['result'])
usage = modules.usage_from_db(db, tmp)
assert usage['reseller'] and 'mail' not in usage, usage
# Alias/domain files share the hp_panel_*.json glob; only a site ID profile may count as DNS state.
(tmp / 'hp_panel_5.domains.json').write_text(json.dumps(['www.example.test']))
(tmp / 'hp_panel_5.json').write_text(json.dumps({'provider': 'manual', 'domain': 'example.test', 'ipv4': '192.0.2.10'}))
assert 'powerdns' not in modules.usage_from_db(db, tmp)
(tmp / 'hp_panel_5.json').write_text('[]')
assert 'powerdns' not in modules.usage_from_db(db, tmp), 'non-object profile is ignored'
(tmp / 'hp_panel_5.json').write_text(json.dumps({'provider': 'powerdns', 'domain': 'example.test', 'ipv4': '192.0.2.10'}))
assert 'powerdns' in modules.usage_from_db(db, tmp)
assert not modules.usage_from_db(sqlite3.connect(':memory:'), tmp / 'empty'), 'missing tables never raise'
print('modules OK')
