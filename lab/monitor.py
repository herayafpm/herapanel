"""HeraPanel local monitoring collector. Runs as root as its own service, apart from the agent and the panel.

Every 10 s it reads /proc and the cgroup v2 counters of each site. Every 60 s it asks each ready site
for "/" over loopback. Per-minute (24 h) and per-hour (30 d) history goes to its own SQLite file; the
panel opens that file read-only. Local alerts need a condition to persist for several samples and merge
repeats per object. The collector never restarts or changes a service, and it never trusts site data
beyond a strict domain check: cgroup paths come from integer ids, the HTTP target is fixed to loopback.
"""
import json
import os
from pathlib import Path
import pwd
import re
import signal
import sqlite3
import sys
import time
import traceback
import webserver
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from http.client import HTTPConnection

import dbconnect
import sysinfo

_SETTINGS = sysinfo.monitor_settings()
INTERVAL = _SETTINGS['interval']
CHECK_EVERY = 60
STALE_AFTER = 3 * INTERVAL          # three missed intervals mean "Kedaluwarsa"
DISK_LIMIT = 85.0                   # percent used ...
DISK_OPEN_AFTER = max(1, round(600 / INTERVAL))   # ten minutes regardless of sampling interval
DISK_CLEAR_AFTER = max(1, round(60 / INTERVAL))
HTTP_OPEN_AFTER = 3                 # three failed checks in a row
HTTP_CLEAR_AFTER = 2
HTTP_TIMEOUT = 3
HTTP_WORKERS = _SETTINGS['http_workers']
HTTP_ADDRESS = ('127.0.0.1', webserver.PUBLIC_PORT)  # local frontend for hera sites
BACKUP_STATUS = os.environ.get('HERA_BACKUP_STATUS', '/var/lib/hera-panel/panel-backup-status.json')
BACKUP_MAX_AGE = 26 * 3600
try:
    BACKUP_OPEN_SECONDS = max(1, int(os.environ.get('HERA_BACKUP_OPEN_SECONDS', '1800')))
except ValueError:
    BACKUP_OPEN_SECONDS = 1800
BACKUP_OPEN_AFTER = max(1, round(BACKUP_OPEN_SECONDS / INTERVAL))  # failed/missing status persistence; default 30 minutes
BACKUP_CLEAR_AFTER = 2
BUDGET = 256 * 1024 * 1024
KEEP_MINUTES = 24 * 3600
KEEP_HOURS = 30 * 24 * 3600
TIGHT_MINUTES = 6 * 3600
TIGHT_HOURS = 7 * 24 * 3600
KEEP_ALERTS = 90 * 24 * 3600

SCHEMA = """
CREATE TABLE IF NOT EXISTS series(
 res TEXT NOT NULL, ts INTEGER NOT NULL, scope TEXT NOT NULL, metric TEXT NOT NULL,
 avg REAL NOT NULL, peak REAL NOT NULL, n INTEGER NOT NULL,
 PRIMARY KEY(res,scope,metric,ts)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS series_age ON series(res,ts);
CREATE TABLE IF NOT EXISTS latest(
 scope TEXT NOT NULL, metric TEXT NOT NULL, ts INTEGER NOT NULL, value REAL NOT NULL,
 PRIMARY KEY(scope,metric)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS alerts(
 id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, kind TEXT NOT NULL,
 opened INTEGER NOT NULL, updated INTEGER NOT NULL, resolved INTEGER, detail TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_alert ON alerts(scope,kind) WHERE resolved IS NULL;
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
"""


def number(text):
    return float(text.strip().split()[0])


class Host:
    """Where counters come from. Tests point these at a fake tree."""

    def __init__(self, proc='/proc', cgroup='/sys/fs/cgroup', disk='/', statvfs=os.statvfs, uid_of=None):
        self.proc, self.cgroup, self.disk, self.statvfs = proc, cgroup, disk, statvfs
        self.uid_of = uid_of or (lambda name: pwd.getpwnam(name).pw_uid)

    def read(self, *parts):
        with open(os.path.join(*parts), encoding='ascii') as handle:
            return handle.read()

    def cpu(self):
        fields = [int(x) for x in self.read(self.proc, 'stat').splitlines()[0].split()[1:9]]
        return sum(fields) - fields[3] - fields[4], sum(fields)

    def memory(self):
        info = {}
        for line in self.read(self.proc, 'meminfo').splitlines():
            key, _, rest = line.partition(':')
            info[key] = int(rest.split()[0])
        return info

    def pressure(self):
        for line in self.read(self.proc, 'pressure', 'memory').splitlines():
            if line.startswith('some'):
                return float(dict(p.split('=') for p in line.split()[1:])['avg10'])
        raise ValueError('no pressure line')

    def network(self):
        rx = tx = 0
        for line in self.read(self.proc, 'net', 'dev').splitlines()[2:]:
            name, _, rest = line.partition(':')
            if name.strip() == 'lo':
                continue
            fields = rest.split()
            rx, tx = rx + int(fields[0]), tx + int(fields[8])
        return rx, tx

    def group(self, site):
        name = f"hp_panel_{site['id']}"
        if site['mode'] == 'Native':
            return os.path.join(self.cgroup, f'hera_{name}.slice')
        return os.path.join(self.cgroup, 'user.slice', f'user-{self.uid_of(name)}.slice')

    def site_volume(self, site):
        # O_PATH does not require permission to read the site's private directory.
        # A missing mount must never be reported as the capacity of its parent.
        site_id = site['id']
        if type(site_id) is not int or not 0 < site_id < 10**12:
            raise ValueError('invalid site id')
        flags = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        base = os.open('/srv/hera/sites', flags)
        try:
            volume = os.open(f'hp_panel_{site_id}', flags, dir_fd=base)
            try:
                if os.fstat(base).st_dev == os.fstat(volume).st_dev:
                    raise ValueError('site volume is not mounted')
                return os.fstatvfs(volume)
            finally:
                os.close(volume)
        finally:
            os.close(base)


class Sampler:
    """Turns counters into rates from the time that really passed. A reset or a first reading gives nothing."""

    def __init__(self, host):
        self.host, self.last = host, {}

    def delta(self, key, now, value):
        old = self.last.get(key)
        self.last[key] = (now, value)
        if old is None or value < old[1] or now <= old[0]:
            return None
        return (value - old[1]) / (now - old[0]), value - old[1]

    def guarded(self, produce):
        try:
            return produce()
        except (OSError, ValueError, KeyError, IndexError, LookupError):
            return []   # a missing source is missing data, never a zero

    def server(self, now):
        host = self.host

        def cpu():
            busy, total = host.cpu()
            old = self.last.get('cpu')
            self.last['cpu'] = (busy, total)
            if old and total > old[1] and busy >= old[0]:
                return [('cpu_pct', 100.0 * (busy - old[0]) / (total - old[1]))]
            return []

        def memory():
            info = host.memory()
            out = [('mem_avail_pct', 100.0 * info['MemAvailable'] / info['MemTotal'])]
            if info.get('SwapTotal'):
                out.append(('swap_used_pct', 100.0 * (info['SwapTotal'] - info['SwapFree']) / info['SwapTotal']))
            return out

        def disk():
            stat = host.statvfs(host.disk)
            out = []
            if stat.f_blocks:
                out.append(('disk_used_pct', 100.0 * (stat.f_blocks - stat.f_bfree) / (stat.f_blocks - stat.f_bfree + stat.f_bavail)))
            if stat.f_files:
                out.append(('inode_used_pct', 100.0 * (stat.f_files - stat.f_ffree) / stat.f_files))
            return out

        def network():
            rx, tx = host.network()
            out = []
            for name, value in (('net_rx_kbps', rx), ('net_tx_kbps', tx)):
                rate = self.delta(name, now, value)
                if rate:
                    out.append((name, rate[0] * 8 / 1000))
            return out

        found = []
        for produce in (cpu, memory, disk, network, lambda: [('mem_psi', self.host.pressure())]):
            found += self.guarded(produce)
        return [('server', metric, value) for metric, value in found]

    def site(self, now, site):
        scope, host = f"site:{site['id']}", self.host

        def counters():
            path = host.group(site)
            usec = int(dict(l.split() for l in host.read(path, 'cpu.stat').splitlines())['usage_usec'])
            out = [('mem_mib', number(host.read(path, 'memory.current')) / 1048576),
                   ('pids', number(host.read(path, 'pids.current')))]
            rate = self.delta(scope, now, usec)
            if rate:   # percent of one core, the unit of the plan limit
                out.append(('cpu_pct', rate[0] / 1e4))
            return out

        def volume():
            stat = host.site_volume(site)
            out = []
            if stat.f_blocks:
                out.append(('volume_used_pct', 100.0 * (stat.f_blocks - stat.f_bfree) / stat.f_blocks))
                out.append(('volume_used_mib', (stat.f_blocks - stat.f_bfree) * stat.f_frsize / 1048576))
                out.append(('volume_total_mib', stat.f_blocks * stat.f_frsize / 1048576))
            if stat.f_files:
                out.append(('volume_inode_pct', 100.0 * (stat.f_files - stat.f_ffree) / stat.f_files))
            return out

        return [(scope, metric, value) for metric, value in self.guarded(counters) + self.guarded(volume)]


PROBE_KEY = os.environ.get('HERA_PROBE_KEY', '/var/lib/hera-agent/probe.key')


def probe_key():
    try:
        with open(PROBE_KEY, encoding='ascii') as handle:
            return handle.read().strip()
    except OSError:
        return None


def address():
    """Tests point HTTP_ADDRESS elsewhere; the default follows the web server in use."""
    return ('127.0.0.1', webserver.probe_port()) if HTTP_ADDRESS == ('127.0.0.1', webserver.PUBLIC_PORT) else HTTP_ADDRESS


def fetch(domain, staging=False):
    """One loopback request with the site's Host header. Returns (status, milliseconds); status None on failure.
    Staging sites ask for a login; the probe secret stands in for it."""
    start = time.monotonic()
    try:
        conn = HTTPConnection(*address(), timeout=HTTP_TIMEOUT)
        headers = {'Host': domain, 'Connection': 'close', 'User-Agent': 'hera-monitor'}
        if staging and probe_key() and webserver.probe_needs_secret():
            headers['X-Hera-Probe'] = probe_key()
        conn.request('GET', '/', headers=headers)
        response = conn.getresponse()
        response.read(1024)
        status = response.status
        conn.close()
    except (OSError, ValueError):
        status = None
    return status, (time.monotonic() - start) * 1000


DOMAIN = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+')


def load_sites(path):
    """Deployed sites with the facts that decide whether to measure and check them."""
    db = dbconnect.connect(path, readonly=True)
    try:
        rows = db.execute("""SELECT s.id,s.domain,s.mode,d.state,(p.site IS NOT NULL OR m.blocked),(stg.site IS NOT NULL)
            FROM deployments d JOIN sites s ON s.id=d.site JOIN members m ON m.id=s.owner
            LEFT JOIN paused p ON p.site=s.id LEFT JOIN stagings stg ON stg.site=s.id""").fetchall()
    finally:
        db.close()
    sites = []
    for sid, domain, mode, state, stopped, staging in rows:
        if type(sid) is int and 0 < sid < 10**12 and mode in ('Native', 'Container') and DOMAIN.fullmatch(domain) and len(domain) <= 253:
            sites.append(dict(id=sid, domain=domain, mode=mode, ready=state == 'ready' and not stopped, staging=bool(staging)))
    return sites


class Alerts:
    """Open and close alerts only after a condition persisted. One open alert per object and kind."""

    def __init__(self, db):
        self.db, self.streak = db, {}
        self.open = {(s, k) for s, k in db.execute('SELECT scope,kind FROM alerts WHERE resolved IS NULL')}

    def observe(self, now, scope, kind, bad, detail, open_after, clear_after):
        key = (scope, kind)
        bad_run, good_run = self.streak.get(key, (0, 0))
        bad_run, good_run = (bad_run + 1, 0) if bad else (0, good_run + 1)
        self.streak[key] = (bad_run, good_run)
        if bad and key not in self.open and bad_run >= open_after:
            self.db.execute('INSERT INTO alerts(scope,kind,opened,updated,detail) VALUES(?,?,?,?,?)', (scope, kind, now, now, detail))
            self.open.add(key)
        elif bad and key in self.open:
            self.db.execute('UPDATE alerts SET updated=?,detail=? WHERE scope=? AND kind=? AND resolved IS NULL', (now, detail, scope, kind))
        elif not bad and key in self.open and good_run >= clear_after:
            self.close(now, scope, kind, 'Kembali normal.')

    def close(self, now, scope, kind, note):
        self.db.execute('UPDATE alerts SET resolved=?,updated=?,detail=detail||?||? WHERE scope=? AND kind=? AND resolved IS NULL',
                        (now, now, ' ', note, scope, kind))
        self.open.discard((scope, kind))
        self.streak.pop((scope, kind), None)

    def release(self, now, scope, kind, note):
        """The condition no longer applies (site stopped, not ready): no alert, no streak."""
        self.streak.pop((scope, kind), None)
        if (scope, kind) in self.open:
            self.close(now, scope, kind, note)


class Monitor:
    def __init__(self, db, host, panel_db, budget=BUDGET, check=fetch, backup_status=BACKUP_STATUS):
        self.db, self.host, self.panel_db, self.budget, self.check = db, host, panel_db, budget, check
        self.backup_status = backup_status
        self.sampler, self.alerts = Sampler(host), Alerts(db)
        self.sites, self.next_check = [], 0
        self.minute, self.bucket = None, {}

    @contextmanager
    def txn(self):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            yield
        except BaseException:
            self.db.execute('ROLLBACK')
            raise
        self.db.execute('COMMIT')

    def used(self):
        pages, size, free = (self.db.execute(f'PRAGMA {p}').fetchone()[0] for p in ('page_count', 'page_size', 'freelist_count'))
        return (pages - free) * size

    def checks(self, now):
        found, ready = [], [s for s in self.sites if s['ready']]
        for site in self.sites:
            if not site['ready']:
                self.alerts.release(now, f"site:{site['id']}", 'http', 'Situs dihentikan atau belum siap.')
        pool = ThreadPoolExecutor(HTTP_WORKERS)
        try:
            futures = {pool.submit(self.check, s['domain'], *([True] if s['staging'] else [])): s for s in ready}
            done, _ = wait(futures, timeout=HTTP_TIMEOUT * 3 + 1)
            for future, site in futures.items():
                status, millis = future.result() if future in done and not future.exception() else (None, None)
                scope = f"site:{site['id']}"
                up = status is not None and status < 500
                found += [(scope, 'http_up', 1.0 if up else 0.0)]
                if millis is not None and up:
                    found.append((scope, 'http_ms', millis))
                detail = 'Pemeriksaan HTTP gagal berturut-turut: ' + (f'status {status}.' if status else 'tidak ada respons.')
                self.alerts.observe(now, scope, 'http', not up, detail, HTTP_OPEN_AFTER, HTTP_CLEAR_AFTER)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        return found

    def backup_health(self, now):
        path = Path(self.backup_status)
        try:
            if not path.is_file():
                return True, 'Status backup state panel belum tersedia.'
            info = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(info, dict):
                raise ValueError('not a dict')
        except (OSError, ValueError, json.JSONDecodeError):
            return True, 'Status backup state panel tidak dapat dibaca.'
        if info.get('ok') is not True:
            detail = info.get('error') or 'Backup state panel terakhir gagal.'
            return True, 'Backup state panel gagal: ' + str(detail)[:200]
        last = info.get('last_success')
        if type(last) is not int or last <= 0:
            return True, 'Backup state panel belum pernah berhasil.'
        if now - last > BACKUP_MAX_AGE:
            hours = max(0, int((now - last) // 3600))
            return True, f'Backup state panel terakhir {hours} jam lalu (batas {BACKUP_MAX_AGE // 3600} jam).'
        return False, ''

    def tick(self, now):
        samples = self.sampler.server(now)
        if now >= self.next_check:
            self.next_check = now + CHECK_EVERY
            try:
                self.sites = load_sites(self.panel_db)
            except sqlite3.Error:
                pass    # keep the last known list; the panel database may be briefly busy
            samples += self.checks(now)
        for site in self.sites:
            samples += self.sampler.site(now, site)
        with self.txn():
            if self.minute is None:
                self.minute = now // 60
            elif now // 60 != self.minute:
                self.flush(now)
                self.minute = now // 60
            for scope, metric, value in samples:
                slot = self.bucket.setdefault((scope, metric), [0.0, 0, value])
                slot[0] += value
                slot[1] += 1
                slot[2] = max(slot[2], value)
                self.db.execute('INSERT OR REPLACE INTO latest VALUES(?,?,?,?)', (scope, metric, now, value))
            for scope, metric, value in samples:
                if (scope, metric) == ('server', 'disk_used_pct'):
                    self.alerts.observe(now, 'server', 'disk', value > DISK_LIMIT,
                                        f'Disk terpakai {value:.0f}% (batas {DISK_LIMIT:.0f}%).', DISK_OPEN_AFTER, DISK_CLEAR_AFTER)
            # Missing measurements break both streaks, but cannot resolve an
            # existing alert: an unavailable volume is not evidence of recovery.
            observed = {(scope, metric): value for scope, metric, value in samples}
            for site in self.sites:
                scope = f"site:{site['id']}"
                for metric, kind, label in (('volume_used_pct', 'volume', 'Volume'),
                                             ('volume_inode_pct', 'volume_inode', 'Inode volume')):
                    value = observed.get((scope, metric))
                    if value is None:
                        self.alerts.streak.pop((scope, kind), None)
                    else:
                        self.alerts.observe(now, scope, kind, value > DISK_LIMIT,
                                            f'{label} terpakai {value:.0f}% (batas {DISK_LIMIT:.0f}%).',
                                            DISK_OPEN_AFTER, DISK_CLEAR_AFTER)
            bad, detail = self.backup_health(now)
            self.alerts.observe(now, 'server', 'backup', bad, detail, BACKUP_OPEN_AFTER, BACKUP_CLEAR_AFTER)
            self.db.execute("INSERT OR REPLACE INTO meta VALUES('heartbeat',?)", (str(now),))
            self.db.execute("INSERT OR REPLACE INTO meta VALUES('interval',?)", (str(INTERVAL),))

    def flush(self, now):
        stamp, bucket, self.bucket = self.minute * 60, self.bucket, {}
        used = self.used()
        paused = used >= self.budget
        self.db.execute("INSERT OR REPLACE INTO meta VALUES('history_paused',?)", ('1' if paused else '0',))
        tight = used > self.budget * 0.9
        self.db.execute('DELETE FROM series WHERE res=? AND ts<?', ('m', now - (TIGHT_MINUTES if tight else KEEP_MINUTES)))
        self.db.execute('DELETE FROM series WHERE res=? AND ts<?', ('h', now - (TIGHT_HOURS if tight else KEEP_HOURS)))
        self.db.execute('DELETE FROM alerts WHERE resolved IS NOT NULL AND resolved<?', (now - KEEP_ALERTS,))
        self.db.execute('DELETE FROM latest WHERE ts<?', (now - 86400,))
        if paused:
            return      # alerts keep working from memory; history stops until space is back
        for (scope, metric), (total, count, peak) in bucket.items():
            row = (scope, metric, total / count, peak, count)
            self.db.execute('INSERT OR REPLACE INTO series VALUES(?,?,?,?,?,?,?)', ('m', stamp, *row))
            self.db.execute("""INSERT INTO series VALUES('h',?,?,?,?,?,?)
                ON CONFLICT(res,scope,metric,ts) DO UPDATE SET
                 avg=(avg*n+excluded.avg*excluded.n)/(n+excluded.n),peak=max(peak,excluded.peak),n=n+excluded.n""",
                (stamp - stamp % 3600, *row))


def connect(path):
    db = dbconnect.connect(path, isolation_level=None)
    db.execute('PRAGMA journal_mode=DELETE')    # the panel reads without write access to the directory
    db.execute('PRAGMA synchronous=NORMAL')
    db.executescript(SCHEMA)
    return db


def main():
    data = os.environ.get('HERA_DATA', '/var/lib/hera-panel/data')
    out = os.environ.get('HERA_METRICS', '/var/lib/hera-monitor/metrics.db')
    os.umask(0o027)
    os.makedirs(os.path.dirname(out), mode=0o2750, exist_ok=True)
    monitor = Monitor(connect(out), Host(), os.path.join(data, 'hera.db'))
    stop = []
    for number_ in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number_, lambda *_: stop.append(1))
    while not stop:
        started = time.time()
        try:
            monitor.tick(int(started))
        except Exception:
            traceback.print_exc()
        time.sleep(max(0.5, INTERVAL - (time.time() - started)))


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    main()
