"""Collector checks on a fake /proc and cgroup tree and a fake clock. No root, no services."""
import json
import os
import sqlite3
import sys
import tempfile
from collections import namedtuple
from pathlib import Path

LAB = Path(__file__).parent.parent / 'lab'
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
import monitor  # noqa: E402

tmp = Path(tempfile.mkdtemp())
proc, cg = tmp / 'proc', tmp / 'cg'
(proc / 'net').mkdir(parents=True)
(proc / 'pressure').mkdir()
Stat = namedtuple('Stat', 'f_blocks f_bfree f_bavail f_files f_ffree')
state = dict(busy=0, idle=0, rx=0, tx=0, disk=50, usec=0, fail=False)


def write_proc():
    (proc / 'stat').write_text(f"cpu {state['busy']} 0 0 {state['idle']} 0 0 0 0 0 0\n")
    (proc / 'meminfo').write_text('MemTotal: 1000 kB\nMemAvailable: 250 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB\n')
    (proc / 'net/dev').write_text("h1\nh2\n  lo: 999 0 0 0 0 0 0 0 999 0\neth0: %d 0 0 0 0 0 0 0 %d 0\n" % (state['rx'], state['tx']))
    (proc / 'pressure/memory').write_text('some avg10=1.50 avg60=0 avg300=0 total=0\nfull avg10=0 avg60=0 avg300=0 total=0\n')
    group = cg / 'hera_hp_panel_1.slice'
    if group.exists() or True:
        group.mkdir(parents=True, exist_ok=True)
        (group / 'cpu.stat').write_text(f"usage_usec {state['usec']}\nuser_usec 0\n")
        (group / 'memory.current').write_text(str(64 * 1048576) + '\n')
        (group / 'pids.current').write_text('5\n')


def statvfs(_):
    return Stat(1000, 1000 - state['disk'] * 10, 1000 - state['disk'] * 10, 100, 90)


# Panel database with three sites: ready, ready container (no cgroup on disk), paused.
panel = tmp / 'hera.db'
db = sqlite3.connect(panel, isolation_level=None)
db.executescript((LAB.parent / 'src/schema.sql').read_text())
db.executescript("""INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-'),(2,'cust','customer','-');
INSERT INTO plans(id,manager,name,slots,disk) VALUES(1,1,'p',10,100);
INSERT INTO subscriptions(uid,plan) VALUES(2,1);
INSERT INTO sites(id,domain,owner,mode) VALUES(1,'one.test',2,'Native'),(2,'two.test',2,'Container'),(3,'three.test',2,'Native'),(4,'bad host',2,'Native');
INSERT INTO deployments(site,cpu,ram,disk,tasks,state) VALUES(1,100,256,1,32,'ready'),(2,100,256,1,32,'ready'),(3,100,256,1,32,'ready'),(4,100,256,1,32,'ready');
INSERT INTO paused(site) VALUES(3);""")
assert [s['id'] for s in monitor.load_sites(panel)] == [1, 2, 3], 'invalid domain is skipped'

checked, up = [], {'one.test': 200, 'two.test': 200}
def check(domain):
    checked.append(domain)
    return up[domain], 12.0

host = monitor.Host(str(proc), str(cg), '/', statvfs, uid_of=lambda name: 1234)
Volume = namedtuple('Volume', 'f_blocks f_bfree f_frsize f_files f_ffree')
host.site_volume = lambda site: Volume(1024, 256, 4096, 100, 75) if site['id'] == 1 else (_ for _ in ()).throw(OSError('unmounted'))
store = monitor.connect(str(tmp / 'metrics.db'))
backup_status = tmp / 'panel-backup.json'
backup_status.write_text(json.dumps({'ok': True, 'last_success': 1_800_000_000, 'last_attempt': 1_800_000_000, 'error': None}))
mon = monitor.Monitor(store, host, str(panel), budget=monitor.BUDGET, check=check, backup_status=str(backup_status))
mon.backup_health = lambda _now: (False, '')


def latest(scope, metric):
    row = store.execute('SELECT value FROM latest WHERE scope=? AND metric=?', (scope, metric)).fetchone()
    return row and row[0]


def alerts(open_only=True):
    return store.execute('SELECT scope,kind,detail FROM alerts' + (' WHERE resolved IS NULL' if open_only else '')).fetchall()


def step(now, **changes):
    state.update(changes)
    write_proc()
    mon.tick(now)


T0 = 1_800_000_000 - 1_800_000_000 % 3600
step(T0)
assert latest('server', 'cpu_pct') is None, 'a first reading has no rate'
assert latest('site:1', 'cpu_pct') is None
assert latest('server', 'mem_avail_pct') == 25.0 and latest('server', 'mem_psi') == 1.5
assert latest('server', 'swap_used_pct') is None, 'no swap configured, nothing invented'
assert latest('site:1', 'mem_mib') == 64 and latest('site:1', 'pids') == 5
assert latest('site:1', 'volume_used_pct') == 75 and latest('site:1', 'volume_inode_pct') == 25
assert latest('site:1', 'volume_used_mib') == 3 and latest('site:1', 'volume_total_mib') == 4
assert latest('site:2', 'volume_used_pct') is None, 'unmounted volume is not a zero or host disk'
separate = monitor.Sampler(host)
host.site_volume = lambda site: Volume(1024, 256, 4096, 100, 75)
assert dict((metric, value) for _, metric, value in separate.site(T0, {'id': 2, 'mode': 'Container'}))['volume_used_pct'] == 75, 'volume remains available when cgroup is missing'
host.site_volume = lambda site: Volume(1024, 256, 4096, 100, 75) if site['id'] == 1 else (_ for _ in ()).throw(OSError('unmounted'))
assert latest('site:2', 'mem_mib') is None, 'missing cgroup is missing data, not zero'
assert latest('site:3', 'http_up') is None and sorted(checked) == ['one.test', 'two.test'], 'paused site is not checked'

step(T0 + 10, busy=30, idle=70, rx=125000, tx=250000, usec=5_000_000)
assert latest('server', 'cpu_pct') == 30.0
assert abs(latest('server', 'net_rx_kbps') - 100.0) < 1e-6 and abs(latest('server', 'net_tx_kbps') - 200.0) < 1e-6
assert abs(latest('site:1', 'cpu_pct') - 50.0) < 1e-6, 'half a core over 10 s'

step(T0 + 20, busy=10, idle=10, usec=100, rx=0)    # counters went backwards: restart or new cgroup
assert latest('server', 'cpu_pct') == 30.0 and latest('site:1', 'cpu_pct') == 50.0, 'reset gives no new rate'
assert latest('server', 'net_rx_kbps') == 100.0

# Disk alert: needs 60 consecutive samples over the limit, then merges repeats, then clears.
now = T0 + 20
for _ in range(59):
    now += 10
    step(now, disk=90)
assert alerts() == [], 'fewer than ten minutes over the limit'
now += 10
step(now, disk=40)
for _ in range(59):
    now += 10
    step(now, disk=90)
assert alerts() == [], 'a dip resets the count'
now += 10
step(now, disk=90)
assert [a[:2] for a in alerts()] == [('server', 'disk')] and '90%' in alerts()[0][2]
for _ in range(30):
    now += 10
    step(now, disk=95)
assert len(alerts(False)) == 1, 'repeats stay in one alert'
for _ in range(5):
    now += 10
    step(now, disk=10)
assert len(alerts()) == 1, 'needs several normal samples before it clears'
now += 10
step(now, disk=10)
assert alerts() == [] and 'Kembali normal' in alerts(False)[0][2]

# HTTP alert: three failed checks in a row; a paused site releases its alert.
up['one.test'] = 502
for count in range(1, 4):
    now = (now // 60 + 1) * 60 + 1
    step(now)
    assert latest('site:1', 'http_up') == 0.0
    assert bool(alerts()) == (count >= 3), count
assert alerts()[0][:2] == ('site:1', 'http') and '502' in alerts()[0][2]
db.execute('INSERT INTO paused(site) VALUES(1)')
now = (now // 60 + 1) * 60 + 1
step(now)
assert alerts() == [], 'stopped on purpose, nothing to alert about'
db.execute('DELETE FROM paused WHERE site=1')
up['one.test'] = 200

# Checks cannot hang the loop: an exception counts as a failed check.
def broken(domain):
    raise RuntimeError('boom')
mon.check = broken
now = (now // 60 + 1) * 60 + 1
step(now)
assert latest('site:2', 'http_up') == 0.0
mon.check = check

# History: minute rows with average and peak, hourly rows merged from them.
rows = store.execute("SELECT ts,avg,peak,n FROM series WHERE res='m' AND scope='server' AND metric='disk_used_pct' ORDER BY ts").fetchall()
assert rows and all(r[0] % 60 == 0 and r[3] <= 6 for r in rows)
assert any(r[2] == 95 and r[1] <= 95 for r in rows), 'peak is kept next to the average'
hours = store.execute("SELECT ts,n FROM series WHERE res='h' AND scope='server' AND metric='disk_used_pct'").fetchall()
assert hours and all(h[0] % 3600 == 0 for h in hours)
assert sum(h[1] for h in hours) == sum(r[3] for r in rows)

# Retention and budget.
mon.bucket = {}
mon.flush(now + 2 * 86400)
assert store.execute("SELECT count(*) FROM series WHERE res='m'").fetchone()[0] == 0, 'minute rows older than 24 h are dropped'
assert store.execute("SELECT count(*) FROM series WHERE res='h'").fetchone()[0] > 0
before = store.execute('SELECT count(*) FROM series').fetchone()[0]
mon.budget = 1
mon.bucket = {('server', 'cpu_pct'): [1.0, 1, 1.0]}
mon.minute = now // 60
mon.flush(now + 60)
assert store.execute("SELECT value FROM meta WHERE key='history_paused'").fetchone()[0] == '1'
assert store.execute('SELECT count(*) FROM series').fetchone()[0] <= before, 'no history written past the budget'
step(now + 70)
assert latest('server', 'mem_avail_pct') == 25.0, 'live values and alerts keep working'
mon.budget = monitor.BUDGET
mon.flush(now + 120)
assert store.execute("SELECT value FROM meta WHERE key='history_paused'").fetchone()[0] == '0'
assert store.execute("SELECT value FROM meta WHERE key='heartbeat'").fetchone()[0] == str(now + 70)

# A restart keeps open alerts instead of opening a duplicate.
mon.alerts.observe(now, 'server', 'disk', True, 'x', 1, 1)
count = len(alerts())
again = monitor.Monitor(store, host, str(panel), check=check, backup_status=str(backup_status))
again.alerts.observe(now, 'server', 'disk', True, 'x', 1, 1)
assert len(alerts()) == count == 1

# Volume and inode alerts are independent and missing data breaks streaks
# without resolving an alert or reporting a recovery.
volume_store = monitor.connect(':memory:')
volume_mon = monitor.Monitor(volume_store, host, str(panel), backup_status=str(backup_status))
volume_mon.backup_health = lambda _now: (False, '')
volume_mon.sites, volume_mon.next_check = [{'id': 1}], float('inf')
volume_state = {'volume_used_pct': 90, 'volume_inode_pct': 90}
volume_mon.sampler.server = lambda unused: []
volume_mon.sampler.site = lambda unused, site: [('site:1', key, value) for key, value in volume_state.items()]
def volume_alerts():
    return volume_store.execute('SELECT kind FROM alerts WHERE resolved IS NULL ORDER BY kind').fetchall()
for i in range(59):
    volume_mon.tick(T0 + i * 10)
assert not volume_alerts()
volume_state.pop('volume_used_pct')
volume_mon.tick(T0 + 590)
assert volume_alerts() == [('volume_inode',)]
volume_state['volume_used_pct'] = 90
for i in range(59):
    volume_mon.tick(T0 + 600 + i * 10)
assert volume_alerts() == [('volume_inode',)]
volume_mon.tick(T0 + 1190)
assert volume_alerts() == [('volume',), ('volume_inode',)]
volume_state.clear()
for i in range(10):
    volume_mon.tick(T0 + 1200 + i * 10)
assert len(volume_alerts()) == 2, 'missing readings cannot resolve alerts'
volume_state.update(volume_used_pct=20, volume_inode_pct=20)
for i in range(5):
    volume_mon.tick(T0 + 1300 + i * 10)
assert len(volume_alerts()) == 2
volume_mon.tick(T0 + 1350)
assert not volume_alerts()
# Backup status alert: failure, stale, missing or corrupt status opens an alert after persistence.
backup_file = tmp / 'backup-alert-status.json'
backup_store = monitor.connect(':memory:')
backup_mon = monitor.Monitor(backup_store, host, str(panel), check=check, backup_status=str(backup_file))
backup_mon.sites, backup_mon.next_check = [], float('inf')
backup_mon.sampler.server = lambda _now: []
base = T0 + 10_000
backup_file.write_text(json.dumps({'ok': True, 'last_success': base, 'error': None}))
assert backup_mon.backup_health(base) == (False, '')
backup_file.write_text(json.dumps({'ok': False, 'last_success': base - 60, 'error': 'disk penuh'}))
bad, detail = backup_mon.backup_health(base)
assert bad and 'disk penuh' in detail
backup_file.write_text(json.dumps({'ok': True, 'last_success': base - 27 * 3600, 'error': None}))
bad, detail = backup_mon.backup_health(base)
assert bad and '27 jam' in detail
backup_file.write_text(json.dumps({'ok': True, 'last_success': None, 'error': None}))
bad, detail = backup_mon.backup_health(base)
assert bad and 'belum pernah berhasil' in detail
backup_file.write_text('{rusak')
bad, detail = backup_mon.backup_health(base)
assert bad and 'tidak dapat dibaca' in detail
backup_file.unlink()
bad, detail = backup_mon.backup_health(base)
assert bad and 'belum tersedia' in detail
for i in range(monitor.BACKUP_OPEN_AFTER):
    backup_file.write_text(json.dumps({'ok': False, 'last_success': base - 60, 'error': 'gagal uji'}))
    backup_mon.tick(base + i * 10)
open_alerts = backup_store.execute("SELECT scope,kind,detail FROM alerts WHERE resolved IS NULL").fetchall()
assert open_alerts and open_alerts[0][:2] == ('server', 'backup') and 'gagal uji' in open_alerts[0][2], open_alerts
for i in range(monitor.BACKUP_CLEAR_AFTER):
    backup_file.write_text(json.dumps({'ok': True, 'last_success': base + 2000, 'error': None}))
    backup_mon.tick(base + 3000 + i * 10)
assert not backup_store.execute('SELECT 1 FROM alerts WHERE resolved IS NULL').fetchall()
print('monitor OK')
