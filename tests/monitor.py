"""Collector checks on a fake /proc and cgroup tree and a fake clock. No root, no services."""
import hashlib
import hmac
import http.server
import json
import os
import sqlite3
import sys
import tempfile
import threading
from collections import namedtuple
from pathlib import Path

LAB = Path(__file__).parent.parent / 'lab'
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
import monitor  # noqa: E402

tmp = Path(tempfile.mkdtemp())
monitor.NOTIFY_CONFIG = str(tmp / 'missing-notify.json')
proc, cg = tmp / 'proc', tmp / 'cg'
(proc / 'net').mkdir(parents=True)
(proc / 'pressure').mkdir()
Stat = namedtuple('Stat', 'f_blocks f_bfree f_bavail f_files f_ffree f_frsize')
state = dict(busy=0, idle=0, rx=0, tx=0, disk=50, usec=0, fail=False,
             read_sectors=0, write_sectors=0)


def write_proc():
    (proc / 'stat').write_text(f"cpu {state['busy']} 0 0 {state['idle']} 0 0 0 0 0 0\n")
    (proc / 'meminfo').write_text('MemTotal: 1000 kB\nMemAvailable: 250 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB\n')
    (proc / 'net/dev').write_text("h1\nh2\n  lo: 999 0 0 0 0 0 0 0 999 0\neth0: %d 0 0 0 0 0 0 0 %d 0\n" % (state['rx'], state['tx']))
    (proc / 'pressure/memory').write_text('some avg10=1.50 avg60=0 avg300=0 total=0\nfull avg10=0 avg60=0 avg300=0 total=0\n')
    (proc / 'diskstats').write_text(
        f"   8       0 sda 1 0 {state['read_sectors']} 0 2 0 {state['write_sectors']} 0 0 0 0 0 0\n"
        "   7       0 loop0 1 0 999999 0 2 0 999999 0 0 0 0 0 0\n"
        " 259       0 nvme0n1p1 1 0 999999 0 2 0 999999 0 0 0 0 0 0\n")
    group = cg / 'hera_hp_panel_1.slice'
    if group.exists() or True:
        group.mkdir(parents=True, exist_ok=True)
        (group / 'cpu.stat').write_text(f"usage_usec {state['usec']}\nuser_usec 0\n")
        (group / 'memory.current').write_text(str(64 * 1048576) + '\n')
        (group / 'pids.current').write_text('5\n')


def statvfs(_):
    return Stat(1000, 1000 - state['disk'] * 10, 1000 - state['disk'] * 10, 100, 90, 4096)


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
mon = monitor.Monitor(store, host, str(panel), budget=monitor.BUDGET, check=check,
                      backup_status=str(backup_status), notify_config=str(tmp / 'missing-notify.json'))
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
assert latest('server', 'disk_total_mib') == 1000 * 4096 / 1048576
assert latest('server', 'disk_free_mib') == 500 * 4096 / 1048576
assert latest('server', 'disk_read_kbps') is None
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

host.mail_queue = lambda now: (3, 45.0)
step(T0 + 10, busy=30, idle=70, rx=125000, tx=250000, usec=5_000_000,
     read_sectors=10000, write_sectors=5000)
assert latest('server', 'cpu_pct') == 30.0
assert abs(latest('server', 'net_rx_kbps') - 100.0) < 1e-6 and abs(latest('server', 'net_tx_kbps') - 200.0) < 1e-6
assert abs(latest('server', 'disk_read_kbps') - 512.0) < 1e-6
assert abs(latest('server', 'disk_write_kbps') - 256.0) < 1e-6
assert latest('server', 'mail_queue_messages') == 3.0 and latest('server', 'mail_queue_oldest_s') == 45.0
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

# ---- Notifications: config validation, alert outbox, retry and transports ----
notify_dir = tmp / 'notify-tests'
notify_dir.mkdir()
notify_path = notify_dir / 'notify.json'
assert monitor.load_notify_config(notify_path) is None


def bad_config(value):
    notify_path.write_text(json.dumps(value) if not isinstance(value, str) else value)
    try:
        monitor.load_notify_config(notify_path)
    except ValueError:
        return
    raise AssertionError(f'accepted invalid notify config: {value!r}')


bad_config('{rusak')
bad_config({'enabled': 'yes'})
bad_config({'enabled': True, 'webhook': {'url': 'ftp://example.test'}})
bad_config({'enabled': True, 'telegram': {'token': 'a b', 'chat_id': 1}})
bad_config({'enabled': True, 'email': {'host': 'localhost', 'port': 25, 'from': 'a@b.test', 'to': ['bad address']}})
bad_config({'enabled': True, 'email': {'host': 'localhost', 'port': 70000, 'from': 'a@b.test', 'to': 'a@b.test'}})
bad_config({'enabled': True, 'webhook': {'url': 'http://ok.test', 'secret': 'X' * 500}})
try:
    monitor.load_notify_config(notify_path)
except ValueError as error:
    assert 'X' * 20 not in str(error)
notify_path.write_text(json.dumps({'enabled': False, 'webhook': {'url': 'http://127.0.0.1:1'}}))
assert monitor.load_notify_config(notify_path) is None
notify_path.write_text(json.dumps({
    'enabled': True, 'notify_resolved': False,
    'webhook': {'url': 'http://127.0.0.1:18450/h', 'secret': 's'},
    'telegram': {'token': '123:abc', 'chat_id': 42},
    'email': {'host': '127.0.0.1', 'port': 2525, 'from': 'monitor@example.test', 'to': 'a@example.test, b@example.test'},
}))
cfg = monitor.load_notify_config(notify_path)
assert set(cfg['channels']) == {'webhook', 'telegram', 'email'} and cfg['notify_resolved'] is False
assert cfg['channels']['email']['to'] == ['a@example.test', 'b@example.test'] and cfg['channels']['telegram']['chat_id'] == '42'


def notify_monitor(store, path):
    instance = monitor.Monitor(store, host, str(panel), check=check, backup_status=str(backup_status), notify_config=str(path))
    instance.sampler.server = lambda unused: []
    instance.sampler.site = lambda unused, site: []
    instance.backup_health = lambda _now: (False, '')
    instance.sites, instance.next_check = [], float('inf')
    return instance


# Alert opened/resolved creates one queued event per configured channel; resolved can be disabled.
notify_events = []
notify_path.write_text(json.dumps({
    'enabled': True, 'notify_resolved': True,
    'webhook': {'url': 'http://127.0.0.1:1/h'}, 'telegram': {'token': '123:abc', 'chat_id': '9'},
}))
notify_store = monitor.connect(':memory:')
notify_mon = notify_monitor(notify_store, notify_path)
notify_mon.notifier.send_webhook = lambda payload, settings: notify_events.append(('webhook', dict(payload)))
notify_mon.notifier.send_telegram = lambda payload, settings: notify_events.append(('telegram', dict(payload)))
notify_base = T0 + 100_000
with notify_mon.txn():
    notify_mon.alerts.observe(notify_base, 'server', 'disk', True, 'Disk 90%', 1, 1)
notify_mon.notifier.deliver(notify_base)
assert sorted(item[0] for item in notify_events) == ['telegram', 'webhook']
opened = next(payload for channel, payload in notify_events if channel == 'webhook')
assert opened['event'] == 'alert_opened' and opened['scope'] == 'server' and opened['host'] == notify_mon.notifier.hostname
assert 'Disk 90%' in opened['detail']
notify_events.clear()
with notify_mon.txn():
    notify_mon.alerts.observe(notify_base + 10, 'server', 'disk', False, '', 1, 1)
notify_mon.notifier.deliver(notify_base + 10)
assert sorted(item[0] for item in notify_events) == ['telegram', 'webhook']
resolved = next(payload for channel, payload in notify_events if channel == 'webhook')
assert resolved['event'] == 'alert_resolved' and 'Kembali normal' in resolved['detail']
assert notify_store.execute('SELECT count(*) FROM notifications').fetchone()[0] == 2

notify_path.write_text(json.dumps({'enabled': True, 'notify_resolved': False, 'webhook': {'url': 'http://127.0.0.1:1/h'}}))
quiet_store = monitor.connect(':memory:')
quiet_mon = notify_monitor(quiet_store, notify_path)
quiet_sent = []
quiet_mon.notifier.send_webhook = lambda payload, settings: quiet_sent.append(dict(payload))
with quiet_mon.txn():
    quiet_mon.alerts.observe(notify_base, 'server', 'disk', True, 'Disk 90%', 1, 1)
quiet_mon.notifier.deliver(notify_base)
with quiet_mon.txn():
    quiet_mon.alerts.observe(notify_base + 10, 'server', 'disk', False, '', 1, 1)
quiet_mon.notifier.deliver(notify_base + 10)
assert len(quiet_sent) == 1 and quiet_store.execute('SELECT count(*) FROM notifications').fetchone()[0] == 1
silent_store = monitor.connect(':memory:')
silent_mon = notify_monitor(silent_store, notify_dir / 'missing.json')
with silent_mon.txn():
    silent_mon.alerts.observe(notify_base, 'server', 'disk', True, 'Disk 90%', 1, 1)
assert silent_store.execute('SELECT count(*) FROM notifications').fetchone()[0] == 0

# Per-channel retry state: one failing channel does not resend to the successful one.
retry_path = notify_dir / 'retry.json'
retry_path.write_text(json.dumps({
    'enabled': True, 'webhook': {'url': 'http://127.0.0.1:1/h'}, 'telegram': {'token': '123:abc', 'chat_id': '9'},
}))
retry_store = monitor.connect(':memory:')
retry_mon = notify_monitor(retry_store, retry_path)
retry_calls = {'webhook': 0, 'telegram': 0}


def failing_webhook(payload, settings):
    retry_calls['webhook'] += 1
    raise monitor.NotifyError('HTTP 503')


def working_telegram(payload, settings):
    retry_calls['telegram'] += 1


retry_mon.notifier.send_webhook = failing_webhook
retry_mon.notifier.send_telegram = working_telegram
with retry_mon.txn():
    retry_mon.notifier.record('opened', notify_base, 'site:1', 'http', 'HTTP gagal')
retry_mon.notifier.deliver(notify_base)
rows = {row[0]: row for row in retry_store.execute(
    'SELECT channel,sent,attempts,error,next_attempt FROM notification_deliveries').fetchall()}
assert rows['telegram'][1:] == (1, 1, '', 0), rows
assert rows['webhook'][1:] == (0, 1, 'HTTP 503', notify_base + 30), rows
assert retry_calls == {'webhook': 1, 'telegram': 1}
retry_mon.notifier.deliver(notify_base + 1)
assert retry_calls == {'webhook': 1, 'telegram': 1}, 'not due yet and successful channel is not repeated'
for _ in range(4):
    due = retry_store.execute("SELECT next_attempt FROM notification_deliveries WHERE channel='webhook'").fetchone()[0]
    retry_mon.notifier.deliver(due)
final_row = retry_store.execute("SELECT sent,attempts,error FROM notification_deliveries WHERE channel='webhook'").fetchone()
assert final_row == (2, 5, 'HTTP 503'), final_row
assert retry_calls == {'webhook': 5, 'telegram': 1}

# tick() itself opens an HTTP alert after three failures and calls the notifier after commit.
tick_path = notify_dir / 'tick.json'
tick_path.write_text(json.dumps({'enabled': True, 'webhook': {'url': 'http://127.0.0.1:1/h'}}))
tick_store = monitor.connect(':memory:')
tick_mon = notify_monitor(tick_store, tick_path)
tick_mon.sites = [{'id': 1, 'domain': 'one.test', 'ready': True, 'staging': False}]
tick_mon.check = lambda domain: (None, 0) if domain == 'one.test' else (200, 1.0)
tick_sent = []
tick_mon.notifier.send_webhook = lambda payload, settings: tick_sent.append(dict(payload))
tick_base = T0 + 200_000
for offset in (0, 60, 120):
    tick_mon.next_check = tick_base + offset
    tick_mon.tick(tick_base + offset)
assert len(tick_sent) == 1 and tick_sent[0]['event'] == 'alert_opened' and tick_sent[0]['kind'] == 'http', tick_sent
assert tick_store.execute("SELECT value FROM meta WHERE key='heartbeat'").fetchone()[0] == str(tick_base + 120)

# Old notification rows are pruned.
prune_path = notify_dir / 'prune.json'
prune_path.write_text(json.dumps({'enabled': True, 'webhook': {'url': 'http://127.0.0.1:1/h'}}))
prune_store = monitor.connect(':memory:')
prune_mon = notify_monitor(prune_store, prune_path)
prune_mon.notifier.send_webhook = lambda payload, settings: None
old_created = notify_base - monitor.NOTIFY_KEEP - 10
prune_store.execute('INSERT INTO notifications(created,event,scope,kind,detail) VALUES(?,?,?,?,?)',
                    (old_created, 'alert_opened', 'server', 'disk', 'lama'))
prune_store.execute("INSERT INTO notification_deliveries(notification,channel) VALUES(last_insert_rowid(),'webhook')")
prune_mon.notifier.deliver(notify_base)
assert prune_store.execute('SELECT count(*) FROM notifications').fetchone()[0] == 0

# Webhook transport: real local HTTP receiver, JSON body and HMAC signature; HTTP errors are sanitized.
webhook_capture = {}


class HookHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get('Content-Length', '0'))
        webhook_capture.update(path=self.path, headers={k.lower(): v for k, v in self.headers.items()}, body=self.rfile.read(length))
        self.send_response(500 if self.path == '/fail' else 204)
        self.end_headers()


webhook_server = http.server.HTTPServer(('127.0.0.1', 0), HookHandler)
webhook_port = webhook_server.server_address[1]
webhook_thread = threading.Thread(target=webhook_server.serve_forever, daemon=True)
webhook_thread.start()
try:
    sender = monitor.Notifier(notify_store, config_path=notify_dir / 'none.json', hostname='unit-host')
    payload = {'event': 'alert_opened', 'scope': 'server', 'kind': 'disk', 'detail': 'Disk 90%', 'time': 123, 'host': 'unit-host'}
    sender.send_webhook(payload, {'url': f'http://127.0.0.1:{webhook_port}/hook', 'secret': 'rahasia'})
    assert webhook_capture['path'] == '/hook' and webhook_capture['headers']['content-type'] == 'application/json'
    assert webhook_capture['headers']['x-hera-signature-256'] == 'sha256=' + hmac.new(b'rahasia', webhook_capture['body'], hashlib.sha256).hexdigest()
    assert json.loads(webhook_capture['body'])['event'] == 'alert_opened'
    try:
        sender.send_webhook(payload, {'url': f'http://127.0.0.1:{webhook_port}/fail', 'secret': ''})
        raise AssertionError('HTTP 500 accepted')
    except monitor.NotifyError as error:
        assert str(error) == 'HTTP 500' and '127.0.0.1' not in str(error)
finally:
    webhook_server.shutdown()
    webhook_server.server_close()

# Telegram transport with a fake urlopen: URL, form fields and reply check; errors hide the token.
telegram_seen = {}


class FakeResponse:
    status = 200

    def __init__(self, raw=b'{"ok":true}'):
        self.raw = raw

    def read(self, size=-1):
        return self.raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


original_urlopen = monitor.urllib.request.urlopen


def fake_urlopen(request, timeout=None):
    telegram_seen.update(url=request.full_url, data=request.data, method=request.get_method())
    return FakeResponse()


monitor.urllib.request.urlopen = fake_urlopen
try:
    sender = monitor.Notifier(notify_store, config_path=notify_dir / 'none.json')
    sender.send_telegram({'event': 'alert_opened', 'scope': 'site:4', 'kind': 'volume', 'detail': 'Volume 90%', 'time': 123, 'host': 'unit-host'},
                         {'token': '123:abc_DEF', 'chat_id': '42'})
    assert telegram_seen['url'] == 'https://api.telegram.org/bot123:abc_DEF/sendMessage'
    form = monitor.urllib.parse.parse_qs(telegram_seen['data'].decode())
    assert form['chat_id'] == ['42'] and 'Volume 90%' in form['text'][0] and 'HeraPanel' in form['text'][0]
    monitor.urllib.request.urlopen = lambda request, timeout=None: FakeResponse(b'{"ok":false}')
    try:
        sender.send_telegram({'event': 'alert_resolved', 'scope': 'server', 'kind': 'disk', 'detail': 'normal', 'time': 123, 'host': 'unit-host'},
                             {'token': '123:secret_TOKEN', 'chat_id': '42'})
        raise AssertionError('telegram error reply accepted')
    except monitor.NotifyError as error:
        assert str(error) == 'Telegram menolak pesan.' and 'secret_TOKEN' not in str(error)
finally:
    monitor.urllib.request.urlopen = original_urlopen

# Email transport with a fake SMTP client: STARTTLS, login, headers and body; failures hide credentials.
mail_seen = {}


class FakeSMTP:
    def __init__(self, host, port, timeout=None):
        mail_seen['connect'] = (host, port)

    def starttls(self, context=None):
        mail_seen['starttls'] = True

    def ehlo(self):
        mail_seen['ehlo'] = True

    def login(self, username, password):
        mail_seen['login'] = (username, password)

    def send_message(self, message):
        mail_seen['message'] = message

    def quit(self):
        mail_seen['quit'] = True


original_smtp = monitor.smtplib.SMTP
monitor.smtplib.SMTP = FakeSMTP
try:
    sender = monitor.Notifier(notify_store, config_path=notify_dir / 'none.json')
    sender.send_email({'event': 'alert_opened', 'scope': 'server', 'kind': 'disk', 'detail': 'Disk 90%', 'time': 123, 'host': 'unit-host'},
                      {'host': '127.0.0.1', 'port': 2525, 'ssl': False, 'starttls': True, 'username': 'u',
                       'password': 'sandi-rahasia', 'from': 'monitor@example.test', 'to': ['a@example.test']})
    message = mail_seen['message']
    assert mail_seen['connect'] == ('127.0.0.1', 2525) and mail_seen['starttls'] and mail_seen['ehlo']
    assert mail_seen['login'] == ('u', 'sandi-rahasia') and mail_seen['quit']
    assert message['From'] == 'monitor@example.test' and 'a@example.test' in message['To'] and 'Disk 90%' in message.get_content()

    class FailingSMTP(FakeSMTP):
        def send_message(self, message):
            raise monitor.smtplib.SMTPException('rahasia sandi-rahasia')

    monitor.smtplib.SMTP = FailingSMTP
    try:
        sender.send_email({'event': 'alert_opened', 'scope': 'server', 'kind': 'disk', 'detail': 'x', 'time': 123, 'host': 'h'},
                          {'host': '127.0.0.1', 'port': 2525, 'ssl': False, 'starttls': False, 'username': '',
                           'password': '', 'from': 'monitor@example.test', 'to': ['a@example.test']})
        raise AssertionError('SMTP failure accepted')
    except monitor.NotifyError as error:
        assert 'sandi-rahasia' not in str(error)
finally:
    monitor.smtplib.SMTP = original_smtp

# notify_test CLI helper uses the real config loader and one test event per channel.
test_path = notify_dir / 'cli.json'
test_path.write_text(json.dumps({'enabled': True, 'telegram': {'token': '123:abc', 'chat_id': '7'}}))
original_config = monitor.NOTIFY_CONFIG
monitor.NOTIFY_CONFIG = str(test_path)
original_send = monitor.Notifier.send_telegram
sent_test = []
monitor.Notifier.send_telegram = lambda self, payload, settings: sent_test.append(dict(payload))
try:
    import io
    from contextlib import redirect_stdout
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = monitor.notify_test()
    result = json.loads(buffer.getvalue())
    assert code == 0 and result['ok'] is True and result['channels'] == [{'channel': 'telegram', 'ok': True, 'error': ''}], result
    assert len(sent_test) == 1 and 'Pesan uji' in sent_test[0]['detail']
    test_path.write_text(json.dumps({'enabled': False}))
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = monitor.notify_test()
    assert code == 1 and json.loads(buffer.getvalue())['ok'] is False
    test_path.write_text(json.dumps({'enabled': True, 'telegram': {'token': '123:abc', 'chat_id': '7'}}))
    monitor.Notifier.send_telegram = lambda self, payload, settings: (_ for _ in ()).throw(monitor.NotifyError('HTTP 500'))
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = monitor.notify_test()
    result = json.loads(buffer.getvalue())
    assert code == 1 and result['ok'] is False and result['channels'][0]['error'] == 'HTTP 500', result
finally:
    monitor.NOTIFY_CONFIG = original_config
    monitor.Notifier.send_telegram = original_send
# New site metrics: bounded saved-log summary, certificate days, and backup status/age.
extra_store = monitor.connect(':memory:')
extra_mon = monitor.Monitor(extra_store, host, str(panel), check=lambda domain: (200, 5.0),
                            backup_status=str(backup_status),
                            log_summary=lambda name: {'requests': 12, 'bytes': 345, 'errors': 2})
extra_mon.sites, extra_mon.next_check = [{'id': 1, 'domain': 'one.test', 'ready': True, 'staging': False}], float('inf')
old_cert = monitor.certificate_days
monitor.certificate_days = lambda site, now: 12.5
try:
    found = extra_mon.checks(T0)
finally:
    monitor.certificate_days = old_cert
values = {(scope, metric): value for scope, metric, value in found}
assert values[('site:1', 'log_requests')] == 12.0 and values[('site:1', 'log_bytes')] == 345.0
assert values[('site:1', 'log_errors')] == 2.0 and values[('site:1', 'cert_days_left')] == 12.5
assert monitor.certificate_days({'id': 1}, T0) is None or isinstance(monitor.certificate_days({'id': 1}, T0), float)
backup_metric_file = tmp / 'backup-metrics.json'
backup_metric_file.write_text(json.dumps({'ok': True, 'last_success': 1_800_000_000, 'error': None}))
metric_mon = monitor.Monitor(monitor.connect(':memory:'), host, str(panel), check=check,
                             backup_status=str(backup_metric_file))
metric_mon.sites, metric_mon.next_check = [], float('inf')
metric_mon.sampler.server = lambda unused: []
metric_mon.sampler.site = lambda unused, site: []
metric_mon.tick(1_800_000_100)
row = metric_mon.db.execute("SELECT value FROM latest WHERE scope='server' AND metric='backup_ok'").fetchone()
assert row and row[0] == 1.0
row = metric_mon.db.execute("SELECT value FROM latest WHERE scope='server' AND metric='backup_age_seconds'").fetchone()
assert row and row[0] == 100.0
backup_metric_file.write_text(json.dumps({'ok': False, 'last_success': None, 'error': 'gagal'}))
metric_mon.tick(1_800_000_110)
row = metric_mon.db.execute("SELECT value FROM latest WHERE scope='server' AND metric='backup_ok'").fetchone()
assert row and row[0] == 0.0
print('monitor OK')
