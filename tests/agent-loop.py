"""Smoke test of the agent scheduler. System actions are faked; no root needed."""
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

LAB = Path(__file__).parent.parent / 'lab'
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
import agent  # noqa: E402
import siteops  # noqa: E402
import siterestore  # noqa: E402
import downloads  # noqa: E402
import dbmove  # noqa: E402

tmp = Path(tempfile.mkdtemp())
agent.dbpath = str(tmp / 'hera.db')
agent.state = tmp / 'state'
siteops.ROOT = siterestore.ROOT = agent.state
siteops.BACKUPS = tmp / 'backups'
siteops.CONFIG = tmp / 'config'
db = sqlite3.connect(agent.dbpath, isolation_level=None)
db.executescript((LAB.parent / 'src/schema.sql').read_text())
db.executescript("""INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-'),(2,'cust','customer','-');
INSERT INTO plans(id,manager,name,slots,disk) VALUES(1,1,'p',10,100);
INSERT INTO subscriptions(uid,plan) VALUES(2,1);""")
for n in range(1, 7):
    db.execute("INSERT INTO sites(id,domain,owner,app,mode) VALUES(?,?,2,'PHP','Native')", (n, f's{n}.test'))
    db.execute("INSERT INTO deployments(site,cpu,ram,disk,tasks,state) VALUES(?,100,256,1,32,?)",
               (n, 'queued' if n <= 4 else 'ready'))

lock = threading.Lock()
live, peak, kinds, log = set(), {'now': 0, 'max': 0}, {}, []

def tracked(group, name, seconds):
    with lock:
        live.add(name)
        kinds.setdefault(group, set()).add(name)
        peak['now'] = len(live); peak['max'] = max(peak['max'], len(live))
        peak[group] = max(peak.get(group, 0), len(kinds[group]))
    time.sleep(seconds)
    with lock:
        live.discard(name)
        kinds[group].discard(name)

agent.setup = lambda site, row: tracked('provision', site['linux_user'], .4)
agent.probe = lambda site, token=None: None
agent.stop = lambda site: None
agent.table.render = lambda active, private: log.append(sorted(s['linux_user'] for s in active))
siterestore.recover = lambda *a: None
agent.bootcheck.settled = lambda: True
agent.bootcheck.drift = lambda site, prefix: 'volume tidak terpasang' if site['linux_user'] == 'hp_panel_5' else None
downloads.start = lambda *a: None
agent.github_bridge.start = lambda *a: None
agent.phpmyadmin.ensure = lambda: False
# This scheduler smoke test must not inspect the host's real module state or services.
module_runs = []
agent.modules.load_state = lambda: {'profile': None, 'modules': {}, 'history': []}
agent.modules.process = lambda *args: module_runs.append('process')
agent.modules.refresh = lambda *args: module_runs.append('refresh')
def perform(db, job, *a):
    tracked(job['kind'], f"hp_panel_{job['site']}", .4)
    return {'message': 'ok'}
siteops.perform = perform

db.execute("INSERT INTO operations(site,actor,session,generation,kind,payload) VALUES(5,1,'s',1,'backup','{}')")
db.execute("INSERT INTO operations(site,actor,session,generation,kind,payload) VALUES(6,1,'s',1,'backup','{}')")

# An account wants a dedicated database: the loop claims the request once and the move holds every site of the account.
db.execute("INSERT INTO dbmodes(owner,wanted,actual,ram) VALUES(2,'Dedicated','Shared',256)")
moves = []
def fake_move(db, owner, *a, **k):
    with lock:
        moves.append((owner, sorted(agent.pool.busy), db.execute('SELECT state FROM dbmodes').fetchone()[0]))
    time.sleep(.5)
    db.execute("UPDATE dbmodes SET state='idle',actual=wanted,leftover='Shared' WHERE owner=?", (owner,))
dbmove.move = fake_move
dbmove.recover = lambda *a: None

class Clock:
    def sleep(self, seconds):
        if stop.is_set():
            raise KeyboardInterrupt
        time.sleep(seconds)
    time = staticmethod(time.time)
stop = threading.Event()
agent.time = Clock()
siteops.time = time
def run():
    try:
        agent.main()
    except KeyboardInterrupt:
        pass


thread = threading.Thread(target=run, daemon=True)
thread.start()

deadline = time.time() + 20
while time.time() < deadline:
    states = [r[0] for r in db.execute('SELECT state FROM deployments')]
    ops = [r[0] for r in db.execute('SELECT state FROM operations')]
    moved = db.execute('SELECT actual FROM dbmodes').fetchone()[0] == 'Dedicated'
    if all(s == 'ready' for s in states) and all(s == 'done' for s in ops) and moved:
        break
    time.sleep(.1)
stop.set()
thread.join(5)

def check(condition, message):
    if not condition:
        raise AssertionError(message)

check(all(r[0] == 'ready' for r in db.execute('SELECT state FROM deployments')), 'all sites provisioned')
check(all(r[0] == 'done' for r in db.execute('SELECT state FROM operations')), 'all operations finished')
check(peak['provision'] == 2, f"provisioning is parallel but capped at 2, saw {peak['provision']}")
check(peak['backup'] == 2, f"two backups run together, saw {peak['backup']}")
check(peak['max'] >= 3, f"different sites overlap, peak {peak['max']}")
messages = dict(db.execute('SELECT site,message FROM deployments'))
check(messages[5] and not messages[6], 'only the ready site that did not come back after boot is provisioned again')
check(not agent.pool.busy and not agent.table.extras, 'nothing left busy or registered')
check('process' in module_runs and 'refresh' in module_runs, 'module scheduling uses the fake module manager')
check(log and log[-1] == ['hp_panel_1', 'hp_panel_2', 'hp_panel_3', 'hp_panel_4', 'hp_panel_5', 'hp_panel_6'], log[-1:])
check(len(moves) == 1, f'the request is claimed exactly once: {moves}')
owner, busy, state = moves[0]
check(owner == 2 and state == 'running', f'the loop marks it running before the task starts: {moves}')
check({f'hp_panel_{n}' for n in range(1, 7)} <= set(busy) and 'dbmove_2' in busy, f'the move holds every site of the account: {busy}')
check(db.execute('SELECT state,actual FROM dbmodes').fetchone()[:] == ('idle', 'Dedicated'), 'and is not started again afterwards')
print('agent loop OK')
