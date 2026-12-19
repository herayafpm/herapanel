"""The reboot check's own logic: collect() on canned system output, compare() on every kind of damage, and the
admin API client against the real panel binary. No root and no lab; the reboot itself needs the lab."""
import copy
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

ROOT = Path(__file__).parent.parent
tmp = Path(tempfile.mkdtemp())
os.environ['HERA_BIND'] = '127.0.0.1:18777'
sys.path.insert(0, str(Path(__file__).parent))
sys.dont_write_bytecode = True
spec = spec_from_loader('wsl_reboot', SourceFileLoader('wsl_reboot', str(Path(__file__).with_name('wsl-reboot.py'))))
reboot = module_from_spec(spec)
spec.loader.exec_module(reboot)


def check(condition, message):
    if not condition:
        raise AssertionError(message)


# ---- collect(): parsing canned output into a snapshot ----
reboot.DATA = tmp / 'data'
reboot.DATA.mkdir()
db = sqlite3.connect(reboot.DATA / 'hera.db', isolation_level=None)
db.executescript((ROOT / 'src/schema.sql').read_text())
db.executescript("""INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-'),(2,'cust','customer','-');
INSERT INTO plans(id,manager,name,slots,disk) VALUES(1,1,'p',20,100);
INSERT INTO subscriptions(uid,plan) VALUES(2,1);
INSERT INTO sites(id,domain,owner,app,mode) VALUES(1,'one.test',2,'PHP','Native'),(2,'two.test',2,'PHP','Container'),(3,'off.test',2,'PHP','Native');
INSERT INTO deployments(site,cpu,ram,disk,tasks,state,generation) VALUES(1,100,256,1,32,'ready',3),(2,100,256,1,32,'ready',1),(3,100,256,1,32,'stopped',1);
INSERT INTO paused VALUES(3);
INSERT INTO operations(id,site,actor,session,generation,kind,payload,state,result) VALUES(7,1,1,'s',3,'backup','{}','running','{}');""")
now = 1_800_000_000
CANNED = {
    ('systemctl', 'list-unit-files'): "hera-panel.service enabled enabled\nhera-agent.service enabled enabled\nhera-hp_panel_1.service enabled enabled\n",
    ('findmnt',): "/\n/srv/hera/sites/hp_panel_1\n/srv/hera/sites/hp_panel_2\n/mnt/c\n",
    ('losetup',): "/var/lib/hera-agent/hp_panel_1.ext4\n/var/lib/hera-agent/hp_panel_2.ext4\n",
    ('getent',): "root:x:0:0:root:/root:/bin/bash\nhp_panel_1:x:5001:5001::/h:/nologin\nhp_panel_2:x:5002:5002::/h:/nologin\nbob:x:1000:1000::/h:/bin/bash\n",
    ('mariadb', 'SHOW DATABASES'): "information_schema\nhp_panel_1\nhp_panel_2\nmysql\n",
    ('mariadb', 'SELECT User'): "hp_panel_1\nhp_panel_1\nhp_panel_2\n",
    ('ss',): "LISTEN 0 128 127.0.0.1:8787 0.0.0.0:*\nLISTEN 0 128 127.0.0.1:18788 0.0.0.0:*\nLISTEN 0 4096 127.0.0.1:19443 0.0.0.0:*\n",
}


class Fake(reboot.System):
    def __init__(self):
        self.active = {'hera-panel.service': 'active', 'hera-agent.service': 'active', 'hera-hp_panel_1.service': 'active'}
        self.statuses = {'one.test': 200, 'two.test': 200}
        self.markers = {'/srv/hera/sites/hp_panel_1': 'aa', '/srv/hera/sites/hp_panel_2': 'bb'}
        self.beat = now - 5
        self.panel = 200
        self.cgroups = {'hera_hp_panel_1.slice': {'cpu.max': '100000 100000', 'memory.max': '268435456', 'pids.max': '32'}}

    def out(self, *argv):
        if argv[:2] == ('systemctl', 'is-active'):
            return self.active.get(argv[2], 'inactive') + '\n'
        if argv[:2] == ('mariadb', '--no-defaults'):
            query = argv[-1]
            return next(v for k, v in CANNED.items() if k[0] == 'mariadb' and k[1] in query)
        return next(v for k, v in CANNED.items() if argv[:len(k)] == k or (len(k) > 1 and argv[:2] == k))

    def http(self, address, host, path='/'):
        return self.panel if address == (reboot.HOST, reboot.PORT) else self.statuses.get(host)

    def read(self, path):
        parts = Path(path).parts
        return self.cgroups.get(parts[-2], {}).get(parts[-1])

    def marker(self, volume, token=None):
        if token is not None:
            self.markers[volume] = token
        return self.markers.get(volume)

    def heartbeat(self):
        return self.beat


system = Fake()
before = reboot.collect(system, now=now)
check(set(before['units']) == {'hera-panel.service', 'hera-agent.service', 'hera-hp_panel_1.service'}, before['units'])
check(before['units']['hera-panel.service'] == {'enabled': 'enabled', 'active': 'active'}, 'unit state parsed')
check(before['mounts'] == ['/srv/hera/sites/hp_panel_1', '/srv/hera/sites/hp_panel_2'], 'only site volumes')
check(before['accounts'] == {'hp_panel_1': 5001, 'hp_panel_2': 5002}, before['accounts'])
check(before['databases'] == ['hp_panel_1', 'hp_panel_2'] and before['dbusers'] == ['hp_panel_1', 'hp_panel_2'], 'database parsed')
check(before['listeners'] == ['127.0.0.1:18788', '127.0.0.1:19443', '127.0.0.1:8787'], before['listeners'])
check(before['sites']['1'] == dict(domain='one.test', state='ready', generation=3, stopped=False, mode='Native'), before['sites']['1'])
check(before['sites']['3']['stopped'] is True, 'paused site is marked stopped')
check(set(before['http']) == {'1', '2'}, 'only running sites are probed')
check(before['limits'] == {'hp_panel_1': system.cgroups['hera_hp_panel_1.slice']}, before['limits'])
check(before['operations']['7']['state'] == 'running', 'operations read')
check(before['markers']['hp_panel_1'] == 'aa' and before['heartbeat'] == now - 5, 'markers and heartbeat')

# ---- compare() ----
def damaged(mutate, inflight=None):
    after = copy.deepcopy(before)
    after['time'] = now + 600
    after['heartbeat'] = now + 590
    after['operations']['7'] = {'site': 1, 'kind': 'backup', 'state': 'error', 'result': '{"error":"Agen terputus."}'}
    mutate(after)
    return reboot.compare(before, after, inflight)


check(damaged(lambda a: None) == [], 'a clean return has no problems')
check(damaged(lambda a: a['units'].pop('hera-agent.service')) == [('unit', 'hera-agent.service hilang')], 'missing unit')
check(damaged(lambda a: a['units']['hera-panel.service'].update(active='failed'))[0][0] == 'unit', 'unit not active')
check(damaged(lambda a: a['units']['hera-panel.service'].update(enabled='disabled'))[0][0] == 'unit', 'enable changed')
check(damaged(lambda a: a['units'].update({'hera-hp_panel_9.service': {'enabled': 'enabled', 'active': 'active'}}))[0][0] == 'unit', 'unexpected unit')
check(damaged(lambda a: a['mounts'].remove('/srv/hera/sites/hp_panel_2'))[0][0] == 'volume', 'volume gone')
check('ganda' in damaged(lambda a: a['loops'].append('/var/lib/hera-agent/hp_panel_1.ext4'))[0][1], 'duplicate loop device')
check(damaged(lambda a: a['accounts'].update(hp_panel_5=5005))[0][0] == 'akun', 'extra account')
check(damaged(lambda a: a['accounts'].update(hp_panel_1=6000))[0][0] == 'akun', 'uid changed')
check(damaged(lambda a: a['databases'].append('hp_panel_5'))[0][0] == 'database', 'extra database')
check(damaged(lambda a: a['listeners'].remove('127.0.0.1:8787'))[0][0] == 'port', 'port gone')
check(damaged(lambda a: a.update(panel=None))[0][0] == 'panel', 'dashboard down')
check(damaged(lambda a: a['sites']['1'].update(state='failed'))[0][0] == 'situs', 'site not ready again')
check(damaged(lambda a: a['http'].update({'2': 502}))[0][0] == 'situs', 'site answers 502')
check(damaged(lambda a: a['sites']['1'].update(generation=4))[0][0] == 'situs', 'generation bumped')
check(damaged(lambda a: a['sites'].pop('2'))[0][0] == 'situs', 'site row lost')
check(damaged(lambda a: a['operations']['7'].update(state='running'))[0][0] == 'pekerjaan', 'job hangs')
check(damaged(lambda a: a['operations']['7'].update(state='queued'))[0][0] == 'pekerjaan', 'job left queued forever')
check(damaged(lambda a: a['operations'].pop('7'))[0][0] == 'pekerjaan', 'job vanished')
check(damaged(lambda a: a['operations']['7'].update(result='{}'))[0][0] == 'pekerjaan', 'error without message')
check(damaged(lambda a: a['limits']['hp_panel_1'].update({'memory.max': 'max'}))[0][0] == 'batas', 'limit changed')
check(damaged(lambda a: a['markers'].update(hp_panel_2=None))[0][0] == 'data', 'data marker lost')
check(damaged(lambda a: a.update(heartbeat=now))[0][0] == 'monitoring', 'monitor silent')

# A site stopped on purpose is not held to account for HTTP.
check('3' not in before['http'] and damaged(lambda a: a['sites']['3'].update(state='stopped')) == [], 'stopped site stays out of the checks')

# In-flight backup: it must end clearly and must not be repeated on its own.
backup = {'kind': 'backup', 'site': 1, 'job': 7}
check(damaged(lambda a: None, backup) == [], 'interrupted backup ended with a message')
repeated = damaged(lambda a: a['operations'].update({'8': {'site': 1, 'kind': 'backup', 'state': 'done', 'result': '{}'}}), backup)
check(repeated and 'repetisi' not in repeated[0][1] and 'diulang' in repeated[0][1], repeated)
other = damaged(lambda a: a['operations'].update({'8': {'site': 2, 'kind': 'backup', 'state': 'done', 'result': '{}'}}), backup)
check(other == [], 'a backup of another site is not a repeat')

# In-flight install: the new site appears exactly once and must end up ready.
install = {'kind': 'install', 'site': 9, 'domain': 'new.test'}
def installed(a, state='ready', extra=()):
    a['sites']['9'] = dict(domain='new.test', state=state, generation=1, stopped=False, mode='Native')
    a['http']['9'] = 200
    a['units']['hera-hp_panel_9.service'] = {'enabled': 'enabled', 'active': 'active'}
    a['mounts'].append('/srv/hera/sites/hp_panel_9')
    a['accounts']['hp_panel_9'] = 5009
    a['databases'].append('hp_panel_9')
    for name, value in extra:
        a[name].append(value)
check(damaged(installed, install) == [], 'completed install after reboot is fine')
check(damaged(lambda a: installed(a, 'failed'), install)[0][0] == 'instalasi', 'install must complete')
check('ganda' in damaged(lambda a: installed(a, extra=[('loops', '/x/hp_panel_9.ext4'), ('loops', '/x/hp_panel_9.ext4')]), install)[0][1], 'duplicate loop for the new site')
check(damaged(lambda a: (installed(a), a['accounts'].update(hp_panel_90=5090)), install)[0][0] == 'akun', 'hp_panel_90 is not hp_panel_9')

# ---- the admin client against the real panel ----
binary = ROOT / 'target/debug/hera'
work = tmp / 'run'
work.mkdir()
env = dict(os.environ, HERA_DATA=str(work / 'data'), HERA_PROVISION='1', NO_PROXY='127.0.0.1')
demo = subprocess.run([binary, 'init-demo'], cwd=work, env=env, capture_output=True, text=True, check=True).stdout
login = tmp / 'login'
login.write_text(demo)
reboot.LOGIN = login
reboot.DATA = work / 'data'
server = subprocess.Popen([binary, 'serve'], cwd=work, env=env, stdout=subprocess.PIPE)
try:
    server.stdout.readline()
    panel = reboot.Panel()
    site = panel.create_site('reboot-test.example', 'PHP', 'Native')
    check(reboot.deployment_state(reboot.System(), site) == 'queued', 'Deploy queued the install')
    admin_password = dict(line.split() for line in demo.splitlines())['admin']
    try:
        panel.delete_site(site, 'reboot-test.example', 'not the password')
        raise SystemExit('wrong password accepted')
    except RuntimeError as error:
        check('403' in str(error), error)
    # The agent is not running here, so mark the deployment ready by hand to submit a job.
    sqlite3.connect(work / 'data/hera.db').execute("UPDATE deployments SET state='ready' WHERE site=?", (site,)).connection.commit()
    job = panel.backup(site)
    check(panel.job(site, job)['state'] == 'queued', 'backup job accepted and visible')
    panel.delete_site(site, 'reboot-test.example', admin_password)
    check(str(site) in {str(r[0]) for r in reboot.System().panel_db('SELECT site FROM deletions')}, 'deletion requested with now')
    due = reboot.System().panel_db('SELECT due-unixepoch() FROM deletions WHERE site=?', site)[0][0]
    check(due <= 0, 'admin skipped the waiting period')
finally:
    server.terminate()
    server.wait(10)
print('reboot checks OK')
