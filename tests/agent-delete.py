"""Agent handling of site deletion and failed installs. System actions are faked; no root needed."""
import contextlib
import io
import sqlite3
import sys
import tempfile
from pathlib import Path

LAB = Path(__file__).parent.parent / 'lab'
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
import agent  # noqa: E402
import installretry  # noqa: E402
import sitepurge  # noqa: E402
import siterestore  # noqa: E402

tmp = Path(tempfile.mkdtemp())
agent.dbpath = str(tmp / 'hera.db')
agent.state = tmp / 'state'
db = agent.connect()
db.executescript((LAB.parent / 'src/schema.sql').read_text())
db.executescript("""INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-'),(2,'cust','customer','-');
INSERT INTO plans(id,manager,name,slots,disk) VALUES(1,1,'p',20,100);
INSERT INTO subscriptions(uid,plan) VALUES(2,1);""")
for n in range(1, 8):
    db.execute("INSERT INTO sites(id,domain,owner,app,mode) VALUES(?,?,2,'PHP','Native')", (n, f's{n}.test'))
    db.execute("INSERT INTO deployments(site,cpu,ram,disk,tasks,state) VALUES(?,100,256,1,32,'ready')", (n,))
sys.stderr = io.StringIO()   # expected tracebacks from the injected failures
agent.table.render = lambda active, private: None
agent.probe = lambda site, token=None: None
agent.stop = lambda site: None
siterestore.maintenance = lambda name: False


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def exists(table, column, value):
    return db.execute(f'SELECT count(*) FROM {table} WHERE {column}=?', (value,)).fetchone()[0] > 0


# ---- deletion ----
purged = []
agent.sitepurge.purge = lambda site, stop: purged.append(site['linux_user']) or 'f' * 64
db.execute("INSERT INTO operations(site,actor,session,generation,kind,payload,state) VALUES(1,1,'s',1,'backup','{}','done')")
db.execute("INSERT INTO deletions(site,actor,due) VALUES(1,2,unixepoch()-5)")
db.execute("INSERT INTO deletions(site,actor,due) VALUES(2,2,unixepoch()+86400)")
check(db.execute(agent.query + ' WHERE d.site=2').fetchone()['stopped'] == 1, 'a site waiting for deletion is stopped')
check(agent.needs_reconcile(db.execute(agent.query + ' WHERE d.site=2').fetchone()), 'and gets stopped by the normal loop')

agent.purge_task(db, 2)
check(purged == [] and exists('deletions', 'site', 2) and exists('sites', 'id', 2), 'nothing happens before the wait is over')
agent.purge_task(db, 1)
check(purged == ['hp_panel_1'], 'due site purged once')
for table, column in (('sites', 'id'), ('deployments', 'site'), ('deletions', 'site'), ('operations', 'site')):
    check(not exists(table, column, 1), f'{table} row removed after the purge')
check(exists('sites', 'id', 3), 'other sites are untouched')
agent.purge_task(db, 1)
check(purged == ['hp_panel_1'], 'a finished site is not purged twice')

# Cancelled before it started: the request is gone, so nothing runs.
db.execute("INSERT INTO deletions(site,actor,due) VALUES(3,2,unixepoch()-5)")
db.execute("DELETE FROM deletions WHERE site=3")
agent.purge_task(db, 3)
check('hp_panel_3' not in purged and exists('sites', 'id', 3), 'cancelled request is never purged')

# A failure is reported with the step, keeps the data rows and can be retried.
def failing(site, stop):
    raise sitepurge.PurgeError('volume')
agent.sitepurge.purge = failing
db.execute("INSERT INTO deletions(site,actor,due) VALUES(4,2,unixepoch()-5)")
agent.purge_task(db, 4)
row = db.execute('SELECT phase,message FROM deletions WHERE site=4').fetchone()
check(row['phase'] == 'failed' and 'volume' in row['message'] and exists('sites', 'id', 4), 'failure recorded, rows kept')
agent.purge_task(db, 4)
check(db.execute('SELECT phase FROM deletions WHERE site=4').fetchone()[0] == 'failed', 'failed stays failed until an admin retries')
db.execute("UPDATE deletions SET phase='waiting',due=unixepoch() WHERE site=4")
agent.sitepurge.purge = lambda site, stop: 'e' * 64
agent.purge_task(db, 4)
check(not exists('sites', 'id', 4), 'admin retry completes the removal')

# Interrupted while purging: the next run picks the same request up again.
db.execute("INSERT INTO deletions(site,actor,due,phase) VALUES(5,2,unixepoch()-5,'purging')")
agent.purge_task(db, 5)
check(not exists('sites', 'id', 5), 'a purge that was running when the agent stopped is resumed')

# ---- failed installs ----
def broken(site, row):
    raise RuntimeError('install failed')
agent.setup = broken
installs = []


def attempt(site_id):
    row = db.execute(agent.query + ' WHERE d.site=?', (site_id,)).fetchone()
    agent.reconcile(db, row)
    return db.execute('SELECT state,message FROM deployments WHERE site=?', (site_id,)).fetchone()


def retry_row(site_id):
    return db.execute('SELECT attempts,next-unixepoch() AS wait FROM retries WHERE site=?', (site_id,)).fetchone()


db.execute("UPDATE deployments SET state='queued' WHERE site=6")
for number, delay in enumerate((60, 300, 900), 1):
    state = attempt(6)
    check(state['state'] == 'failed' and f'{number}/3' in state['message'], state['message'])
    info = retry_row(6)
    check(info['attempts'] == number and delay - 5 <= info['wait'] <= delay, f'wait {delay}s, saw {dict(info)}')
    check(installretry.requeue(db) == 0, 'not retried before the wait is over')
    db.execute('UPDATE retries SET next=unixepoch()-1 WHERE site=6')
    check(installretry.requeue(db) == 1, 'retried once the wait is over')
    check(db.execute('SELECT state FROM deployments WHERE site=6').fetchone()[0] == 'queued', 'queued for the normal loop')
state = attempt(6)
check(state['state'] == 'failed' and 'manual' in state['message'] and '3 percobaan' in state['message'], state['message'])
check(retry_row(6)['attempts'] == 4 and retry_row(6)['wait'] <= 0, 'exhausted')
check(retry_row(6)['attempts'] == 4, 'four failures: the first attempt and three retries')
check(installretry.requeue(db) == 0, 'no automatic retry after the last one')

# A manual retry is a new generation and gets a fresh set of retries.
db.execute("UPDATE deployments SET state='queued',generation=generation+1 WHERE site=6")
state = attempt(6)
check('1/3' in state['message'] and retry_row(6)['attempts'] == 1, 'new generation starts counting again')

# Paused sites and sites waiting for deletion are never retried automatically.
db.execute("UPDATE deployments SET state='queued' WHERE site=7")
attempt(7)
db.execute('UPDATE retries SET next=unixepoch()-1 WHERE site=7')
db.execute("INSERT INTO paused VALUES(7)")
check(installretry.requeue(db) == 0, 'paused site is not retried')
db.execute("DELETE FROM paused WHERE site=7")
db.execute("INSERT INTO deletions(site,actor,due) VALUES(7,2,unixepoch()+99999)")
check(installretry.requeue(db) == 0, 'site waiting for deletion is not retried')
db.execute("DELETE FROM deletions WHERE site=7")
check(installretry.requeue(db) == 1, 'and is retried again once it is a normal site')

# Success clears the counters.
agent.setup = lambda site, row: None
check(attempt(7)['state'] == 'ready' and retry_row(7) is None, 'a successful install clears its retry counter')
sys.stderr = sys.__stderr__
print('agent delete OK')
