"""Agent side of GitHub push webhooks: when a queued push may run, what gets deployed, and what happens on
failure. Git, the release builder and the route probe are faked; siteops.publish itself runs for real
against a temporary directory. No root needed."""
import io
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

LAB = Path(__file__).parent.parent / 'lab'
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
import agent  # noqa: E402
import siteops  # noqa: E402
import siterestore  # noqa: E402
import webhook  # noqa: E402

tmp = Path(tempfile.mkdtemp())
agent.dbpath = str(tmp / 'hera.db')
agent.state = tmp / 'state'
db = agent.connect()
db.executescript((LAB.parent / 'src/schema.sql').read_text())
db.executescript("""INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-'),(2,'cust','customer','-');
INSERT INTO plans(id,manager,name,slots,disk) VALUES(1,1,'p',20,100);
INSERT INTO subscriptions(uid,plan) VALUES(2,1);""")
for n in range(1, 9):
    db.execute("INSERT INTO sites(id,domain,owner,app,mode) VALUES(?,?,2,'PHP','Native')", (n, f's{n}.test'))
    db.execute("INSERT INTO deployments(site,cpu,ram,disk,tasks,state) VALUES(?,100,256,1,32,'ready')", (n,))
    db.execute("INSERT INTO hooks(site,secret,repo,branch,enabled) VALUES(?,?,'acme/shop','main',1)", (n, 'secret-%d' % n))
sys.stderr = io.StringIO()   # expected tracebacks from injected failures
siterestore.maintenance = lambda name: False
siteops.ROOT = tmp / 'root'
siteops.ROOT.mkdir()

OLD, EVENT, HEAD = 'a' * 40, 'b' * 40, 'c' * 40


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def push(site, commit=EVENT, delivery='d1', received=None):
    db.execute("DELETE FROM hook_pending WHERE site=?", (site,))
    db.execute("INSERT INTO hook_pending(site,commit_id,delivery,received) VALUES(?,?,?,?)",
               (site, commit, delivery, received or int(time.time())))
    db.execute("INSERT INTO hook_runs(site,commit_id,outcome) VALUES(?,?,'queued')", (site, commit))


def last(site):
    r = db.execute("SELECT outcome,message,commit_id FROM hook_runs WHERE site=? ORDER BY id DESC LIMIT 1", (site,)).fetchone()
    return r['outcome'], r['message'], r['commit_id']


def pending(site):
    return db.execute("SELECT count(*) FROM hook_pending WHERE site=?", (site,)).fetchone()[0] == 1


def due(accept=lambda name: True):
    return webhook.due(db, agent.query, agent.descriptor, siterestore.maintenance, accept)


# ---- when a push may run ----
push(1)
got = due()
check(got and got[0]['site'] == 1 and got[1]['linux_user'] == 'hp_panel_1', 'a ready site with an enabled hook is due')
check(due(lambda name: False) is None and pending(1), 'a busy site waits and keeps its push')
siterestore.maintenance = lambda name: True
check(due() is None and pending(1), 'a site in restore maintenance waits')
siterestore.maintenance = lambda name: False
db.execute("INSERT INTO operations(site,actor,session,generation,kind,payload,state) VALUES(1,1,'s',1,'backup','{}','running')")
check(due() is None and pending(1), 'a running operation on the site makes it wait')
db.execute("DELETE FROM operations")
db.execute("UPDATE deployments SET state='running' WHERE site=1")
check(due() is None and pending(1), 'a site that is still installing waits')
db.execute("UPDATE deployments SET state='ready' WHERE site=1")

# Closed out, never deployed: the reason is recorded and the queue entry removed.
cases = [
    (2, "UPDATE hooks SET enabled=0 WHERE site=2", 'dimatikan'),
    (3, "INSERT INTO paused(site) VALUES(3)", 'dihentikan'),
    (4, "INSERT INTO deletions(site,actor,due) VALUES(4,2,unixepoch()+99999)", 'dihentikan'),
]
for site, sql, word in cases:
    db.execute("DELETE FROM hook_pending")
    push(site)
    db.execute(sql)
    check(due() is None and not pending(site), f'site {site}: queue entry removed')
    outcome, message, _ = last(site)
    check(outcome == 'skipped' and word in message, f'site {site}: recorded as skipped ({message})')
db.execute("DELETE FROM hook_pending")
push(5, received=int(time.time()) - webhook.EXPIRES - 5)
check(due() is None and last(5)[0] == 'skipped' and 'lama' in last(5)[1], 'an expired push is dropped')

# ---- claiming: a newer push replaces one that has not started ----
db.execute("DELETE FROM hook_pending")
push(6, delivery='first')
first = db.execute("SELECT * FROM hook_pending WHERE site=6").fetchone()
push(6, commit=HEAD, delivery='second')
check(not webhook.claim(db, first), 'a replaced push cannot be claimed')
check(pending(6), 'and the newer one is still waiting')
second = db.execute("SELECT * FROM hook_pending WHERE site=6").fetchone()
check(webhook.claim(db, second) and not pending(6), 'claiming removes the entry')
check(last(6)[0] == 'running', 'and marks the run as running')
check(not webhook.claim(db, second), 'a push is claimed only once')
webhook.interrupted(db)
check(last(6)[0] == 'failed' and 'terputus' in last(6)[1], 'a run cut off by an agent restart is closed as failed')

# ---- running with a fake publish ----
calls = []
active = {'value': ''}


def fake_publish(site, kind, args, reload, auth):
    auth()
    calls.append((kind, dict(args)))
    return {'commit': HEAD} if kind == 'git' else {'release': HEAD + '-' + '0' * 10}


siteops.publish = fake_publish
siteops.active = lambda name: active['value']
site7 = agent.descriptor(db.execute(agent.query + ' WHERE d.site=7').fetchone())


def run(site_id, commit=EVENT):
    db.execute("DELETE FROM hook_pending")
    push(site_id, commit=commit, delivery='run-%d' % site_id)
    p = db.execute("SELECT * FROM hook_pending WHERE site=?", (site_id,)).fetchone()
    check(webhook.claim(db, p), 'claimed')
    site = agent.descriptor(db.execute(agent.query + ' WHERE d.site=?', (site_id,)).fetchone())
    webhook.run(db, p, site, agent.query, lambda s: None)


run(7)
check(calls == [('git', {'branch': 'main'}), ('publish', {'branch': 'main', 'commit': HEAD})],
      f'the head of the branch is published, not the commit named in the event: {calls}')
check(last(7) == ('deployed', 'Diterbitkan.', HEAD), f'recorded as deployed with the real commit: {last(7)}')

calls.clear()
active['value'] = HEAD + '-' + '1' * 10
run(7)
check([c[0] for c in calls] == ['git'] and last(7)[0] == 'unchanged', 'an already active commit is not published again')
active['value'] = ''

# Failures: our own messages are shown, command lines and paths are not.
def failing(error):
    def publish(site, kind, args, reload, auth):
        auth()
        raise error
    return publish


siteops.publish = failing(ValueError('Cabang tidak valid.'))
run(7)
check(last(7)[0] == 'failed' and 'Cabang tidak valid.' in last(7)[1], f'a known problem is explained: {last(7)}')
siteops.publish = failing(subprocess.CalledProcessError(128, ['git', '--git-dir=/var/lib/hera-git/hp_panel_7', 'fetch']))
run(7)
check(last(7)[0] == 'failed' and 'git' not in last(7)[1] and '/var/lib' not in last(7)[1] and 'jurnal' in last(7)[1],
      f'an unexpected error does not leak commands or paths: {last(7)}')

# The hook is switched off after the run started but before it publishes.
def switching_off(site, kind, args, reload, auth):
    db.execute("UPDATE hooks SET enabled=0 WHERE site=7")
    auth()
    raise AssertionError('must not get here')


siteops.publish = switching_off
run(7)
check(last(7)[0] == 'failed' and 'Pengaturan webhook berubah.' in last(7)[1], f'a changed setting stops the run: {last(7)}')
db.execute("UPDATE hooks SET enabled=1 WHERE site=7")

# The secret is rotated mid-run.
def rotating(site, kind, args, reload, auth):
    db.execute("UPDATE hooks SET secret='new' WHERE site=7")
    auth()


siteops.publish = rotating
run(7)
check(last(7)[0] == 'failed' and 'Pengaturan webhook berubah.' in last(7)[1], 'a rotated secret stops the run')

# ---- the real siteops.publish: a release that fails its probe is rolled back ----
import importlib  # noqa: E402
importlib.reload(siteops)
siteops.ROOT = tmp / 'root'
branch_head = {'value': HEAD}
siteops.git = lambda name, *a: (branch_head['value'] + '\n').encode() if 'rev-parse' in a else b''
siteops.local = lambda name, kind, f, commit, app: {'release': commit + '-' + 'e' * 10}
siteops.subprocess = type('S', (), {'run': staticmethod(lambda *a, **k: None), 'TimeoutExpired': subprocess.TimeoutExpired,
                                    'CalledProcessError': subprocess.CalledProcessError, 'PIPE': subprocess.PIPE})
db.execute("UPDATE hooks SET enabled=1 WHERE site=8")
pointer = siteops.ROOT / 'hp_panel_8.release'
before = OLD + '-' + '9' * 10
pointer.write_text(before)
reloads = []
site8 = agent.descriptor(db.execute(agent.query + ' WHERE d.site=8').fetchone())


def run8(reload):
    db.execute("DELETE FROM hook_pending")
    push(8, delivery='x%d' % len(reloads))
    p = db.execute("SELECT * FROM hook_pending WHERE site=8").fetchone()
    webhook.claim(db, p)
    webhook.run(db, p, site8, agent.query, reload)


def bad_probe(site):
    reloads.append(pointer.read_text())
    if len(reloads) == 1:
        raise RuntimeError('probe failed')


run8(bad_probe)
check(reloads[0].startswith(HEAD), 'the new release was live when it was probed')
check(pointer.read_text() == before, 'the previous release is restored after a failed probe')
check(len(reloads) == 2 and reloads[1] == before, 'and reloaded again so the old code is served')
check(last(8)[0] == 'failed', f'recorded as failed: {last(8)}')
check(not (siteops.ROOT / 'hp_panel_8.previous').exists(), 'a failed release does not become the rollback target')

reloads.clear()
run8(lambda site: reloads.append(pointer.read_text()))
check(pointer.read_text().startswith(HEAD) and last(8)[0] == 'deployed', 'a healthy release stays')
check((siteops.ROOT / 'hp_panel_8.previous').read_text() == before, 'and the old one is kept for manual rollback')
print('agent hooks OK')
