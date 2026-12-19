"""What the agent does after a boot: bring back ready sites whose runtime did not come back. No root needed."""
import subprocess
import sys
import tempfile
import types
from pathlib import Path

LAB = Path(__file__).parent.parent / 'lab'
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
import agent  # noqa: E402
import bootcheck  # noqa: E402

tmp = Path(tempfile.mkdtemp())
agent.dbpath = str(tmp / 'hera.db')
db = agent.connect()
db.executescript((LAB.parent / 'src/schema.sql').read_text())
db.executescript("""INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-'),(2,'cust','customer','-');
INSERT INTO plans(id,manager,name,slots,disk) VALUES(1,1,'p',20,100);
INSERT INTO subscriptions(uid,plan) VALUES(2,1);""")
for n in range(1, 9):
    db.execute("INSERT INTO sites(id,domain,owner,app,mode) VALUES(?,?,2,'PHP','Native')", (n, f's{n}.test'))
    db.execute("INSERT INTO deployments(site,cpu,ram,disk,tasks,state) VALUES(?,100,256,1,32,?)", (n, 'failed' if n == 6 else 'ready'))
db.execute('INSERT INTO paused VALUES(3)')
db.execute('INSERT INTO deletions(site,actor,due) VALUES(4,2,unixepoch()+9999)')


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def state(site_id):
    return db.execute('SELECT state,message FROM deployments WHERE site=?', (site_id,)).fetchone()


# Everything except site 1 "did not come back"; only sites that should be running are touched.
def broken(site):
    if site['linux_user'] == 'hp_panel_1':
        return None
    if site['linux_user'] == 'hp_panel_7':
        raise OSError('cannot look')
    return 'volume tidak terpasang'


queued = bootcheck.recover(db, agent.query, agent.descriptor, broken, lambda name: name == 'hp_panel_5')
check([q[0] for q in queued] == [2, 7, 8], queued)
for site_id in (2, 7, 8):
    row = state(site_id)
    check(row['state'] == 'queued' and row['message'].startswith('Dipulihkan setelah boot'), dict(row))
check('OSError' in state(7)['message'] and 'volume' in state(2)['message'], 'reason is recorded')
for site_id, why in ((1, 'healthy'), (3, 'paused'), (4, 'waiting for deletion'), (5, 'restore running'), (6, 'failed, not ready')):
    check(state(site_id)['state'] in ('ready', 'failed') and not state(site_id)['message'], f'site {site_id} ({why}) untouched')
check([q[0] for q in bootcheck.recover(db, agent.query, agent.descriptor, broken, lambda name: name == 'hp_panel_5')] == [],
      'sites already queued are not queued twice')

# drift() against a real directory tree: "/" is a mount point, a fresh directory is not.
socket = tmp / 'php.sock'
site = dict(linux_user='hp_panel_9', volume='/', socket=str(socket), backend='systemd')
commands = []
active = {'ok': True}
bootcheck.run_ok = lambda *argv: commands.append(argv) or active['ok']
check(bootcheck.drift(dict(site, volume=str(tmp)), None) == 'volume tidak terpasang', 'unmounted volume')
check(bootcheck.drift(site, None) == 'soket PHP tidak ada', 'missing socket')
socket.write_text('x')
check(bootcheck.drift(site, None) is None and commands[-1] == ('systemctl', 'is-active', '--quiet', 'hera-hp_panel_9.service'), 'healthy native site')
active['ok'] = False
check(bootcheck.drift(site, None) == 'layanan tidak aktif', 'native unit not active')
active['ok'] = True
container = dict(site, backend='podman-rootless')
check(bootcheck.drift(container, lambda name: ['runuser', '-u', name, '--']) is None
      and commands[-1][:4] == ('runuser', '-u', 'hp_panel_9', '--') and '--user' in commands[-1], 'container checked as the site user')
active['ok'] = False
check(bootcheck.drift(container, lambda name: ['runuser']) == 'kontainer tidak aktif', 'container unit not active')

# Waiting for systemd to finish starting up.
def fake(output=None, error=None):
    def run(*args, **kwargs):
        if error:
            raise error
        return types.SimpleNamespace(stdout=output)
    return run
real = subprocess.run
try:
    for output, expected in ((b'running\n', True), (b'degraded\n', True), (b'starting\n', False), (b'stopping\n', False)):
        bootcheck.subprocess.run = fake(output)
        check(bootcheck.settled() is expected, output)
    bootcheck.subprocess.run = fake(error=FileNotFoundError())
    check(bootcheck.settled() is False, 'no systemctl means not settled, not a crash')
finally:
    bootcheck.subprocess.run = real
print('boot recovery OK')
