"""Agent scheduling rules. Runs without root: no system service is touched."""
import sqlite3
import sys
import threading
from pathlib import Path

LAB = Path(__file__).parent.parent / 'lab'
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
from workpool import Pool, RouteTable  # noqa: E402


def check(condition, message):
    if not condition:
        raise AssertionError(message)


# Different sites run at the same time: all three must reach the barrier.
barrier = threading.Barrier(3, timeout=5)
pool = Pool(workers=4, lanes={'heavy': 2, 'restore_full': 1})
finished = []
futures = [pool.submit(name, 'heavy' if name != 'c' else None, lambda db, n: (barrier.wait(), finished.append(n)), name)
           for name in ('a', 'b', 'c') if pool.can(name, 'heavy' if name != 'c' else None)]
check(len(futures) == 3, 'three sites should start in parallel')
for future in futures:
    future.result(timeout=5)
check(sorted(finished) == ['a', 'b', 'c'], 'all tasks ran')
check(pool.active() == 0, 'busy set is empty afterwards')

# One task per site, lane caps and the worker cap.
release = threading.Event()
started = threading.Semaphore(0)
def hold(db):
    started.release()
    release.wait(5)
pool.submit('x', 'heavy', hold); pool.submit('y', 'heavy', hold)
started.acquire(timeout=5); started.acquire(timeout=5)
check(not pool.can('x'), 'same site must wait')
check(not pool.can('z', 'heavy'), 'heavy lane is full')
check(pool.can('z'), 'light work still starts')
try:
    pool.submit('x', None, hold)
except RuntimeError:
    pass
else:
    raise AssertionError('double submit of one site must fail')
pool.submit('p', None, hold); pool.submit('q', None, hold)
started.acquire(timeout=5); started.acquire(timeout=5)
check(not pool.can('r'), 'worker cap reached')
release.set()
pool.wait()
check(pool.active() == 0 and pool.running.get('heavy') == 0, 'counters released: %s' % pool.running)

# A failing task and a failing done-callback must not leave the site stuck.
pool = Pool(workers=2, lanes={'heavy': 1})
def boom(db): raise ValueError('boom')
def bad_done(name): raise RuntimeError('done failed')
pool.submit('f', 'heavy', boom, done=bad_done).result(timeout=5)
check(pool.can('f', 'heavy'), 'site and lane free after failures')
# A task that needs several sites at once (moving an account's databases) reserves all of them,
# while sites it does not touch keep running and the reservation does not eat worker slots.
pool = Pool(workers=2, lanes={'heavy': 2})
gate, started = threading.Event(), threading.Event()
pool.submit('move', 'heavy', lambda db: (started.set(), gate.wait(5)), also=('s1', 's2', 's3'))
started.wait(5)
check(not pool.can('s2'), 'a site reserved by a multi-site task is busy')
check(not pool.can('x', also=('s3',)), 'so is a task that would need it too')
check(pool.can('other', 'heavy'), 'other sites still run: reserved names do not use workers')
check(pool.active() == 1, 'one task, however many sites it reserves')
try:
    pool.submit('s1', None, lambda db: None)
except RuntimeError:
    pass
else:
    raise AssertionError('a reserved site cannot be started')
gate.set()
pool.wait()
check(pool.can('s1') and pool.can('x', also=('s1', 's2', 's3')) and pool.active() == 0, 'reservations are released afterwards')
# Each worker gets its own connection and the thread-local site name.
opened = []
pool = Pool(workers=2, connect=lambda: opened.append(threading.get_ident()) or sqlite3.connect(':memory:'))
seen = []
pool.submit('s1', None, lambda db: seen.append((pool.site, db.execute('SELECT 1').fetchone()[0]))).result(timeout=5)
check(seen == [('s1', 1)] and pool.site is None, 'worker sees its site, main thread does not')
check(opened and opened[0] != threading.get_ident(), 'connection is opened in the worker thread')

# Route table: temporary routes of one owner survive another owner's rewrite.
written = []
table = RouteTable(lambda active, private: written.append(([s['linux_user'] for s in active], private)))
base = lambda: [dict(linux_user='ready1')]
table.write('hp_a', base, dict(linux_user='hp_a'))
table.write('hp_b', base, dict(linux_user='hp_b'), 'token-b')
table.write('hp_c', base)
check(written[-1] == (['ready1', 'hp_a', 'hp_b'], ('hp_b', 'token-b')), written[-1])
try:
    table.write('hp_d', base, dict(linux_user='hp_d'), 'token-d')
except RuntimeError:
    pass
else:
    raise AssertionError('two private routes must be refused')
check('hp_d' not in table.extras, 'refused route is not registered')
check(table.release('hp_b', base) and written[-1] == (['ready1', 'hp_a'], None), written[-1])
check(table.release('hp_a', base) and written[-1] == (['ready1'], None), written[-1])
check(not table.release('hp_a', base), 'releasing twice changes nothing')
table.write('hp_e', lambda: [dict(linux_user='hp_e')], dict(linux_user='hp_e'))
check(written[-1][0] == ['hp_e'], 'extra already active is not duplicated')

# Claiming jobs skips busy sites and never hands out a job twice.
import siteops  # noqa: E402
db = sqlite3.connect(':memory:')
db.row_factory = sqlite3.Row
db.executescript((LAB.parent / 'src/schema.sql').read_text())
db.executescript("""INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-');
INSERT INTO sites(id,domain,owner,app,mode) VALUES(1,'a.test',1,'PHP','Native'),(2,'b.test',1,'PHP','Native'),(3,'c.test',1,'PHP','Native');
INSERT INTO deployments(site,cpu,ram,disk,tasks,state) VALUES(1,100,256,1,32,'ready'),(2,100,256,1,32,'ready'),(3,100,256,1,32,'ready');""")
for site in (1, 2, 3):
    db.execute("INSERT INTO operations(site,actor,session,generation,kind,payload) VALUES(?,1,'s',1,'backup','{\"secret\":1}')", (site,))
job = siteops.claim(db, lambda j: j['site'] != 1)
check(job['site'] == 2 and job['payload'] == '{"secret":1}', 'busy site skipped, payload still readable')
check(db.execute('SELECT state,payload FROM operations WHERE id=?', (job['id'],)).fetchone()[:] == ('running', '{}'), 'claimed row is running and scrubbed')
claimed = [siteops.claim(db)['site'], siteops.claim(db)['site']]
check(sorted(claimed) == [1, 3] and siteops.claim(db) is None, 'each job is claimed exactly once')
print('agent pool OK')
