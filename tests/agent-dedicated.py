"""Agent side of dedicated MariaDB instances: which socket each site gets, the move between instances, what
happens when it fails, and discarding the old copy. MariaDB itself is not installed here, so instances are
faked in memory and the orchestration (order, locking, verification, the single switch) is what is checked.
No root needed."""
import json
import re
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

LAB = Path(__file__).parent.parent / 'lab'
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
import agent  # noqa: E402
import database  # noqa: E402
import dbmove  # noqa: E402
import dbusers  # noqa: E402
import siteid  # noqa: E402
import siteops  # noqa: E402
import sitepurge  # noqa: E402
import siterestore  # noqa: E402

SHARED, DEDICATED = database.endpoint, '/run/hera-db-2/mariadb.sock'


def check(condition, message):
    if not condition:
        print('FAIL:', message)
        sys.exit(1)


tmp = Path(tempfile.mkdtemp())
agent.dbpath = str(tmp / 'hera.db')
db = agent.connect()
db.executescript((LAB.parent / 'src/schema.sql').read_text())
db.executescript("""INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-'),(2,'cust','customer','-'),(3,'other','customer','-');
INSERT INTO plans(id,manager,name,slots,disk) VALUES(1,1,'p',20,100);
INSERT INTO subscriptions(uid,plan) VALUES(2,1),(3,1);""")
for n, owner in ((1, 2), (2, 2), (3, 3)):
    db.execute("INSERT INTO sites(id,domain,owner,app,mode) VALUES(?,?,?,'PHP','Native')", (n, f'site{n}.test', owner))
    db.execute("INSERT INTO deployments(site,cpu,ram,disk,tasks,state) VALUES(?,100,256,1,32,'ready')", (n,))


# ---- the fake MariaDB instances ----
class Instance:
    def __init__(self):
        self.dbs, self.locked, self.users = {}, set(), set()


instances = {SHARED: Instance(), DEDICATED: Instance()}
events = []
fault = {}


def sql(query, sock=database.endpoint):
    inst = instances[sock]
    if m := re.fullmatch(r"SELECT 1 FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='(\w+)'", query):
        return ['1'] if m[1] in inst.dbs else []
    if m := re.fullmatch(r"ALTER USER '(\w+)'@'localhost' ACCOUNT (LOCK|UNLOCK)", query):
        (inst.locked.add if m[2] == 'LOCK' else inst.locked.discard)(m[1])
        events.append(f'{m[2].lower()}:{m[1]}:{sock}')
        return []
    if re.fullmatch(r"KILL USER '\w+'", query):
        return []
    if m := re.match(r"DROP DATABASE IF EXISTS `(\w+)`;", query):
        inst.dbs.pop(m[1], None)
        if 'DROP USER' in query:
            inst.users.discard(m[1])
            inst.locked.discard(m[1])
        events.append(f'drop:{m[1]}:{sock}')
        return []
    if m := re.fullmatch(r"SELECT COUNT\(\*\) FROM `(\w+)`.`(\w+)`", query):
        return [str(len(inst.dbs[m[1]][m[2]]))]
    if m := re.fullmatch(r"CHECKSUM TABLE `(\w+)`.`(\w+)`", query):
        return [f'{m[1]}.{m[2]}\t{zlib.crc32(repr(inst.dbs[m[1]][m[2]]).encode())}']
    if query == "SELECT User FROM mysql.user WHERE Host='localhost'":
        return sorted(inst.users)
    if query == "SELECT User, Password FROM mysql.user WHERE Host='localhost'":
        return [f'{user}\t' for user in sorted(inst.users)]
    raise AssertionError('unexpected SQL: ' + query)


def tables(schema, sock=database.endpoint):
    return sorted(instances[sock].dbs[schema])


def grant_sites(names, sock=database.endpoint):
    for name in names:
        instances[sock].dbs.setdefault(name, {'lab_check': []})
        instances[sock].users.add(name)
        events.append(f'grant:{name}:{sock}')


def sock_of(args):
    return next(a.split('=', 1)[1] for a in args if a.startswith('--socket='))


def fake_run(args, **kwargs):
    if args[0] == 'mariadb-dump':
        events.append('dump:' + args[-1])
        kwargs['stdout'].write(json.dumps(instances[sock_of(args)].dbs[args[-1]]).encode())
    elif args[0] == 'mariadb':
        events.append('import:' + args[-1])
        if fault.get('import'):
            raise subprocess.CalledProcessError(1, args)
        content = json.loads(kwargs['stdin'].read())
        if fault.get('corrupt'):
            content['posts'] = content['posts'][1:]
        # An import adds to what is already in the database, as a real dump does.
        instances[sock_of(args)].dbs.setdefault(args[-1], {}).update(content)
    else:
        raise AssertionError('unexpected command: ' + str(args))
    return subprocess.CompletedProcess(args, 0)


calls = {}


def ensure(owner, ram):
    events.append(f'ensure:{owner}:{ram}')
    if fault.get('ensure'):
        raise RuntimeError('cannot start')
    calls['ram'] = ram


dbmove.sql = sql
dbmove.tables = tables
dbmove.lock_account = lambda name, sock: sql(f"ALTER USER '{name}'@'localhost' ACCOUNT LOCK", sock)
dbmove.unlock_account = lambda name, sock: sql(f"ALTER USER '{name}'@'localhost' ACCOUNT UNLOCK", sock)
dbmove.subprocess.run = fake_run
dbusers.query = sql
database.grant_sites = grant_sites
database.ensure_dedicated = ensure
database.retire_dedicated = lambda owner: events.append(f'retire:{owner}')
database.remove_dedicated = lambda owner: (events.append(f'remove:{owner}'), instances[DEDICATED].dbs.clear())
siteops.ROOT = tmp


def seed():
    for name in ('hp_panel_1', 'hp_panel_2', 'hp_panel_3'):
        instances[SHARED].dbs[name] = {'lab_check': [], 'posts': [[name, 1], [name, 2]], 'users': [['a']]}
        instances[SHARED].users.add(name)
    instances[DEDICATED].dbs.clear()
    instances[DEDICATED].locked.clear()
    instances[DEDICATED].users.clear()
    instances[SHARED].locked.clear()


def request(wanted, actual='Shared', ram=256, leftover=None, state='running', discard=0):
    db.execute('DELETE FROM dbmodes')
    db.execute("INSERT INTO dbmodes(owner,wanted,actual,ram,state,leftover,discard) VALUES(2,?,?,?,?,?,?)",
               (wanted, actual, ram, state, leftover, discard))
    db.execute("UPDATE deployments SET state='ready'")


def mode():
    return dict(db.execute('SELECT * FROM dbmodes WHERE owner=2').fetchone())


stopped = []
route_states = []


def stop(site):
    events.append('stop:' + site['linux_user'])
    if fault.get('stop'):
        raise RuntimeError('cannot stop')
    stopped.append(site['linux_user'])


def routes():
    route_states.append([r['state'] for r in db.execute('SELECT state FROM deployments WHERE site IN (1,2) ORDER BY site')])
    events.append('routes')


def move():
    events.clear()
    stopped.clear()
    route_states.clear()
    return dbmove.move(db, 2, agent.query, agent.descriptor, stop, routes, root=tmp)


def states():
    return [r['state'] for r in db.execute('SELECT state FROM deployments ORDER BY site')]


# ---- which socket a site gets ----
seed()
db.execute('DELETE FROM dbmodes')
site1 = lambda: agent.descriptor(db.execute(agent.query + ' WHERE d.site=1').fetchone())
before = site1()
check(before['dbsock'] == SHARED and before['dbram'] is None, f'accounts without a row use the shared instance: {before}')
request('Dedicated', 'Dedicated', 384, state='idle')
dedicated_site = site1()
check(dedicated_site['dbsock'] == DEDICATED and dedicated_site['dbram'] == 384 and dedicated_site['dbowner'] == 2,
      f'a dedicated account gets its own socket and RAM: {dedicated_site}')
other = agent.descriptor(db.execute(agent.query + ' WHERE d.site=3').fetchone())
check(other['dbsock'] == SHARED, 'other accounts stay on the shared instance')
check(siteid.same(before, dedicated_site), 'the socket is not part of the site identity')
marker = tmp / 'marker.json'
marker.write_text(json.dumps(siteid.identity(before)))
check(agent.marker_matches(marker, dedicated_site), 'an existing marker still matches after the move')
text = []
agent.linux.write = lambda path, body: text.append(body)
agent.linux.run = lambda *a, **k: None
agent.linux.native(dedicated_site, tmp, 'CPUQuota=100%')
check('BindReadOnlyPaths=/run/hera-db-2:/run/db' in text[-1], 'the sandbox binds the account\'s own socket directory as /run/db')
check('/run/hera-db:/run/db' not in text[-1], 'and not the shared one')
agent.linux.native(dict(before, dbsock=SHARED), tmp, 'CPUQuota=100%')
check('BindReadOnlyPaths=/run/hera-db:/run/db' in text[-1], 'shared accounts keep the shared socket')
check(agent.descriptor(db.execute(agent.query + ' WHERE d.site=1').fetchone())['dbleft'] is None, 'no old copy, nothing extra to clean')

# The dump of a backup comes from the site's own instance.
backups = []
siteops.cmd = lambda *a, **k: b''
siteops.restic = lambda *a, **k: b'{"snapshot_id":"' + b'a' * 64 + b'"}\n'
siteops.active = lambda name: ''
siteops.subprocess.run = lambda args, **k: backups.append(args) or subprocess.CompletedProcess(args, 0)
seed()
instances[DEDICATED].dbs['hp_panel_1'] = {'lab_check': []}
try:
    siteops.backup(dedicated_site, copy_external=False)
except Exception:
    pass
check(any('--socket=' + DEDICATED in a for a in backups), f'backups dump the dedicated instance: {backups}')
dbmove.subprocess.run = fake_run    # the backup check above replaced the shared subprocess.run

# ---- moving to a dedicated instance ----
seed()
request('Dedicated')
check(move() is True, 'the move succeeds')
row = mode()
check((row['actual'], row['leftover'], row['state'], row['message']) == ('Dedicated', 'Shared', 'idle', ''), f'switched in one step: {row}')
check(calls['ram'] == 256 and 'ensure:2:256' in events, 'the instance starts with the requested RAM')
for name in ('hp_panel_1', 'hp_panel_2'):
    check(instances[DEDICATED].dbs[name] == instances[SHARED].dbs[name], f'{name} was copied completely')
    check(name in instances[DEDICATED].users and name not in instances[DEDICATED].locked, f'{name} can log in on the new instance')
    check(name in instances[SHARED].locked, f'the old copy of {name} is locked, so nothing writes to it any more')
check('hp_panel_3' not in instances[DEDICATED].dbs and 'hp_panel_3' not in instances[SHARED].locked, 'another account is not touched')
check(events.index('routes') < events.index('stop:hp_panel_1') < events.index('lock:hp_panel_1:' + SHARED) < events.index('dump:hp_panel_1'),
      f'sites leave the routes and stop before the data is copied: {events}')
check(route_states[0] == ['queued', 'queued'], f'the sites are out of the routes before they stop: {route_states}')
check(states() == ['queued', 'queued', 'ready'], f'the owner\'s sites are queued so reconcile rebinds them: {states()}')
check(not any(e.startswith('retire') for e in events), 'a shared source is not stopped')
check(agent.descriptor(db.execute(agent.query + ' WHERE d.site=1').fetchone())['dbsock'] == DEDICATED, 'sites now resolve to the dedicated socket')
check(not list(tmp.glob('dbmove-*')), 'temporary dump files are gone')

# ---- failures leave the old instance as it was ----
def failed(step, message_key, **extra):
    row = mode()
    check(row['actual'] == 'Shared' and row['state'] == 'failed' and row['leftover'] is None, f'{step}: nothing switched: {row}')
    check(row['message'] == dbmove.MESSAGES[message_key], f'{step}: honest message: {row["message"]}')
    check(not instances[SHARED].locked, f'{step}: the old accounts work again: {instances[SHARED].locked}')
    check(not any(n in instances[DEDICATED].dbs for n in ('hp_panel_1', 'hp_panel_2')) or extra.get('keep'), f'{step}: no partial copy stays')
    check(states() == ['queued', 'queued', 'ready'] or extra.get('untouched'), f'{step}: sites are queued to start again: {states()}')


seed(); request('Dedicated'); fault.clear(); fault['corrupt'] = True
check(move() is False, 'a copy that differs is refused')
failed('verify', 'verify')
check(sum(e.startswith('import:') for e in events) >= 1, 'the copy did run before it was refused')

seed(); request('Dedicated'); fault.clear(); fault['import'] = True
check(move() is False, 'a failing import is refused')
failed('copy', 'copy')

seed(); request('Dedicated'); fault.clear(); fault['ensure'] = True
check(move() is False, 'an instance that cannot start is refused')
failed('instance', 'instance', untouched=True)
check(not any(e.startswith(('stop:', 'lock:', 'dump:')) for e in events), 'and nothing was stopped or locked yet')

seed(); request('Dedicated'); fault.clear(); fault['stop'] = True
check(move() is False, 'a site that cannot stop is refused')
failed('stop', 'stop')
check(not any(e.startswith(('lock:', 'dump:')) for e in events), 'nothing was locked or copied')

# The request changes while the copy runs: the switch must not happen.
seed(); request('Dedicated'); fault.clear()
original = dbmove.copy
dbmove.copy = lambda *a, **k: (original(*a, **k), db.execute("UPDATE dbmodes SET wanted='Shared' WHERE owner=2"))[0]
check(move() is False, 'a request that changed during the move is not applied')
dbmove.copy = original
row = mode()
check(row['actual'] == 'Shared' and row['state'] == 'failed' and row['message'] == dbmove.MESSAGES['switch'], f'{row}')
check(not instances[SHARED].locked, 'the old accounts are unlocked again')
fault.clear()

# A site that was never installed has no database to copy; setup makes one on the new instance.
seed(); request('Dedicated')
del instances[SHARED].dbs['hp_panel_2']
check(move() is True and 'hp_panel_2' not in instances[DEDICATED].dbs and 'hp_panel_1' in instances[DEDICATED].dbs, 'only installed sites are copied')

# ---- and back to the shared instance ----
seed(); request('Dedicated'); fault.clear(); move()
instances[DEDICATED].dbs['hp_panel_1']['posts'].append(['new', 3])    # written while it was dedicated
instances[SHARED].dbs['hp_panel_1']['stale'] = [['old copy']]            # the stale old copy, with an extra table
request('Shared', 'Dedicated', leftover='Shared')
db.execute("UPDATE dbmodes SET leftover=NULL WHERE owner=2")
check(move() is True, 'the way back works')
row = mode()
check((row['actual'], row['leftover'], row['state']) == ('Shared', 'Dedicated', 'idle'), f'{row}')
check(instances[SHARED].dbs['hp_panel_1'] == instances[DEDICATED].dbs['hp_panel_1'] and ['new', 3] in instances[SHARED].dbs['hp_panel_1']['posts'],
      'current data arrives and the stale copy is replaced, extra tables included')
check('hp_panel_1' not in instances[SHARED].locked, 'the shared account works again')
check('retire:2' in events, 'the dedicated instance is stopped but kept')

# ---- discarding the old copy ----
seed(); request('Dedicated'); fault.clear(); move()
db.execute("UPDATE dbmodes SET state='running',discard=1 WHERE owner=2")
check(dbmove.discard(db, 2, agent.query, agent.descriptor) is True, 'discard works')
row = mode()
check((row['actual'], row['leftover'], row['discard'], row['state']) == ('Dedicated', None, 0, 'idle'), f'{row}')
check(not any(n in instances[SHARED].dbs for n in ('hp_panel_1', 'hp_panel_2')) and 'hp_panel_3' in instances[SHARED].dbs,
      'only this account\'s old databases are dropped')
check(instances[DEDICATED].dbs, 'the databases in use are untouched')

seed(); request('Dedicated'); move(); request('Shared', 'Dedicated'); move()
db.execute("UPDATE dbmodes SET state='running',discard=1 WHERE owner=2")
events.clear()
check(dbmove.discard(db, 2, agent.query, agent.descriptor) is True and 'remove:2' in events, 'the old dedicated instance is removed')
check(db.execute('SELECT count(*) FROM dbmodes').fetchone()[0] == 0, 'an account that is back on Shared with no old copy has no row')

# The schema itself refuses a leftover that is the live instance.
try:
    db.execute("INSERT INTO dbmodes(owner,wanted,actual,ram,leftover) VALUES(3,'Shared','Shared',256,'Shared')")
    check(False, 'the live instance can never be the leftover')
except Exception as error:
    check('CHECK' in str(error) or 'constraint' in str(error).lower(), str(error))

# Discard failing keeps the failure visible and does not loop.
seed(); request('Dedicated'); move()
db.execute("UPDATE dbmodes SET state='running',discard=1 WHERE owner=2")
real = dbmove.sql
dbmove.sql = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('db down'))
check(dbmove.discard(db, 2, agent.query, agent.descriptor) is False, 'a failing discard reports failure')
dbmove.sql = real
row = mode()
check((row['state'], row['discard'], row['leftover']) == ('failed', 0, 'Shared') and row['message'] == dbmove.MESSAGES['discard'], f'{row}')

# ---- after an agent restart ----
seed(); request('Dedicated')
for name in ('hp_panel_1', 'hp_panel_2'):
    instances[SHARED].locked.add(name)
dbmove.recover(db, agent.query, agent.descriptor)
row = mode()
check(row['state'] == 'failed' and row['actual'] == 'Shared' and row['message'] == dbmove.MESSAGES['interrupted'], f'{row}')
check(not instances[SHARED].locked, 'an interrupted move unlocks the old accounts')
db.execute("UPDATE dbmodes SET actual='Shared',wanted='Shared',leftover='Dedicated',state='idle'")
events.clear()
dbmove.recover(db, agent.query, agent.descriptor)
check('retire:2' in events, 'a switch that committed before the old instance was stopped is finished')

# ---- the purge also cleans an old copy in the shared instance ----
dropped = []
siterestore.sql = lambda query, sock=None: dropped.append((query, sock))
sitepurge.database(dict(linux_user='hp_panel_1', dbsock=DEDICATED, dbleft=SHARED))
check([s for _, s in dropped] == [DEDICATED, SHARED], f'purge drops the live database and the old copy: {dropped}')
dropped.clear()
sitepurge.database(dict(linux_user='hp_panel_1'))
check([s for _, s in dropped] == [siterestore.endpoint], 'a plain site is dropped from the shared instance only')

print('agent dedicated OK')
