"""Socket broker for the tenant-scoped internal mail pilot."""
from email.message import EmailMessage
from email.utils import format_datetime
from contextlib import ExitStack
import hmac
import fcntl
import grp
import secrets
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import pwd
import re
import socketserver
import subprocess
import sys
import tempfile
import traceback
import threading
import time

CONFIG_LOCK = threading.Lock()
BACKUP_SLOTS = threading.BoundedSemaphore(2)

CONFIG = Path('/etc/hera-mail')
POSTFIX = CONFIG / 'postfix'
MAIL = Path('/var/lib/hera-mail/mail')
USERS = CONFIG / 'users'
ALIASES = POSTFIX / 'aliases'
DOMAINS_FILE = CONFIG / 'domains'
# Default for fresh pilots. A root-owned /etc/hera-mail/domains replaces it when present.
DOMAINS = ('aksara.mail.test', 'selaras.mail.test')
DOMAIN_PATTERN = r'(?=.{4,60}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+'
RESERVED_DOMAINS = ('mail.hera.test', 'localhost')
MAX_DOMAINS = 50
SOCKET = Path('/run/hera-mail-admin/control.sock')


def load_domains():
    global DOMAINS
    if DOMAINS_FILE.exists():
        DOMAINS = tuple(sorted({line.strip() for line in DOMAINS_FILE.read_text().splitlines() if line.strip()}))
    return DOMAINS


def run(*args, **options):
    return subprocess.run(args, check=True, timeout=8, stdout=subprocess.PIPE, **options).stdout


def require(condition, message):
    if not condition:
        raise ValueError(message)


def address(value):
    require(isinstance(value, str) and len(value) <= 80, 'Alamat email tidak valid.')
    value = value.strip().lower()
    local, _, domain = value.partition('@')
    require(domain in DOMAINS and re.fullmatch(r'[a-z0-9]+(?:[._-][a-z0-9]+)*', local),
            'Gunakan alamat pada domain email internal.')
    return value


def write(path, data, mode, gid=0):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        name = Path(temp.name)
        os.fchown(temp.fileno(), 0, gid)
        os.fchmod(temp.fileno(), mode)
        temp.write(data.encode())
        temp.flush()
        os.fsync(temp.fileno())
    name.replace(path)


def current():
    mailboxes = {}
    for line in USERS.read_text().splitlines():
        row = line.split(':', 7)
        mailboxes[row[0]] = row
    aliases = dict(line.split() for line in ALIASES.read_text().splitlines()) if ALIASES.exists() else {}
    return mailboxes, aliases


def map_file(path, data):
    db = path.with_suffix('.db')
    if path.exists() and path.read_text() == data and db.exists():
        entries = run('postmap', '-c', POSTFIX, '-s', 'hash:' + str(path)).decode().splitlines()
        if sorted(line.split() for line in entries) == sorted(line.split() for line in data.splitlines()):
            return
    with tempfile.TemporaryDirectory(dir=POSTFIX) as tmp:
        candidate = Path(tmp) / path.name
        write(candidate, data, 0o644)
        run('postmap', '-c', POSTFIX, 'hash:' + str(candidate))
        candidate.replace(path)
        candidate.with_suffix('.db').replace(db)


def maps(mailboxes, aliases):
    map_file(POSTFIX / 'vdomains', ''.join(f'{domain} OK\n' for domain in sorted(DOMAINS)))
    map_file(POSTFIX / 'local-senders', ''.join(
        f'{domain} REJECT Gunakan submission terautentikasi untuk alamat internal\n' for domain in sorted(DOMAINS)))
    map_file(POSTFIX / 'mailboxes', ''.join(f'{key} {key}\n' for key in sorted(mailboxes)))
    map_file(ALIASES, ''.join(f'{key} {value}\n' for key, value in sorted(aliases.items())))


def quota(row):
    limit = re.search(r'(?:^|\s)userdb_quota_rule=\*:storage=(\d+)M(?:\s|$)', row[7])
    return int(limit[1]) if limit else 100


def policy(domain):
    path = CONFIG / ('schedule-' + domain + '.json')
    if path.exists():
        return json.loads(path.read_text())
    return dict(domain=domain, enabled=False, time='02:00', keep=7, mailbox='')


def status(domain):
    path = CONFIG / ('last-' + domain + '.json')
    return json.loads(path.read_text()) if path.exists() else None


def save_policy(data, domains, actor):
    domain = data.get('domain')
    require(domain in domains, 'Akses tidak diizinkan.')
    enabled, at, keep, box = (data.get(k) for k in ('enabled', 'time', 'keep', 'mailbox'))
    require(type(enabled) is bool and type(keep) is int and 1 <= keep <= 90,
            'Retensi harus 1 sampai 90 snapshot.')
    require(isinstance(at, str) and re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', at),
            'Jam UTC tidak valid.')
    require(isinstance(box, str) and (not box or
            (box.endswith('@' + domain) and box in current()[0])), 'Mailbox tidak tersedia.')
    settings = dict(domain=domain, enabled=enabled, time=at, keep=keep, mailbox=box)
    write(CONFIG / ('schedule-' + domain + '.json'), json.dumps(settings), 0o600)
    print(f'Mail actor={actor} schedule={domain} enabled={enabled} keep={keep}', flush=True)


def offsite(domain):
    path = CONFIG / ('offsite-' + domain + '.json')
    return json.loads(path.read_text()) if path.exists() else dict(enabled=False)


def destination(data):
    domain = data.get('domain')
    require(domain in DOMAINS and type(data.get('enabled')) is bool, 'Domain atau status tidak valid.')
    config = offsite(domain)
    if data['enabled']:
        endpoint, bucket, region = (data.get(k, '') for k in ('endpoint', 'bucket', 'region'))
        require(all(isinstance(v, str) for v in (endpoint, bucket, region)), 'Tujuan tidak valid.')
        require(re.fullmatch(r'(?:https://[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}|http://127\.0\.0\.1)(?::[1-9][0-9]{0,4})?', endpoint),
                'Gunakan endpoint HTTPS tanpa path atau HTTP 127.0.0.1 untuk lab.')
        require(re.fullmatch(r'[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]', bucket) and '..' not in bucket
                and re.fullmatch('[a-z0-9-]{1,63}', region), 'Bucket atau region tidak valid.')
        access, secret = data.get('access'), data.get('secret')
        if not access and not secret and endpoint == config.get('endpoint'):
            access, secret = config['access'], config['secret']
        require(all(isinstance(v, str) and re.fullmatch('[!-~]{1,512}', v) for v in (access, secret)),
                'Masukkan kedua kredensial S3 saat mengubah endpoint.')
        config = dict(endpoint=endpoint, bucket=bucket, region=region, access=access, secret=secret)
    config['enabled'] = data['enabled']
    return config


def check_s3(config, domain, exercise=False):
    import boto3
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError, ClientError, SSLError
    try:
        client = boto3.session.Session().client(
            's3', endpoint_url=config['endpoint'], region_name=config['region'],
            aws_access_key_id=config['access'], aws_secret_access_key=config['secret'],
            config=Config(signature_version='s3v4', s3={'addressing_style': 'path'},
                          connect_timeout=3, read_timeout=4, retries={'max_attempts': 0}))
        prefix = 'hera-mail/' + domain + '/'
        bucket = config['bucket']
        client.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=1)
        if exercise:
            obj = dict(Bucket=bucket, Key=prefix + '.probe-' + secrets.token_hex(16))
            payload = secrets.token_bytes(32)
            client.put_object(**obj, Body=payload)
            try:
                stream = client.get_object(**obj)['Body']
                try:
                    require(stream.read(33) == payload, 'Isi objek uji S3 tidak sesuai.')
                finally:
                    stream.close()
            finally:
                client.delete_object(**obj)
    except ClientError as exc:
        code = exc.response['ResponseMetadata']['HTTPStatusCode']
        if code in (401, 403):
            raise ValueError('Akses S3 ditolak. Periksa kredensial dan izin bucket.') from None
        if code == 404:
            raise ValueError('Bucket atau objek uji S3 tidak ditemukan.') from None
        raise ValueError('Permintaan S3 gagal. Periksa bucket dan region.') from None
    except SSLError:
        raise ValueError('Sertifikat TLS endpoint S3 tidak valid.') from None
    except (BotoCoreError, OSError):
        raise ValueError('Endpoint S3 tidak dapat dijangkau. Periksa alamat dan jaringan.') from None


def state_path(key):
    return CONFIG / ('s3-last-' + key + '.json')


def read_state(key):
    path = state_path(key)
    if not path.exists():
        return {}
    state = json.loads(path.read_text())
    if 'history' not in state:
        state = dict(history=[state])
    return state


def retry_policy(domain):
    path = CONFIG / ('retry-' + domain + '.json')
    return json.loads(path.read_text()) if path.exists() else dict(limit=10, initial=1, maximum=60)


def notice_retry(domain):
    path = CONFIG / ('delivery-retry-' + domain + '.json')
    return json.loads(path.read_text()) if path.exists() else dict(limit=10, initial=1, maximum=60)


def save_retry(data, domains):
    domain = data.get('domain')
    require(domain in domains, 'Akses tidak diizinkan.')
    limit, initial, maximum = (data.get(k) for k in ('limit', 'initial', 'maximum'))
    require(all(type(n) is int for n in (limit, initial, maximum))
            and 0 <= limit <= 30 and 1 <= initial <= maximum <= 1440,
            'Batas retry 0ÃƒÂ¢Ã¢â€šÂ¬Ã¢â‚¬Å“30. Jeda awal dan maksimum 1ÃƒÂ¢Ã¢â€šÂ¬Ã¢â‚¬Å“1440 menit, awal tidak boleh melebihi maksimum.')
    prefix = 'delivery-retry-' if data.get('action') == 'notice_retry_policy' else 'retry-'
    write(CONFIG / (prefix + domain + '.json'),
          json.dumps(dict(limit=limit, initial=initial, maximum=maximum)), 0o600)


def due_at(job, rules):
    if job['attempt'] > rules['limit']:
        return None
    interval = min(rules['maximum'], rules['initial'] * 2 ** min(job['attempt'] - 1, 11))
    if 'failedAt' not in job:
        return datetime.fromisoformat(job['nextRetry'])
    return datetime.fromisoformat(job['failedAt']) + timedelta(minutes=interval)


def backup_status(domains):
    rows = []
    for key in current()[0]:
        if key.split('@')[1] not in domains:
            continue
        state = read_state(key)
        if not state:
            continue
        row = dict(address=key, **state['history'][0])
        domain = key.split('@')[1]
        settings = policy(domain)
        rules = retry_policy(domain)
        row['jobs'] = []
        for kind, job in state.get('pending', {}).items():
            paused = not offsite(domain)['enabled'] or (kind == 'automatic' and
                     (not settings['enabled'] or settings['mailbox'] not in ('', key)))
            due = due_at(job, rules)
            item = dict(kind=kind, token=job.get('failedAt') or job['nextRetry'],
                        attempt=job['attempt'], error=job['error'], paused=paused,
                        exhausted=due is None, limit=rules['limit'])
            if due and not paused:
                item['nextRetry'] = due.isoformat()
            row['jobs'].append(item)
            row['pendingError'] = item['error']
        waiting = [item for item in row['jobs'] if 'nextRetry' in item]
        if waiting:
            first = min(waiting, key=lambda item: item['nextRetry'])
            row.update(nextRetry=first['nextRetry'], retryAttempt=first['attempt'])
        if row.get('cancelled') and not row['jobs']:
            row.pop('error', None)
        rows.append(row)
    return sorted(rows, key=lambda row: row['time'], reverse=True)


def notice_path(domain):
    return CONFIG / ('notice-' + domain + '.json')


def notice_recipient(domain):
    path = notice_path(domain)
    return json.loads(path.read_text())['recipient'] if path.exists() else ''


def validate_recipient(domain, value):
    require(isinstance(value, str) and value == value.strip(), 'Penerima tidak valid.')
    recipient = address(value)
    require(recipient.split('@')[1] == domain and recipient in current()[0],
            'Pilih mailbox terdaftar dalam domain yang sama.')
    return recipient


def queue_notice(state, kind, recovered=False):
    incidents = state.setdefault('incidents', {})
    if recovered:
        incident = incidents.pop(kind, None)
        if not incident:
            return
    else:
        if kind in incidents:
            return
        incident = incidents[kind] = secrets.token_hex(16)
    state.setdefault('outbox', []).append(dict(incident=incident, kind=kind,
        recovered=recovered, time=datetime.now(timezone.utc).isoformat()))


def deliver_notice(key, event):
    key = address(key)
    domain = key.split('@')[1]
    recipient = validate_recipient(domain, event.get('recipient', key))
    phase = 'test' if event['kind'] == 'test' else ('recovered' if event['recovered'] else 'limit')
    ident = f"<s3-{event['incident']}-{phase}@hera.invalid>"
    dove = ('doveadm', '-c', CONFIG / 'dovecot.conf')
    if run(*dove, 'search', '-u', recipient, 'mailbox', 'INBOX', 'header', 'Message-ID', ident).strip():
        return
    note = EmailMessage()
    note['From'] = 'HeraPanel <notifikasi@hera.invalid>'
    note['To'] = recipient
    note['Date'] = format_datetime(datetime.fromisoformat(event['time']))
    note['Message-ID'] = ident
    note['Auto-Submitted'] = 'auto-generated'
    note['X-Hera-S3'] = phase
    label = 'harian' if event['kind'] == 'automatic' else 'manual'
    if phase == 'test':
        note['Subject'] = '[HeraPanel] Uji notifikasi backup S3'
        body = f'Email uji notifikasi backup S3 untuk domain {domain}. Pengujian ini tidak mengubah pengaturan atau menjalankan backup.'
    elif event['recovered']:
        note['Subject'] = '[HeraPanel] Backup S3 pulih'
        body = f'Backup S3 {label} untuk {key} berhasil kembali. Lihat riwayat backup di Email internal.'
    else:
        note['Subject'] = '[HeraPanel] Batas retry backup S3 tercapai'
        body = (f'Backup S3 {label} untuk {key} gagal dan batas retry otomatis sudah tercapai. '
                'Buka Email internal di HeraPanel untuk melihat status. Setelah masalah diperbaiki, pilih Retry sekarang.')
    note.set_content(body)
    run(*dove, 'save', '-u', recipient, '-m', 'INBOX', input=note.as_bytes())


NOTICE_CONTROLS = ('resend_notice', 'pause_notice', 'resume_notice', 'cancel_notice')


def notice_due(event, rules):
    if event.get('paused'):
        return None
    return due_at(dict(attempt=1 + event.get('retries', 0),
                       failedAt=event['lastAttempt']), rules)


def notice_history(key, state):
    rules = notice_retry(key.split('@')[1])
    pending = state.get('outbox', [])
    rows = []
    for event in list(reversed(pending[-25:])) + state.get('sent_notices', []):
        status = 'sent' if event.get('sentAt') else ('failed' if event.get('attempts') else 'pending')
        if event.get('cancelledAt'):
            status = 'cancelled'
        elif event.get('paused'):
            status = 'paused'
        row = dict(event, status=status)
        if status in ('failed', 'paused'):
            due = notice_due(event, rules)
            row.update(nextRetry=due.isoformat() if due else None, limit=rules['limit'])
        rows.append(row)
    return rows[:25]


def finish_notice(state, event, timestamp):
    state['outbox'].remove(event)
    event.pop('token', None)
    event.pop('paused', None)
    event[timestamp] = datetime.now(timezone.utc).isoformat()
    # Keep the existing on-disk history key for older installations.
    state['sent_notices'] = [event] + state.get('sent_notices', [])[:24]


def audit_policy(domain):
    path = CONFIG / ('audit-retention-' + domain + '.json')
    rules = json.loads(path.read_text()) if path.exists() else dict(limit=25)
    return rules['limit'], rules.get('days', 0)


def retained_audit(entries, rules, now, discarded=None):
    limit, days = rules
    cutoff = now - timedelta(days=days) if days else None
    kept = []
    for entry in entries:
        if cutoff and datetime.fromisoformat(entry['time']) <= cutoff:
            reason = 'age'
        elif len(kept) >= limit:
            reason = 'limit'
        else:
            kept.append(entry)
            continue
        if discarded is not None:
            discarded.append((entry, reason))
    return kept


def cleanup_policy(domain):
    path = CONFIG / ('cleanup-retention-' + domain + '.json')
    rules = json.loads(path.read_text()) if path.exists() else dict(limit=25)
    return rules['limit'], rules.get('days', 0)


def cleanup_keys(domain):
    for file in sorted(CONFIG.glob('s3-last-*@' + domain + '.json')):
        key = address(file.stem[len('s3-last-'):])
        require(key.split('@')[1] == domain, 'Akses tidak diizinkan.')
        yield key


def cleanup_limits(data, domains):
    domain, limit = data.get('domain'), data.get('limit')
    require(domain in domains, 'Akses tidak diizinkan.')
    require(type(limit) is int and 1 <= limit <= 100, 'Retensi pembersihan harus 1–100 catatan.')
    previous = cleanup_policy(domain)
    days = data.get('days', previous[1])
    require(type(days) is int and 0 <= days <= 365, 'Umur riwayat harus 0–365 hari.')
    return domain, previous, (limit, days)


def save_cleanup_limit(data, domains):
    domain, previous, (limit, days) = cleanup_limits(data, domains)
    strict = strict_limits(previous, (limit, days))
    path = CONFIG / ('cleanup-retention-' + domain + '.json')
    if strict != previous:
        require(data.get('confirm') is True, 'Konfirmasi penghapusan riwayat pembersihan diperlukan.')
        write(path, json.dumps(dict(limit=strict[0], days=strict[1])), 0o600)
    prune_cleanup_history(domain, datetime.now(timezone.utc))
    if strict != (limit, days):
        write(path, json.dumps(dict(limit=limit, days=days)), 0o600)
    return cleanup_history(domain, domains)


def prune_cleanup_history(domain, now):
    # Expiring cleanup logs must never generate another cleanup log.
    rules = cleanup_policy(domain)
    for key in cleanup_keys(domain):
        entries = read_state(key).get('cleanup_history', [])
        if retained_audit(entries, rules, now) == entries:
            continue
        with (CONFIG / ('s3-lock-' + key)).open('ab') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            state = read_state(key)
            entries = state.get('cleanup_history', [])
            kept = retained_audit(entries, cleanup_policy(domain), now)
            if kept != entries:
                state['cleanup_history'] = kept
                write(state_path(key), json.dumps(state), 0o600)


def commit_audit(key, state, kept, rules, source, actor=None):
    # One atomic replacement per mailbox keeps the counts and the deletion together.
    before = len(state['notice_audit'])
    removed = before - len(kept)
    if removed > 0:
        record = dict(time=datetime.now(timezone.utc).isoformat(), source=source, actor=actor,
                      before=before, removed=removed, remaining=len(kept), limit=rules[0], days=rules[1])
        history = [record] + state.get('cleanup_history', [])
        state['cleanup_history'] = retained_audit(history, cleanup_policy(key.split('@')[1]),
                                                  datetime.now(timezone.utc))
    state['notice_audit'] = kept
    write(state_path(key), json.dumps(state), 0o600)


def cleanup_history(domain, domains):
    require(domain in domains, 'Akses tidak diizinkan.')
    rows = []
    limit, days = cleanup_policy(domain)
    for key in cleanup_keys(domain):
        rows.extend(dict(entry, address=key) for entry in read_state(key).get('cleanup_history', []))
    rows.sort(key=lambda row: datetime.fromisoformat(row['time']), reverse=True)
    kept = retained_audit(rows, (limit, days), datetime.now(timezone.utc))
    return dict(cleanups=kept, cleanupLimit=limit, cleanupDays=days)


def clean_audit(domain, now, source='timer', actor=None):
    rules = audit_policy(domain)
    for file in CONFIG.glob('s3-last-*@' + domain + '.json'):
        key = address(file.stem[len('s3-last-'):])
        entries = read_state(key).get('notice_audit', [])
        if retained_audit(entries, rules, now) == entries:
            continue
        with (CONFIG / ('s3-lock-' + key)).open('ab') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            state = read_state(key)
            entries = state.get('notice_audit', [])
            active = audit_policy(domain)
            kept = retained_audit(entries, active, now)
            if kept != entries:
                commit_audit(key, state, kept, active, source, actor)


def audit_limits(data, domains):
    domain, limit = data.get('domain'), data.get('limit')
    require(domain in domains, 'Akses tidak diizinkan.')
    require(type(limit) is int and 1 <= limit <= 100, 'Retensi audit harus 1–100 aktivitas.')
    previous, old_days = audit_policy(domain)
    days = data.get('days', old_days)
    require(type(days) is int and 0 <= days <= 365, 'Umur audit harus 0–365 hari.')
    return domain, (previous, old_days), (limit, days)


def strict_limits(old, new):
    return min(old[0], new[0]), min(filter(None, (old[1], new[1])), default=0)


CLEANUP_SECRET = secrets.token_bytes(32)


def manual_audit_cleanup(data, actor, domains):
    history = data['action'] in ('preview_cleanup_history', 'clean_cleanup_history')
    field = 'cleanup_history' if history else 'notice_audit'
    limits = cleanup_limits if history else audit_limits
    domain, old, requested = limits(data, domains)
    rules = strict_limits(old, requested)
    execute = data['action'] in ('clean_audit', 'clean_cleanup_history')
    show_details = history and not execute
    page = data.get('page', 1) if show_details else 1
    require(type(page) is int and page >= 1, 'Halaman tidak valid.')
    page_size = 20
    offset = (page - 1) * page_size
    details = []
    matched = 0
    mailbox = data.get('mailbox', '')
    reason_filter = data.get('reason', '')
    filtered = history and execute and data.get('filtered') is True
    picking = 'picks' in data
    if picking:
        picks = data['picks']
        require(history and execute and 'filtered' not in data and isinstance(picks, list) and picks
                and all(type(n) is int and n > 0 for n in picks) and len(set(picks)) == len(picks),
                'Pilihan catatan tidak valid.')
        picks = set(picks)
    elif history and execute:
        require(filtered or (data.get('filtered', False) is False and 'mailbox' not in data and 'reason' not in data),
                'Cakupan pembersihan tidak valid.')
        require(not filtered or mailbox or reason_filter, 'Pilih filter pembersihan.')
    if history:
        require(isinstance(mailbox, str) and (not mailbox or address(mailbox).split('@')[1] == domain),
                'Mailbox tidak valid.')
        require(reason_filter in ('', 'age', 'limit'), 'Alasan tidak valid.')
    if execute:
        require(data.get('confirm') is True, 'Konfirmasi penghapusan diperlukan.')
    rows, changes = [], []
    signature = hmac.new(CLEANUP_SECRET, json.dumps([field, actor, domain, old, requested]).encode(), 'sha256')
    with ExitStack() as locks:
        now = datetime.now(timezone.utc)
        for key in cleanup_keys(domain):
            if execute:
                lock = locks.enter_context((CONFIG / ('s3-lock-' + key)).open('ab'))
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise ValueError('Mailbox sedang diproses. Ulangi pratinjau.')
            state = read_state(key)
            entries = state.get(field, [])
            if not entries:
                continue
            discarded = [] if history else None
            kept = retained_audit(entries, rules, now, discarded)
            count = len(entries) - len(kept)
            if history:
                # A count-based candidate can expire without changing the retained list.
                signature.update(json.dumps([r for _, r in discarded]).encode())
            first = matched + 1
            if (show_details or filtered or picking) and (not mailbox or key == mailbox):
                matches = [(e, r) for e, r in discarded if not reason_filter or reason_filter == r]
                matched += len(matches)
            else:
                matches = []
            if show_details:
                for entry, reason in matches[offset:offset + page_size - len(details)]:
                    record = {name: entry.get(name) for name in
                              ('time', 'source', 'actor', 'before', 'removed', 'remaining', 'limit', 'days')}
                    details.append(dict(record, address=key, reason=reason))
                offset = max(0, offset - len(matches))
            rows.append(dict(address=key, total=len(entries), remove=count, keep=len(kept)))
            signature.update(json.dumps([key, entries, kept], sort_keys=True).encode())
            if filtered or picking:
                # Preserve order and identical records outside the selected occurrences.
                selected = {id(entry) for n, (entry, _) in enumerate(matches, first)
                            if not picking or n in picks}
                if selected:
                    changes.append((key, state, [e for e in entries if id(e) not in selected]))
            elif count and execute:
                changes.append((key, state, kept))
        token = signature.hexdigest()
        remove = sum(row['remove'] for row in rows)
        selection_token = None
        pick_token = None
        if history and matched:
            # Positions refer to the entire filtered snapshot, independent of page.
            pick_signature = signature.copy()
            pick_signature.update(json.dumps(['picks', mailbox, reason_filter, matched]).encode())
            pick_token = pick_signature.hexdigest()
        if history and matched and (mailbox or reason_filter):
            signature.update(json.dumps(['filtered', mailbox, reason_filter, matched]).encode())
            selection_token = signature.hexdigest()
        if picking:
            require(max(picks) <= matched, 'Pilihan di luar pratinjau.')
            remove, token = len(picks), pick_token
        elif filtered:
            remove, token = matched, selection_token
        if execute or (show_details and (page > 1 or 'token' in data)):
            supplied = data.get('token')
            require(remove and isinstance(supplied, str) and supplied.isascii()
                    and hmac.compare_digest(supplied, token),
                    'Pratinjau berubah atau tidak valid. Buat pratinjau baru.')
        if execute:
            for key, state, kept in changes:
                if history:
                    state[field] = kept
                    write(state_path(key), json.dumps(state), 0o600)
                else:
                    commit_audit(key, state, kept, rules, 'manual', actor)
            print(f'Mail actor={actor} {data["action"]}={domain} removed={remove}', flush=True)
            return dict(removed=remove)
        preview = dict(rows=rows, remove=remove, token=token, limit=rules[0], days=rules[1])
        if show_details:
            pages = max(1, (matched + page_size - 1) // page_size)
            require(page <= pages, 'Halaman tidak valid.')
            preview.update(details=details, page=page, pages=pages, matched=matched,
                           first=(page - 1) * page_size + 1, pickToken=pick_token,
                           mailbox=mailbox, reason=reason_filter, selectionToken=selection_token)
        return dict(preview=preview)


def save_audit_retention(data, domains, actor=None):
    domain, (previous, old_days), (limit, days) = audit_limits(data, domains)
    path = CONFIG / ('audit-retention-' + domain + '.json')
    # Enforce both policies while cleaning so relaxing one bound never revives expired rows.
    strict = strict_limits((previous, old_days), (limit, days))
    if strict != (previous, old_days):
        require(data.get('confirm') is True, 'Konfirmasi penghapusan aktivitas lama.')
        write(path, json.dumps(dict(limit=strict[0], days=strict[1])), 0o600)
    clean_audit(domain, datetime.now(timezone.utc), 'policy', actor)
    if strict != (limit, days):
        write(path, json.dumps(dict(limit=limit, days=days)), 0o600)


def notice_response(key, state):
    entries = retained_audit(state.get('notice_audit', []), audit_policy(key.split('@')[1]),
                             datetime.now(timezone.utc))
    return dict(notices=notice_history(key, state), noticeAudit=entries)


def control_notice(key, token, action, actor):
    with (CONFIG / ('s3-lock-' + key)).open('ab') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = read_state(key)
        event = next((e for e in state.get('outbox', []) if e.get('token') == token), None)
        require(isinstance(token, str) and token and event and action in NOTICE_CONTROLS,
                'Status pengiriman berubah. Muat ulang riwayat.')
        if action == 'cancel_notice':
            finish_notice(state, event, 'cancelledAt')
            result = 'cancelled'
        else:
            require(bool(event.get('paused')) == (action == 'resume_notice'),
                    'Status pengiriman berubah. Muat ulang riwayat.')
            if action == 'resend_notice':
                result = attempt_notice(key, state, event)
            else:
                event['paused'] = action == 'pause_notice'
                event['token'] = secrets.token_hex(16)
                result = 'paused' if event['paused'] else 'resumed'
        # Persist the action and the consumed token together under the mailbox lock.
        entry = dict(time=datetime.now(timezone.utc).isoformat(), actor=actor,
                     action=action, result=result, recipient=event['recipient'],
                     incident=event['incident'], recovered=event['recovered'], kind=event['kind'])
        rules = audit_policy(key.split('@')[1])
        state['notice_audit'] = [entry] + state.get('notice_audit', [])
        kept = retained_audit(state['notice_audit'], rules, datetime.now(timezone.utc))
        commit_audit(key, state, kept, rules, 'rolling', actor)
        return notice_response(key, state)


def attempt_notice(key, state, event):
    event['attempts'] = event.get('attempts', 0) + 1
    event['lastAttempt'] = datetime.now(timezone.utc).isoformat()
    try:
        deliver_notice(key, event)
    except (OSError, subprocess.SubprocessError, ValueError):
        event['token'] = secrets.token_hex(16)
        print(f'Mail S3 notification deferred address={key}', flush=True)
        return 'failed'
    finish_notice(state, event, 'sentAt')
    return 'sent'


def flush_notices(key, state):
    # Caller holds the mailbox lock. Acknowledge each stable Message-ID separately.
    if not state.get('outbox'):
        return
    rules = notice_retry(key.split('@')[1])
    for event in state['outbox'][:]:
        if event.get('attempts'):
            due = notice_due(event, rules)
            if due is None or due > datetime.now(timezone.utc):
                continue
            event['retries'] = event.get('retries', 0) + 1
        attempt_notice(key, state, event)
        write(state_path(key), json.dumps(state), 0o600)


def save_offsite_state(key, state):
    # Persist the intended recipient with the event before the first delivery.
    for event in state.get('outbox', []):
        if 'recipient' not in event:
            event['recipient'] = notice_recipient(key.split('@')[1]) or key
    write(state_path(key), json.dumps(state), 0o600)
    flush_notices(key, state)


def run_offsite(key, day=None, keep=None, retry=False, control=None):
    # Serialize broker and timer state changes independently of Restic's lock.
    with (CONFIG / ('s3-lock-' + key)).open('ab') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = read_state(key)
        pending = state.setdefault('pending', {})
        domain = key.split('@')[1]
        kind = control.get('kind') if control else ('automatic' if day else 'manual')
        require(kind in ('manual', 'automatic'), 'Jenis retry tidak valid.')
        previous = pending.get(kind)
        if control:
            require(previous and control.get('token') == (previous.get('failedAt') or previous['nextRetry']),
                    'Antrean retry sudah berubah. Perbarui status.')
            if control['action'] == 'cancel_retry':
                if kind == 'automatic':
                    state['cancelledDay'] = previous['job']
                del pending[kind]
                state.get('incidents', {}).pop(kind, None)
                for entry in state['history']:
                    if entry['automatic'] == (kind == 'automatic'):
                        entry['cancelled'] = True
                        break
                write(state_path(key), json.dumps(state), 0o600)
                return
            if kind == 'automatic':
                settings = policy(domain)
                require(settings['enabled'] and settings['mailbox'] in ('', key), 'Jadwal dijeda.')
                day, keep = previous['job'], settings['keep']
        if retry and not previous:
            return
        if day and state.get('completed') == day:
            return
        if day and state.get('cancelledDay') == day:
            return False
        if day and previous and previous['job'] != day:
            previous = None
        rules = retry_policy(domain)
        if previous and not control and (retry or day):
            due = due_at(previous, rules)
            if not due and kind not in state.get('incidents', {}):
                queue_notice(state, kind)
                save_offsite_state(key, state)
            if not due or datetime.now(timezone.utc) < due:
                return False
        config = offsite(domain)
        require(config['enabled'], 'S3 belum aktif.')
        job = previous['job'] if previous and not day else day or secrets.token_hex(16)
        attempt = previous['attempt'] + 1 if previous else 1
        row = dict(automatic=bool(day), attempt=attempt)
        history = state.setdefault('history', [])
        command = ['/opt/hera/mailbox-backup.py']
        command += ['automatic', key, day, str(keep)] if day else ['backup', key, '--job', job]
        try:
            check_s3(config, domain)
            result = subprocess.run(command + ['--offsite'], timeout=1810, stdout=subprocess.PIPE,
                                    text=True, check=True)
            snapshot = result.stdout.strip()
            require(re.fullmatch('[0-9a-f]{64}', snapshot), 'ID snapshot S3 tidak valid.')
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            error = str(exc) if isinstance(exc, ValueError) else 'Backup S3 gagal. Periksa izin, repositori dan jurnal layanan.'
            now = datetime.now(timezone.utc)
            failed = dict(job=job, attempt=attempt, error=error, failedAt=now.isoformat())
            due = due_at(failed, rules)
            if due:
                failed['nextRetry'] = due.isoformat()
            else:
                queue_notice(state, kind)
            pending[kind] = failed
            row.update(error=error, time=now.isoformat(),
                       lastSuccess=history[0].get('lastSuccess') if history else None)
        else:
            pending.pop(kind, None)
            queue_notice(state, kind, recovered=True)
            if day:
                state['completed'] = day
            stamp = datetime.now(timezone.utc).isoformat()
            row.update(time=stamp, lastSuccess=stamp, snapshot=snapshot)
        state['history'] = [row] + history[:49]
        save_offsite_state(key, state)
        if 'error' in row:
            raise ValueError(row['error'])
        return result


def scheduled():
    load_domains()
    now = datetime.now(timezone.utc)
    day = now.date().isoformat()
    for domain in DOMAINS:
        clean_audit(domain, now)
        if cleanup_policy(domain)[1]:
            prune_cleanup_history(domain, now)
        settings = policy(domain)
        last = status(domain)
        enabled = offsite(domain)['enabled']
        for key in current()[0]:
            if not key.endswith('@' + domain):
                continue
            state = read_state(key)
            if state.get('outbox'):
                with (CONFIG / ('s3-lock-' + key)).open('ab') as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    flush_notices(key, read_state(key))
            if enabled:
                pending = state.get('pending', {})
                if ('automatic' in pending and settings['enabled']
                        and (not settings['mailbox'] or settings['mailbox'] == key)
                        and (now.strftime('%H:%M') < settings['time'] or
                             (last and last['day'] == day and not last['failed']))):
                    try:
                        run_offsite(key, pending['automatic']['job'], settings['keep'], retry=True)
                    except ValueError:
                        print(f'Mail automatic retry failed address={key}', flush=True)
                if 'manual' in pending:
                    try:
                        run_offsite(key, retry=True)
                    except ValueError:
                        print(f'Mail retry failed address={key}', flush=True)
        if not settings['enabled'] or now.strftime('%H:%M') < settings['time']:
            continue
        if last and last['day'] == day and not last['failed']:
            continue
        boxes = [key for key in current()[0] if key.endswith('@' + domain)
                 and (not settings['mailbox'] or settings['mailbox'] == key)]
        failed = 0
        for key in boxes:
            if policy(domain) != settings:
                break
            try:
                state = read_state(key) if enabled else {}
                if state.get('completed') == day:
                    continue
                if state.get('cancelledDay') == day:
                    failed += 1
                    continue
                pending = state.get('pending', {}).get('automatic')
                if not pending or pending['job'] != day:
                    subprocess.run(['/opt/hera/mailbox-backup.py', 'automatic', key, day,
                                    str(settings['keep'])], check=True)
                if enabled and run_offsite(key, day, settings['keep']) is False:
                    failed += 1
            except (OSError, subprocess.CalledProcessError, ValueError):
                traceback.print_exc()
                failed += 1
        else:
            result = dict(day=day, time=datetime.now(timezone.utc).isoformat(),
                          total=len(boxes), failed=failed)
            write(CONFIG / ('last-' + domain + '.json'), json.dumps(result), 0o600)
            print(f'Mail schedule={domain} total={len(boxes)} failed={failed}', flush=True)


def listing(mailboxes, aliases, domains):
    used = {}
    try:
        rows = run('doveadm', '-c', CONFIG/'dovecot.conf', '-f', 'tab', 'quota', 'get', '-A')
        for line in rows.decode().splitlines()[1:]:
            user, _, kind, value, _, _ = line.split(chr(9))
            if kind == 'STORAGE':
                used[user] = int(value)
    except (subprocess.SubprocessError, ValueError):
        traceback.print_exc()
    suffixes = tuple('@' + domain for domain in domains)
    destinations = []
    for domain in domains:
        config = offsite(domain)
        item = dict(domain=domain, enabled=config['enabled'])
        if domains == DOMAINS:
            item.update({k: config.get(k, '') for k in ('endpoint', 'bucket', 'region')})
        destinations.append(item)
    return dict(domains=domains, antispam=antispam_read(), offsite=destinations, backups=backup_status(domains), schedules=[dict(**policy(d), last=status(d), retry=retry_policy(d), noticeRetry=notice_retry(d), auditRetention=limit, auditDays=days, recipient=notice_recipient(d)) for d in domains for limit, days in [audit_policy(d)]],
                mailboxes=[dict(address=k, quota=quota(row), usedKiB=used.get(k))
                           for k, row in sorted(mailboxes.items()) if k.endswith(suffixes)],
                aliases=[dict(address=k, target=v) for k, v in sorted(aliases.items())
                         if k.endswith(suffixes) and v.endswith(suffixes)])


def prepare_mailbox(data, key, mailboxes, aliases):
    require(key not in aliases, 'Alamat sudah digunakan sebagai alias.')
    require(key in mailboxes or len(mailboxes) < 100, 'Batas mailbox pilot tercapai.')
    limit, password = data.get('quota'), data.get('password')
    require(type(limit) is int and 1 <= limit <= 1024, 'Kuota harus 1ÃƒÂ¢Ã¢â€šÂ¬Ã¢â‚¬Å“1.024 MiB.')
    require((password is None and key in mailboxes) or
            (isinstance(password, str) and 12 <= len(password.encode()) <= 128
             and not any(ord(char) < 32 or ord(char) == 127 for char in password)),
            'Kata sandi wajib 12ÃƒÂ¢Ã¢â€šÂ¬Ã¢â‚¬Å“128 byte untuk mailbox baru atau penggantian sandi.')
    mail = pwd.getpwnam('hera-mail')
    local, domain = key.split('@')
    root = MAIL / domain
    home = root / local
    for path in (root, home):
        path.mkdir(mode=0o700, exist_ok=True)
        require(not path.is_symlink(), 'Folder mailbox tidak valid.')
        os.chown(path, mail.pw_uid, mail.pw_gid)
    if password is not None:
        digest = '{SHA512-CRYPT}' + run('openssl', 'passwd', '-6', '-stdin',
                                       input=password.encode() + b'\n').decode().strip()
    else:
        digest = mailboxes[key][1]
    return [key, digest, str(mail.pw_uid), str(mail.pw_gid), '', str(home), '',
            f'userdb_quota_rule=*:storage={limit}M']


def save_users(mailboxes):
    write(USERS, ''.join(':'.join(row) + '\n' for _, row in sorted(mailboxes.items())),
          0o640, grp.getgrnam('dovecot').gr_gid)


def change_domain(action, domain, actor):
    global DOMAINS
    require(isinstance(domain, str), 'Nama domain tidak valid.')
    domain = domain.strip().lower()
    require(re.fullmatch(DOMAIN_PATTERN, domain) and not domain.rsplit('.', 1)[1].isdigit()
            and domain not in RESERVED_DOMAINS, 'Nama domain tidak valid.')
    previous = load_domains()
    mailboxes, aliases = current()
    if action == 'add_domain':
        if domain in previous:
            return listing(mailboxes, aliases, DOMAINS)
        require(len(previous) < MAX_DOMAINS, f'Batas {MAX_DOMAINS} domain email tercapai.')
        updated = tuple(sorted((*previous, domain)))
    else:
        if domain not in previous:
            return listing(mailboxes, aliases, DOMAINS)
        suffix = '@' + domain
        require(not any(key.endswith(suffix) for key in (*mailboxes, *aliases, *aliases.values())),
                'Hapus semua mailbox dan alias domain ini terlebih dahulu.')
        updated = tuple(item for item in previous if item != domain)
    write(DOMAINS_FILE, ''.join(item + '\n' for item in updated), 0o640)
    DOMAINS = updated
    try:
        maps(mailboxes, aliases)
        run('postfix', '-c', POSTFIX, 'reload')
    except Exception:
        write(DOMAINS_FILE, ''.join(item + '\n' for item in previous), 0o640)
        DOMAINS = previous
        maps(mailboxes, aliases)
        raise
    print(f'Mail actor={actor} action={action} domain={domain}', flush=True)
    return listing(mailboxes, aliases, DOMAINS)


SIEVE_SCRIPT = 'hera-panel'
SIEVE_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')
SIEVE_FOLDER = re.compile(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,63}')


def sieve_quote(value):
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'


def sieve_multiline(value):
    lines = value.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    return 'text:\n' + '\n'.join(('.' + line if line.startswith('.') else line) for line in lines) + '\n.\n'


def one_line(value, limit, label):
    require(isinstance(value, str) and len(value) <= limit
            and all(ord(char) >= 32 and ord(char) != 127 for char in value), label)
    return value


def validate_sieve_rules(value):
    require(isinstance(value, list) and len(value) <= 20, 'Maksimal 20 aturan filter per mailbox.')
    rules = []
    for item in value:
        require(isinstance(item, dict) and set(item) == {'field', 'op', 'value', 'action', 'target'},
                'Aturan filter tidak valid.')
        field, op, text, action, target = (item['field'], item['op'], item['value'], item['action'], item['target'])
        require(field in ('from', 'to', 'subject'), 'Header filter harus from, to atau subject.')
        require(op in ('contains', 'is'), 'Operator filter harus contains atau is.')
        one_line(text, 120, 'Nilai filter maksimal 120 karakter tanpa karakter kontrol.')
        require(text.strip() != '', 'Nilai filter tidak boleh kosong.')
        require(action in ('folder', 'discard'), 'Tindakan filter tidak valid.')
        if action == 'discard':
            require(target in ('', None), 'Tujuan filter harus kosong untuk tindakan buang.')
            target = ''
        else:
            require(isinstance(target, str) and SIEVE_FOLDER.fullmatch(target) is not None
                    and '..' not in target and all(part not in ('', '.', '..') for part in target.split('/')),
                    'Nama folder filter tidak valid.')
        rules.append(dict(field=field, op=op, value=text, action=action, target=target))
    return rules


def validate_vacation(value):
    require(isinstance(value, dict) and set(value) == {'enabled', 'subject', 'message', 'days'},
            'Pengaturan balasan otomatis tidak valid.')
    enabled, subject, message, days = value['enabled'], value['subject'], value['message'], value['days']
    require(type(enabled) is bool, 'Status balasan otomatis tidak valid.')
    one_line(subject, 120, 'Subjek balasan otomatis maksimal 120 karakter satu baris.')
    require(isinstance(message, str) and all(char in '\n\r\t' or (ord(char) >= 32 and ord(char) != 127)
                                             for char in message), 'Pesan balasan otomatis tidak valid.')
    message = message.replace('\r\n', '\n').replace('\r', '\n')
    require(len(message) <= 1000, 'Pesan balasan otomatis maksimal 1000 karakter.')
    require(type(days) is int and 1 <= days <= 30, 'Hari balasan otomatis harus 1 sampai 30.')
    if enabled:
        require(subject.strip() != '', 'Subjek balasan otomatis wajib diisi.')
        require(message.strip() != '', 'Pesan balasan otomatis wajib diisi.')
    return dict(enabled=enabled, subject=subject, message=message, days=days)


def sieve_antispam_defaults():
    return dict(enabled=False, action='junk', whitelist=[], blacklist=[])


def validate_sieve_antispam(value):
    require(isinstance(value, dict) and set(value) == {'enabled', 'action', 'whitelist', 'blacklist'},
            'Pengaturan antispam mailbox tidak valid.')
    require(type(value['enabled']) is bool, 'Pengaturan antispam mailbox tidak valid.')
    require(value['action'] in ('junk', 'discard'), 'Tindakan spam mailbox harus junk atau discard.')
    whitelist = antispam_list(value['whitelist'], 'daftar putih')
    blacklist = antispam_list(value['blacklist'], 'daftar hitam')
    require(not (set(whitelist) & set(blacklist)), 'Alamat tidak boleh ada di daftar putih dan hitam sekaligus.')
    return dict(enabled=value['enabled'], action=value['action'], whitelist=whitelist, blacklist=blacklist)


def sieve_addresses(entries):
    tests = []
    for entry in entries:
        if entry.startswith('*@'):
            tests.append(f'address :domain :is "from" {sieve_quote(entry[2:])}')
        else:
            tests.append(f'address :is "from" {sieve_quote(entry)}')
    return tests


def sieve_spam_block(antispam):
    if not antispam['enabled']:
        return ''
    action = 'fileinto "Junk"; stop;' if antispam['action'] == 'junk' else 'discard; stop;'
    block = ''
    whitelist = sieve_addresses(antispam['whitelist'])
    if whitelist:
        block += ('if allof(header :is "X-Spam-Flag" "YES", not anyof(' + ', '.join(whitelist)
                  + ')) {\n  ' + action + '\n}\n')
    else:
        block += 'if header :is "X-Spam-Flag" "YES" {\n  ' + action + '\n}\n'
    blacklist = sieve_addresses(antispam['blacklist'])
    if blacklist:
        block += 'if anyof(' + ', '.join(blacklist) + ') {\n  ' + action + '\n}\n'
    return block


def sieve_script(rules, vacation, antispam=None):
    antispam = validate_sieve_antispam(antispam) if antispam is not None else sieve_antispam_defaults()
    extensions = []
    if any(rule['action'] == 'folder' for rule in rules) or (antispam['enabled'] and antispam['action'] == 'junk'):
        extensions.append('fileinto')
    if vacation['enabled']:
        extensions.append('vacation')
    script = ('require [' + ', '.join(sieve_quote(name) for name in extensions) + '];\n') if extensions else ''
    script += sieve_spam_block(antispam)
    for rule in rules:
        condition = f"header :{rule['op']} {sieve_quote(rule['field'])} {sieve_quote(rule['value'])}"
        if rule['action'] == 'folder':
            action = f"fileinto {sieve_quote(rule['target'])}; stop;"
        else:
            action = 'discard; stop;'
        script += f'if {condition} {{\n  {action}\n}}\n'
    if vacation['enabled']:
        script += (f"vacation :days {vacation['days']} :subject {sieve_quote(vacation['subject'])} "
                   + sieve_multiline(vacation['message']) + ';\n')
    return script


def sieve_state_path(key):
    return CONFIG / ('sieve-' + key + '.json')


def sieve_defaults():
    return dict(enabled=False, subject='', message='', days=7)


def sieve_read(key):
    path = sieve_state_path(key)
    if not path.exists():
        return dict(rules=[], vacation=sieve_defaults(), previous='', antispam=sieve_antispam_defaults())
    state = json.loads(path.read_text())
    require(isinstance(state, dict) and set(state) <= {'rules', 'vacation', 'previous', 'antispam'}, 'Berkas filter tidak valid.')
    previous = state.get('previous', '')
    require(isinstance(previous, str) and (previous == '' or SIEVE_NAME.fullmatch(previous) is not None),
            'Berkas filter tidak valid.')
    return dict(rules=validate_sieve_rules(state.get('rules', [])),
                vacation=validate_vacation(state.get('vacation', sieve_defaults())), previous=previous,
                antispam=validate_sieve_antispam(state.get('antispam', sieve_antispam_defaults())))


def sieve_list(key):
    raw = run('doveadm', '-c', str(CONFIG / 'dovecot.conf'), 'sieve', 'list', '-u', key).decode()
    scripts, active = [], ''
    for line in raw.splitlines():
        parts = line.split()
        require(len(parts) in (1, 2) and SIEVE_NAME.fullmatch(parts[0]) is not None
                and (len(parts) == 1 or parts[1] == 'ACTIVE'), 'Daftar script Sieve tidak valid.')
        scripts.append(parts[0])
        if len(parts) == 2:
            active = parts[0]
    return scripts, active


def sieve_info(key):
    state = sieve_read(key)
    scripts, active = sieve_list(key)
    return dict(rules=state['rules'], vacation=state['vacation'], antispam=state['antispam'],
                active=active, script_active=active == SIEVE_SCRIPT,
                previous=state['previous'] if active == SIEVE_SCRIPT else '', scripts=scripts)


def sieve_ensure_junk(key):
    folders = run('doveadm', '-c', str(CONFIG / 'dovecot.conf'), 'mailbox', 'list', '-u', key).decode().splitlines()
    if 'Junk' not in folders:
        run('doveadm', '-c', str(CONFIG / 'dovecot.conf'), 'mailbox', 'create', '-u', key, 'Junk')


def sieve_save(data, actor, key):
    require(set(data) <= {'action', 'address', 'rules', 'vacation', 'antispam'} and 'rules' in data and 'vacation' in data,
            'Permintaan filter tidak valid.')
    rules = validate_sieve_rules(data['rules'])
    vacation = validate_vacation(data['vacation'])
    state = sieve_read(key)
    antispam = validate_sieve_antispam(data['antispam']) if 'antispam' in data else state['antispam']
    if antispam['enabled'] and antispam['action'] == 'junk':
        sieve_ensure_junk(key)
    script = sieve_script(rules, vacation, antispam)
    scripts, active = sieve_list(key)
    path = sieve_state_path(key)
    if script:
        with tempfile.TemporaryDirectory(dir=CONFIG, prefix='sieve-') as temporary:
            candidate = Path(temporary) / 'candidate.sieve'
            candidate.write_text(script, encoding='utf-8')
            run('sievec', str(candidate))
        run('doveadm', '-c', str(CONFIG / 'dovecot.conf'), 'sieve', 'put', '-u', key, SIEVE_SCRIPT,
            input=script.encode())
        previous = state['previous'] if active == SIEVE_SCRIPT else (active if SIEVE_NAME.fullmatch(active) else '')
        write(path, json.dumps(dict(rules=rules, vacation=vacation, previous=previous, antispam=antispam)), 0o600)
        if active != SIEVE_SCRIPT:
            run('doveadm', '-c', str(CONFIG / 'dovecot.conf'), 'sieve', 'activate', '-u', key, SIEVE_SCRIPT)
    else:
        if active == SIEVE_SCRIPT:
            run('doveadm', '-c', str(CONFIG / 'dovecot.conf'), 'sieve', 'deactivate', '-u', key)
            if state['previous'] and state['previous'] in scripts:
                try:
                    run('doveadm', '-c', str(CONFIG / 'dovecot.conf'), 'sieve', 'activate', '-u', key, state['previous'])
                except Exception:
                    traceback.print_exc()
        if SIEVE_SCRIPT in scripts:
            run('doveadm', '-c', str(CONFIG / 'dovecot.conf'), 'sieve', 'delete', '-u', key, SIEVE_SCRIPT)
        path.unlink(missing_ok=True)
    print(f'Mail actor={actor} action=sieve_save address={key}', flush=True)
    return sieve_info(key)


def sieve_change(data, actor, key):
    action = data.get('action')
    if action == 'sieve_get':
        return sieve_info(key)
    require(action == 'sieve_save', 'Tindakan filter tidak tersedia.')
    return sieve_save(data, actor, key)


ANTISPAM_STATE = CONFIG / 'antispam.json'
ANTISPAM_DIR = Path('/etc/spamassassin')
ANTISPAM_CF = ANTISPAM_DIR / 'zz-hera-antispam.cf'
ANTISPAM_BEGIN = '# hera-antispam-begin'
ANTISPAM_END = '# hera-antispam-end'
ANTISPAM_ADDRESS = re.compile(r'(?:\*|[a-z0-9][a-z0-9._%+-]{0,63})@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+')


def antispam_defaults():
    return dict(enabled=False, required_score=5, whitelist=[], blacklist=[], rewrite_subject=False)


def antispam_list(value, label):
    require(isinstance(value, list) and len(value) <= 50, f'Maksimal 50 alamat pada {label}.')
    out = []
    for item in value:
        require(isinstance(item, str) and 3 <= len(item.strip()) <= 254, 'Alamat daftar antispam tidak valid.')
        item = item.strip().lower()
        require(ANTISPAM_ADDRESS.fullmatch(item) is not None, 'Alamat daftar antispam tidak valid.')
        require(item not in out, 'Alamat duplikat pada daftar antispam.')
        out.append(item)
    return out


def validate_antispam(value):
    require(isinstance(value, dict) and set(value) == {'enabled', 'required_score', 'whitelist', 'blacklist', 'rewrite_subject'},
            'Pengaturan antispam tidak valid.')
    require(type(value['enabled']) is bool and type(value['rewrite_subject']) is bool, 'Pengaturan antispam tidak valid.')
    require(type(value['required_score']) is int and 1 <= value['required_score'] <= 20, 'Skor spam harus antara 1 dan 20.')
    whitelist = antispam_list(value['whitelist'], 'daftar putih')
    blacklist = antispam_list(value['blacklist'], 'daftar hitam')
    require(not (set(whitelist) & set(blacklist)), 'Alamat tidak boleh ada di daftar putih dan hitam sekaligus.')
    return dict(enabled=value['enabled'], required_score=value['required_score'], whitelist=whitelist,
                blacklist=blacklist, rewrite_subject=value['rewrite_subject'])


def antispam_available():
    return Path('/usr/sbin/spamd').is_file() and Path('/usr/sbin/spamass-milter').is_file()


def antispam_owner(info):
    return info.st_uid == 0


def antispam_read():
    path = ANTISPAM_STATE
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return antispam_defaults()
    except OSError:
        raise ValueError('Berkas pengaturan antispam tidak aman.') from None
    try:
        with os.fdopen(fd, 'r', encoding='utf-8') as source:
            info = os.fstat(source.fileno())
            require(info.st_mode & 0o170000 == 0o100000 and antispam_owner(info) and not info.st_mode & 0o077,
                    'Berkas pengaturan antispam tidak aman.')
            raw = source.read(65537)
        require(len(raw) <= 65536, 'Berkas pengaturan antispam terlalu besar.')
        return validate_antispam(json.loads(raw))
    except (ValueError, json.JSONDecodeError, UnicodeError):
        raise ValueError('Berkas pengaturan antispam tidak valid.') from None


def antispam_cf(config):
    lines = ['# Managed by HeraPanel; manual edits are overwritten.',
             f"required_score {config['required_score']}",
             'report_safe 0', 'use_bayes 0',
             'add_header spam Flag _YESNOCAPS_',
             'add_header all Status _YESNO_, score=_SCORE_ required=_REQD_ tests=_TESTS_']
    lines += [f'whitelist_from {item}' for item in config['whitelist']]
    lines += [f'blacklist_from {item}' for item in config['blacklist']]
    if config['rewrite_subject']:
        lines.append('rewrite_header Subject [SPAM]')
    return '\n'.join(lines) + '\n'


def antispam_postfix(text, enabled):
    lines, skipping = [], False
    for line in text.splitlines():
        if line.strip() == ANTISPAM_BEGIN:
            skipping = True
            continue
        if line.strip() == ANTISPAM_END:
            skipping = False
            continue
        if not skipping:
            lines.append(line)
    while lines and lines[-1] == '':
        lines.pop()
    if enabled:
        lines += [ANTISPAM_BEGIN,
                  'smtpd_milters = unix:/var/spool/postfix/spamass/spamass.sock',
                  'non_smtpd_milters = unix:/var/spool/postfix/spamass/spamass.sock',
                  'milter_default_action = accept', 'milter_protocol = 2', ANTISPAM_END]
    return '\n'.join(lines) + '\n'


def antispam_sync_files(config):
    require(isinstance(config, dict), 'Pengaturan antispam tidak valid.')
    config = validate_antispam(config)
    ANTISPAM_DIR.mkdir(mode=0o755, parents=True, exist_ok=True)
    write(ANTISPAM_CF, antispam_cf(config), 0o644)
    main = POSTFIX / 'main.cf'
    if main.is_file():
        old = main.read_text()
        updated = antispam_postfix(old, config['enabled'])
        if updated != old:
            write(main, updated, 0o644)


def antispam_save(data, actor):
    require(antispam_available(), 'Antispam belum dipasang di server.')
    payload = {key: value for key, value in data.items() if key != 'action'}
    config = validate_antispam(payload)
    main = POSTFIX / 'main.cf'
    require(main.is_file(), 'Konfigurasi Postfix tidak ditemukan.')
    old_main = main.read_text()
    old_cf = ANTISPAM_CF.read_text() if ANTISPAM_CF.is_file() else None
    old_state = ANTISPAM_STATE.read_text() if ANTISPAM_STATE.is_file() else None
    ANTISPAM_DIR.mkdir(mode=0o755, parents=True, exist_ok=True)
    write(ANTISPAM_CF, antispam_cf(config), 0o644)
    write(ANTISPAM_STATE, json.dumps(config, sort_keys=True), 0o600)
    new_main = antispam_postfix(old_main, config['enabled'])
    if new_main != old_main:
        write(main, new_main, 0o644)

    def restore():
        write(main, old_main, 0o644)
        if old_cf is None:
            ANTISPAM_CF.unlink(missing_ok=True)
        else:
            write(ANTISPAM_CF, old_cf, 0o644)
        if old_state is None:
            ANTISPAM_STATE.unlink(missing_ok=True)
        else:
            write(ANTISPAM_STATE, old_state, 0o600)

    try:
        run('postfix', '-c', POSTFIX, 'check')
        run('postfix', '-c', POSTFIX, 'reload')
        run('systemctl', 'restart', 'spamd.service')
    except Exception:
        traceback.print_exc()
        try:
            restore()
            run('postfix', '-c', POSTFIX, 'reload')
            run('systemctl', 'restart', 'spamd.service')
        except Exception:
            traceback.print_exc()
        raise ValueError('Layanan antispam gagal dimuat ulang.') from None
    print(f'Mail actor={actor} action=antispam_save enabled={config["enabled"]}', flush=True)
    return config


def apply(data, actor, scope):
    action = data.get('action')
    if action in ('add_domain', 'remove_domain'):
        require(scope == '*', 'Khusus admin.')
        with CONFIG_LOCK:
            return change_domain(action, data.get('domain'), actor)
    load_domains()
    require(scope == '*' or scope in DOMAINS, 'Akses tidak diizinkan.')
    if action == 'antispam_save':
        require(scope == '*', 'Khusus admin.')
        with CONFIG_LOCK:
            antispam_save(data, actor)
        return listing(*current(), DOMAINS)
    domains = DOMAINS if scope == '*' else (scope,)
    if action in ('cleanup_retention', 'audit_cleanup_history'):
        with CONFIG_LOCK:
            if action == 'cleanup_retention':
                return save_cleanup_limit(data, domains)
            return cleanup_history(data.get('domain'), domains)
    if action in ('preview_audit_cleanup', 'clean_audit', 'preview_cleanup_history', 'clean_cleanup_history'):
        with CONFIG_LOCK:
            return manual_audit_cleanup(data, actor, domains)
    if action in ('notice_recipient', 'test_notice'):
        domain = data.get('domain')
        require(domain in domains, 'Akses tidak diizinkan.')
        value = data.get('recipient')
        if action == 'test_notice':
            recipient = validate_recipient(domain, value)
            deliver_notice(recipient, dict(kind='test', incident=secrets.token_hex(16),
                           time=datetime.now(timezone.utc).isoformat(), recipient=recipient))
            print(f'Mail actor={actor} test_notice={domain}', flush=True)
            return dict(ok=True)
        with CONFIG_LOCK:
            recipient = '' if value == '' else validate_recipient(domain, value)
            write(notice_path(domain), json.dumps(dict(recipient=recipient)), 0o600)
            print(f'Mail actor={actor} notice_recipient={domain}', flush=True)
            return listing(*current(), domains)
    if action == 'mail_status':
        return dict(backups=backup_status(domains))
    if action == 'test_s3':
        require(scope == '*', 'Khusus admin.')
        config = destination(dict(data, enabled=True))
        require(BACKUP_SLOTS.acquire(blocking=False), 'Layanan backup sibuk.')
        try:
            check_s3(config, data['domain'], True)
        finally:
            BACKUP_SLOTS.release()
        return dict(ok=True)
    if action in ('list', 'schedule', 'offsite', 'retry_policy', 'notice_retry_policy', 'audit_retention'):
        with CONFIG_LOCK:
            if action == 'audit_retention':
                save_audit_retention(data, domains, actor)
            if action == 'offsite':
                require(scope == '*', 'Khusus admin.')
                config = destination(data)
                write(CONFIG / ('offsite-' + data['domain'] + '.json'), json.dumps(config), 0o600)
                print(f"Mail actor={actor} offsite={data['domain']} enabled={data['enabled']}", flush=True)
            if action in ('retry_policy', 'notice_retry_policy'):
                save_retry(data, domains)
            if action == 'schedule':
                save_policy(data, domains, actor)
            return listing(*current(), domains)
    key = address(data.get('address'))
    require(key.split('@')[1] in domains, 'Akses tidak diizinkan.')
    with CONFIG_LOCK:
        mailboxes, aliases = current()
        if action in ('sieve_get', 'sieve_save'):
            require(key in mailboxes, 'Mailbox tidak ditemukan.')
            info = sieve_change(data, actor, key)
            response = listing(mailboxes, aliases, domains)
            response['sieve'] = info
            return response
        if action == 'backup_history':
            require(key in mailboxes, 'Mailbox tidak ditemukan.')
            state = read_state(key)
            return dict(history=state.get('history', []), **notice_response(key, state))
        if action not in ('backup', 'snapshots', 'restore', 'retry_now', 'cancel_retry', *NOTICE_CONTROLS):
            return change(data, actor, domains, key, mailboxes, aliases)
        require(key in mailboxes, 'Mailbox tidak ditemukan.')
    command = ['/opt/hera/mailbox-backup.py', action, key]
    if action == 'restore':
        snapshot = data.get('snapshot')
        require(isinstance(snapshot, str) and re.fullmatch('[a-f0-9]{64}', snapshot),
                'ID snapshot tidak valid.')
        command.append(snapshot)
    if data.get('offsite') is True:
        require(offsite(key.split('@')[1])['enabled'], 'S3 belum aktif.')
        command.append('--offsite')
    require(BACKUP_SLOTS.acquire(blocking=False), 'Layanan backup sibuk. Coba lagi nanti.')
    try:
        if action in NOTICE_CONTROLS:
            return control_notice(key, data.get('token'), action, actor)
        if action in ('retry_now', 'cancel_retry'):
            result = run_offsite(key, control=data)
            if action == 'cancel_retry':
                print(f'Mail actor={actor} action={action} address={key}', flush=True)
                with CONFIG_LOCK:
                    return listing(*current(), domains)
        elif action == 'backup' and '--offsite' in command:
            result = run_offsite(key)
        else:
            result = subprocess.run(command, timeout=1810, stdout=subprocess.PIPE, text=True)
    finally:
        BACKUP_SLOTS.release()
    require(result.returncode == 0, 'Operasi gagal. Periksa snapshot dan folder pemulihan sebelum mencoba lagi.')
    print(f'Mail actor={actor} action={action} address={key}', flush=True)
    with CONFIG_LOCK:
        response = listing(*current(), domains)
    if action == 'snapshots':
        response['snapshots'] = json.loads(result.stdout)
    else:
        response['result'] = result.stdout.strip()
    return response


def change(data, actor, domains, key, mailboxes, aliases):
    action = data.get('action')
    if key in aliases:
        require(aliases[key].split('@')[1] in domains, 'Alias dikelola admin.')
    if action == 'mailbox':
        previous = dict(mailboxes)
        row = prepare_mailbox(data, key, mailboxes, aliases)
        mailboxes[key] = row
        save_users(mailboxes)
        try:
            # Dovecot caches passwd-file lookups within the same second.
            for _ in range(12):
                try:
                    info = run('doveadm', '-c', CONFIG/'dovecot.conf', 'user', key)
                    if f'storage={quota(row)}M'.encode() in info:
                        break
                except subprocess.CalledProcessError:
                    pass
                time.sleep(0.15)
            else:
                raise ValueError("Dovecot belum membaca perubahan mailbox. Coba lagi.")
            if key not in previous:
                maps(mailboxes, aliases)
                run('postfix', '-c', POSTFIX, 'reload')
            else:
                try:
                    run('doveadm', '-c', CONFIG/'dovecot.conf', 'kick', key)
                except subprocess.CalledProcessError as exc:
                    if exc.returncode != 68 or exc.stdout.strip() != b'no users kicked':
                        raise
        except Exception:
            save_users(previous)
            maps(previous, aliases)
            raise
    elif action in ('alias', 'remove_alias'):
        previous = dict(aliases)
        if action == 'alias':
            target = address(data.get('target'))
            require(target.split('@')[1] in domains, 'Akses tidak diizinkan.')
            require(target in mailboxes and key not in mailboxes, 'Pilih mailbox tujuan dan alamat alias yang bebas.')
            require(key in aliases or len(aliases) < 200, 'Batas alias pilot tercapai.')
            aliases[key] = target
        else:
            require(key in aliases, 'Alias tidak ditemukan.')
            del aliases[key]
        try:
            maps(mailboxes, aliases)
            run('postfix', '-c', POSTFIX, 'reload')
        except Exception:
            maps(mailboxes, previous)
            raise
    else:
        raise ValueError('Tindakan email tidak tersedia.')
    print(f'Mail admin actor={actor} action={action} address={key}', flush=True)
    return listing(mailboxes, aliases, domains)


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(3)
        try:
            envelope = json.loads(self.rfile.readline(8192))
            actor = envelope['actor']
            require(type(actor) is int and actor > 0 and isinstance(envelope['request'], dict),
                    'Permintaan tidak valid.')
            result = apply(envelope['request'], actor, envelope['scope'])
        except (ValueError, KeyError) as exc:
            result = {'error': str(exc)}
        except Exception:
            traceback.print_exc()
            result = {'error': 'Perubahan email gagal. Periksa jurnal hera-mail-admin.'}
        self.wfile.write(json.dumps(result).encode() + b'\n')


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


if __name__ == '__main__':
    os.umask(0o077)
    if sys.argv[1:] == ['--scheduled']:
        scheduled()
        raise SystemExit(0)
    load_domains()
    maps(*current())
    if sys.argv[1:] == ['--sync']:
        try:
            antispam_sync_files(antispam_read())
        except (OSError, ValueError):
            traceback.print_exc()
        raise SystemExit(0)
    SOCKET.unlink(missing_ok=True)
    with Server(str(SOCKET), Handler) as server:
        os.chown(SOCKET, 0, grp.getgrnam('hera-panel').gr_gid)
        SOCKET.chmod(0o660)
        server.serve_forever()
