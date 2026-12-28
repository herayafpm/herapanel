"""HeraPanel local monitoring collector. Runs as root as its own service, apart from the agent and the panel.

Every 10 s it reads /proc and the cgroup v2 counters of each site. Every 60 s it asks each ready site
for "/" over loopback. Per-minute (24 h) and per-hour (30 d) history goes to its own SQLite file; the
panel opens that file read-only. Local alerts need a condition to persist for several samples and merge
repeats per object. The collector never restarts or changes a service, and it never trusts site data
beyond a strict domain check: cgroup paths come from integer ids, the HTTP target is fixed to loopback.
"""
import hashlib
import hmac
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import signal
import smtplib
import socket
import sqlite3
import ssl
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import webserver
import sitelogs
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from email.message import EmailMessage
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
NOTIFY_CONFIG = os.environ.get('HERA_NOTIFY_CONFIG', '/var/lib/hera-monitor/notify.json')
NOTIFY_TIMEOUT = 5
NOTIFY_ATTEMPTS = 5
NOTIFY_KEEP = 7 * 24 * 3600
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
CREATE TABLE IF NOT EXISTS notifications(
 id INTEGER PRIMARY KEY AUTOINCREMENT, created INTEGER NOT NULL, event TEXT NOT NULL,
 scope TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notification_deliveries(
 notification INTEGER NOT NULL, channel TEXT NOT NULL,
 sent INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
 next_attempt INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '',
 PRIMARY KEY(notification,channel)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS delivery_due ON notification_deliveries(sent,next_attempt);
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

    def disk_io(self):
        read = written = 0
        for line in self.read(self.proc, 'diskstats').splitlines():
            fields = line.split()
            if len(fields) < 14:
                continue
            name = fields[2]
            if re.fullmatch(r'(?:sd[a-z]+|vd[a-z]+|xvd[a-z]+|nvme\d+n\d+|mmcblk\d+)', name) is None:
                continue
            read += int(fields[5]) * 512
            written += int(fields[9]) * 512
        return read, written

    def mail_queue(self, now):
        if not Path('/etc/hera-mail/postfix/main.cf').is_file():
            return None
        binary = shutil.which('postqueue') or '/usr/sbin/postqueue'
        if not Path(binary).is_file():
            return None
        result = subprocess.run([binary, '-c', '/etc/hera-mail/postfix', '-j'],
                                capture_output=True, text=True, timeout=5)
        if result.returncode != 0:
            return None
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        oldest = None
        for line in lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            arrival = item.get('arrival_time')
            if isinstance(arrival, (int, float)):
                age = max(0.0, now - float(arrival))
                oldest = age if oldest is None else max(oldest, age)
        return len(lines), oldest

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
                frsize = getattr(stat, 'f_frsize', 4096) or 4096
                out.append(('disk_total_mib', stat.f_blocks * frsize / 1048576))
                out.append(('disk_free_mib', stat.f_bavail * frsize / 1048576))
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

        def disk_io():
            if not hasattr(host, 'disk_io'):
                return []
            read, written = host.disk_io()
            out = []
            for name, value in (('disk_read_kbps', read), ('disk_write_kbps', written)):
                rate = self.delta(name, now, value)
                if rate:
                    out.append((name, rate[0] / 1000))
            return out

        def mail():
            if not hasattr(host, 'mail_queue'):
                return []
            result = host.mail_queue(now)
            if not result:
                return []
            count, oldest = result
            out = [('mail_queue_messages', float(count))]
            if oldest is not None:
                out.append(('mail_queue_oldest_s', float(oldest)))
            return out

        found = []
        for produce in (cpu, memory, disk, network, disk_io, mail, lambda: [('mem_psi', self.host.pressure())]):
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


class NotifyError(Exception):
    """A notification failure whose message is safe to store and log (never contains URLs or secrets)."""


def _notify_text(value, name, limit, allow_empty=False):
    if not isinstance(value, str):
        raise ValueError(f'{name} harus teks.')
    value = value.strip()
    if (not value and not allow_empty) or len(value) > limit or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError(f'{name} tidak valid.')
    return value


def _notify_address(value, name):
    value = _notify_text(value, name, 254)
    if value.count('@') != 1 or any(char.isspace() or char in ',;<>' for char in value):
        raise ValueError(f'{name} tidak valid.')
    local, domain = value.split('@')
    if not local or not domain or '.' not in domain:
        raise ValueError(f'{name} tidak valid.')
    return value


def _notify_url(value, name):
    value = _notify_text(value, name, 2048)
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise ValueError(f'{name} tidak valid.')
    return value


def load_notify_config(path):
    """Load the root-owned operator JSON file. Missing or disabled returns None; invalid raises ValueError."""
    path = Path(path)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeError) as error:
        raise ValueError('file tidak dapat dibaca.') from error
    except json.JSONDecodeError as error:
        raise ValueError('JSON tidak valid.') from error
    if not isinstance(raw, dict):
        raise ValueError('konfigurasi harus objek JSON.')
    enabled = raw.get('enabled', False)
    if not isinstance(enabled, bool):
        raise ValueError('enabled harus boolean.')
    if not enabled:
        return None
    resolved = raw.get('notify_resolved', True)
    if not isinstance(resolved, bool):
        raise ValueError('notify_resolved harus boolean.')
    channels = {}
    webhook = raw.get('webhook')
    if webhook is not None:
        if not isinstance(webhook, dict):
            raise ValueError('webhook harus objek.')
        secret = webhook.get('secret', '')
        if not isinstance(secret, str) or len(secret) > 256 or any(ord(char) < 32 or ord(char) == 127 for char in secret):
            raise ValueError('webhook.secret tidak valid.')
        channels['webhook'] = {'url': _notify_url(webhook.get('url'), 'webhook.url'), 'secret': secret}
    telegram = raw.get('telegram')
    if telegram is not None:
        if not isinstance(telegram, dict):
            raise ValueError('telegram harus objek.')
        token = _notify_text(telegram.get('token'), 'telegram.token', 256)
        if any(char.isspace() for char in token):
            raise ValueError('telegram.token tidak valid.')
        chat = telegram.get('chat_id')
        if isinstance(chat, int) and not isinstance(chat, bool):
            chat = str(chat)
        chat = _notify_text(chat, 'telegram.chat_id', 64)
        channels['telegram'] = {'token': token, 'chat_id': chat}
    email = raw.get('email')
    if email is not None:
        if not isinstance(email, dict):
            raise ValueError('email harus objek.')
        host = _notify_text(email.get('host'), 'email.host', 255)
        if any(char.isspace() for char in host):
            raise ValueError('email.host tidak valid.')
        port = email.get('port', 25)
        if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
            raise ValueError('email.port tidak valid.')
        use_ssl = email.get('ssl', False)
        starttls = email.get('starttls', False)
        if not isinstance(use_ssl, bool) or not isinstance(starttls, bool) or (use_ssl and starttls):
            raise ValueError('email.ssl/starttls tidak valid.')
        username = email.get('username', '')
        password = email.get('password', '')
        if not isinstance(username, str) or len(username) > 255 or not isinstance(password, str) or len(password) > 512:
            raise ValueError('email.kredensial tidak valid.')
        sender = _notify_address(email.get('from'), 'email.from')
        recipients = email.get('to')
        if isinstance(recipients, str):
            recipients = [item.strip() for item in recipients.split(',') if item.strip()]
        if not isinstance(recipients, list) or not 1 <= len(recipients) <= 10:
            raise ValueError('email.to tidak valid.')
        recipients = [_notify_address(item, 'email.to') for item in recipients]
        channels['email'] = {
            'host': host, 'port': port, 'ssl': use_ssl, 'starttls': starttls,
            'username': username, 'password': password, 'from': sender, 'to': recipients,
        }
    if not channels:
        return None
    return {'notify_resolved': resolved, 'channels': channels}


KIND_NAMES = {'disk': 'Disk server', 'volume': 'Volume situs', 'volume_inode': 'Inode volume situs',
              'http': 'HTTP situs', 'backup': 'Backup state panel'}


def notification_message(payload):
    scope = 'Server' if payload['scope'] == 'server' else 'Situs #' + payload['scope'].split(':', 1)[-1]
    kind = KIND_NAMES.get(payload['kind'], payload['kind'])
    title = '[HeraPanel] Peringatan baru' if payload['event'] == 'alert_opened' else '[HeraPanel] Peringatan selesai'
    when = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(payload['time']))
    text = (f"{title}\nObjek: {scope}\nJenis: {kind}\nDetail: {payload['detail']}\n"
            f"Waktu: {when}\nHost: {payload['host']}")
    return title, text[:4000]


class Notifier:
    """Queues alert open/close events in metrics.db and delivers them to enabled operator channels.

    Config: root-owned JSON at /var/lib/hera-monitor/notify.json (see deploy/MONITORING.md). Delivery
    failures are retried per channel with bounded backoff; network errors never expose URLs or tokens.
    """

    def __init__(self, db, config_path=None, hostname=None):
        self.db = db
        self.config_path = Path(config_path or NOTIFY_CONFIG)
        self.hostname = hostname or socket.gethostname()
        self._last_error = None

    def config(self):
        try:
            cfg = load_notify_config(self.config_path)
        except ValueError as error:
            message = str(error)
            if message != self._last_error:
                print(f'notifikasi: konfigurasi tidak valid: {message}', file=sys.stderr)
                self._last_error = message
            return None
        self._last_error = None
        return cfg

    def record(self, event, now, scope, kind, detail):
        cfg = self.config()
        if not cfg or (event == 'resolved' and not cfg['notify_resolved']):
            return
        code = 'alert_opened' if event == 'opened' else 'alert_resolved'
        detail = str(detail)[:500]
        cursor = self.db.execute(
            'INSERT INTO notifications(created,event,scope,kind,detail) VALUES(?,?,?,?,?)',
            (now, code, str(scope)[:80], str(kind)[:40], detail))
        notification = cursor.lastrowid
        for channel in sorted(cfg['channels']):
            self.db.execute('INSERT OR IGNORE INTO notification_deliveries(notification,channel,next_attempt) VALUES(?,?,?)',
                            (notification, channel, now))

    def send_webhook(self, payload, settings):
        data = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        headers = {'Content-Type': 'application/json', 'User-Agent': 'HeraPanel-Monitor/1'}
        if settings.get('secret'):
            headers['X-Hera-Signature-256'] = 'sha256=' + hmac.new(
                settings['secret'].encode('utf-8'), data, hashlib.sha256).hexdigest()
        request = urllib.request.Request(settings['url'], data=data, headers=headers, method='POST')
        try:
            with urllib.request.urlopen(request, timeout=NOTIFY_TIMEOUT) as response:
                response.read(2048)
                if not 200 <= response.status < 300:
                    raise NotifyError(f'HTTP {response.status}')
        except urllib.error.HTTPError as error:
            raise NotifyError(f'HTTP {error.code}') from None
        except (OSError, ValueError) as error:
            raise NotifyError(type(error).__name__) from None

    def send_telegram(self, payload, settings):
        _, text = notification_message(payload)
        data = urllib.parse.urlencode({
            'chat_id': settings['chat_id'], 'text': text, 'disable_web_page_preview': 'true'}).encode('utf-8')
        url = 'https://api.telegram.org/bot' + urllib.parse.quote(settings['token'], safe=':') + '/sendMessage'
        request = urllib.request.Request(url, data=data, headers={
            'Content-Type': 'application/x-www-form-urlencoded', 'User-Agent': 'HeraPanel-Monitor/1'}, method='POST')
        try:
            with urllib.request.urlopen(request, timeout=NOTIFY_TIMEOUT) as response:
                raw = response.read(65536)
                if response.status != 200:
                    raise NotifyError(f'HTTP {response.status}')
        except urllib.error.HTTPError as error:
            raise NotifyError(f'HTTP {error.code}') from None
        except (OSError, ValueError) as error:
            raise NotifyError(type(error).__name__) from None
        try:
            reply = json.loads(raw)
        except (ValueError, TypeError):
            reply = None
        if not isinstance(reply, dict) or reply.get('ok') is not True:
            raise NotifyError('Telegram menolak pesan.')

    def send_email(self, payload, settings):
        subject, text = notification_message(payload)
        message = EmailMessage()
        message['Subject'] = subject
        message['From'] = settings['from']
        message['To'] = ', '.join(settings['to'])
        message.set_content(text)
        smtp = None
        try:
            if settings['ssl']:
                smtp = smtplib.SMTP_SSL(settings['host'], settings['port'], timeout=NOTIFY_TIMEOUT,
                                        context=ssl.create_default_context())
            else:
                smtp = smtplib.SMTP(settings['host'], settings['port'], timeout=NOTIFY_TIMEOUT)
            if settings['starttls']:
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
            if settings['username']:
                smtp.login(settings['username'], settings['password'])
            smtp.send_message(message)
        except smtplib.SMTPResponseException as error:
            raise NotifyError(f'SMTP {error.smtp_code}') from None
        except (smtplib.SMTPException, OSError, ssl.SSLError) as error:
            raise NotifyError(type(error).__name__) from None
        finally:
            if smtp is not None:
                try:
                    smtp.quit()
                except Exception:
                    try:
                        smtp.close()
                    except Exception:
                        pass

    def deliver(self, now):
        cutoff = now - NOTIFY_KEEP
        self.db.execute('DELETE FROM notification_deliveries WHERE notification IN (SELECT id FROM notifications WHERE created<?)', (cutoff,))
        self.db.execute('DELETE FROM notifications WHERE created<?', (cutoff,))
        cfg = self.config()
        if not cfg:
            return
        rows = self.db.execute("""SELECT d.notification,d.channel,d.attempts,d.next_attempt,
                n.event,n.scope,n.kind,n.detail,n.created
            FROM notification_deliveries d JOIN notifications n ON n.id=d.notification
            WHERE d.sent=0 AND d.next_attempt<=? ORDER BY d.notification,d.channel LIMIT 20""", (now,)).fetchall()
        for notification, channel, attempts, next_attempt, event, scope, kind, detail, created in rows:
            settings = cfg['channels'].get(channel)
            if settings is None:
                self.db.execute('UPDATE notification_deliveries SET sent=2,error=? WHERE notification=? AND channel=?',
                                ('Saluran dinonaktifkan.', notification, channel))
                continue
            payload = {'event': event, 'scope': scope, 'kind': kind, 'detail': detail, 'time': now,
                       'created': created, 'host': self.hostname, 'source': 'hera-monitor'}
            try:
                if channel == 'webhook':
                    self.send_webhook(payload, settings)
                elif channel == 'telegram':
                    self.send_telegram(payload, settings)
                elif channel == 'email':
                    self.send_email(payload, settings)
                else:
                    raise NotifyError('Saluran tidak dikenal.')
                self.db.execute('UPDATE notification_deliveries SET sent=1,attempts=attempts+1,next_attempt=0,error=? WHERE notification=? AND channel=?',
                                ('', notification, channel))
            except NotifyError as error:
                attempts += 1
                status = 2 if attempts >= NOTIFY_ATTEMPTS else 0
                delay = min(3600, 30 * (2 ** (attempts - 1)))
                self.db.execute('UPDATE notification_deliveries SET sent=?,attempts=?,next_attempt=?,error=? WHERE notification=? AND channel=?',
                                (status, attempts, now + delay, str(error)[:200], notification, channel))
            except Exception as error:
                attempts += 1
                status = 2 if attempts >= NOTIFY_ATTEMPTS else 0
                delay = min(3600, 30 * (2 ** (attempts - 1)))
                self.db.execute('UPDATE notification_deliveries SET sent=?,attempts=?,next_attempt=?,error=? WHERE notification=? AND channel=?',
                                (status, attempts, now + delay, type(error).__name__, notification, channel))


class Alerts:
    """Open and close alerts only after a condition persisted. One open alert per object and kind."""

    def __init__(self, db, on_event=None):
        self.db, self.streak, self.on_event = db, {}, on_event
        self.open = {(s, k) for s, k in db.execute('SELECT scope,kind FROM alerts WHERE resolved IS NULL')}

    def observe(self, now, scope, kind, bad, detail, open_after, clear_after):
        key = (scope, kind)
        bad_run, good_run = self.streak.get(key, (0, 0))
        bad_run, good_run = (bad_run + 1, 0) if bad else (0, good_run + 1)
        self.streak[key] = (bad_run, good_run)
        if bad and key not in self.open and bad_run >= open_after:
            self.db.execute('INSERT INTO alerts(scope,kind,opened,updated,detail) VALUES(?,?,?,?,?)', (scope, kind, now, now, detail))
            self.open.add(key)
            if self.on_event:
                self.on_event('opened', now, scope, kind, detail)
        elif bad and key in self.open:
            self.db.execute('UPDATE alerts SET updated=?,detail=? WHERE scope=? AND kind=? AND resolved IS NULL', (now, detail, scope, kind))
        elif not bad and key in self.open and good_run >= clear_after:
            self.close(now, scope, kind, 'Kembali normal.')

    def close(self, now, scope, kind, note):
        row = self.db.execute('SELECT detail FROM alerts WHERE scope=? AND kind=? AND resolved IS NULL',
                              (scope, kind)).fetchone()
        prior = row[0] if row else ''
        self.db.execute('UPDATE alerts SET resolved=?,updated=?,detail=detail||?||? WHERE scope=? AND kind=? AND resolved IS NULL',
                        (now, now, ' ', note, scope, kind))
        self.open.discard((scope, kind))
        self.streak.pop((scope, kind), None)
        if self.on_event:
            self.on_event('resolved', now, scope, kind, (str(prior) + ' ' + note).strip())

    def release(self, now, scope, kind, note):
        """The condition no longer applies (site stopped, not ready): no alert, no streak."""
        self.streak.pop((scope, kind), None)
        if (scope, kind) in self.open:
            self.close(now, scope, kind, note)


def certificate_days(site, now):
    """Days until the site certificate expires; None when no certificate is installed or it is unreadable."""
    try:
        site_id = site['id']
        if type(site_id) is not int or not 0 < site_id < 10**12:
            return None
        path = Path('/etc/hera/tls') / f'hp_panel_{site_id}' / 'fullchain.pem'
        if not path.is_file():
            return None
        info = ssl._ssl._test_decode_cert(str(path))
        expiry = ssl.cert_time_to_seconds(info['notAfter'])
        return round((expiry - now) / 86400, 1)
    except (OSError, ValueError, KeyError, AttributeError, ssl.SSLError):
        return None


class Monitor:
    def __init__(self, db, host, panel_db, budget=BUDGET, check=fetch, backup_status=BACKUP_STATUS,
                 notify_config=None, log_summary=None):
        self.db, self.host, self.panel_db, self.budget, self.check = db, host, panel_db, budget, check
        self.backup_status = backup_status
        self.log_summary = log_summary or sitelogs.summary
        self.notifier = Notifier(db, notify_config)
        self.sampler, self.alerts = Sampler(host), Alerts(db, on_event=self.notifier.record)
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
                try:
                    summary = self.log_summary(f"hp_panel_{site['id']}")
                except (OSError, ValueError, KeyError):
                    summary = None
                if isinstance(summary, dict):
                    for metric in ('requests', 'bytes', 'errors'):
                        value = summary.get(metric)
                        if isinstance(value, (int, float)):
                            found.append((scope, 'log_' + metric, float(value)))
                days = certificate_days(site, now)
                if days is not None:
                    found.append((scope, 'cert_days_left', days))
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

    def backup_metrics(self, now):
        path = Path(self.backup_status)
        try:
            info = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(info, dict):
                return [('server', 'backup_ok', 0.0)]
        except (OSError, ValueError, json.JSONDecodeError):
            return [('server', 'backup_ok', 0.0)]
        out = [('server', 'backup_ok', 1.0 if info.get('ok') is True else 0.0)]
        last = info.get('last_success')
        if type(last) is int and last > 0:
            out.append(('server', 'backup_age_seconds', float(max(0, now - last))))
        return out

    def tick(self, now):
        samples = self.sampler.server(now) + self.backup_metrics(now)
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
        self.notifier.deliver(now)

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


def notify_test():
    """Send a test alert through the configured channels and print a secret-free JSON result."""
    store = connect(':memory:')
    notifier = Notifier(store, NOTIFY_CONFIG)
    cfg = notifier.config()
    if not cfg or not cfg['channels']:
        print(json.dumps({'ok': False, 'error': 'Notifikasi belum dikonfigurasi atau dinonaktifkan.'}, ensure_ascii=False))
        return 1
    now = int(time.time())
    notifier.record('opened', now, 'server', 'test', 'Pesan uji notifikasi HeraPanel.')
    notifier.deliver(now)
    rows = store.execute(
        'SELECT channel,sent,error FROM notification_deliveries ORDER BY channel').fetchall()
    channels = [{'channel': channel, 'ok': sent == 1, 'error': error}
                for channel, sent, error in rows]
    ok = bool(channels) and all(item['ok'] for item in channels)
    print(json.dumps({'ok': ok, 'channels': channels}, ensure_ascii=False))
    return 0 if ok else 1


def main():
    if sys.argv[1:] == ['--notify-test']:
        sys.exit(notify_test())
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
