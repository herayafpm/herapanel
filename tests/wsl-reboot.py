"""Controlled WSL reboot check. Run as root in the lab, in phases, with `wsl --shutdown` from Windows between them.

    sudo python3 -B tests/wsl-reboot.py snapshot            # idle lab
    # PowerShell: wsl --shutdown     then open the distro again
    sudo python3 -B tests/wsl-reboot.py verify

    sudo python3 -B tests/wsl-reboot.py busy --backup       # a backup is running when the lab goes down
    sudo python3 -B tests/wsl-reboot.py busy --install      # a new site is being installed (needs the WordPress release)
    # PowerShell: wsl --shutdown (quickly: the job must still be running)
    sudo python3 -B tests/wsl-reboot.py verify

`snapshot` and `busy` record what exists. `verify` waits for systemd and the agent to settle, then compares
component by component. Nothing here reboots anything. Writes and removes one marker file in each mounted
site volume to prove the data survived. `collect` and `compare` are pure and are tested in CI
(tests/reboot-checks.py); the phases need the lab.
"""
import argparse
import collections
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import time
from http.client import HTTPConnection
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from hera_bind import HOST, PORT  # noqa: E402

SNAPSHOT = Path('/root/hera-reboot-snapshot.json')
LOGIN = Path('/root/hera-panel-login')
DATA = Path(os.environ.get('HERA_DATA', '/var/lib/hera-panel/data'))
SITES = Path('/srv/hera/sites')
METRICS = Path(os.environ.get('HERA_METRICS', '/var/lib/hera-monitor/metrics.db'))
MARKER = '.hera-reboot-marker'
DB_SOCKET = '/run/hera-db/mariadb.sock'
FRONTEND = ('127.0.0.1', 18788)
ENDURING = ('queued', 'running')


class System:
    """Everything that touches the machine. Tests replace it."""

    def out(self, *argv):
        done = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=120)
        return done.stdout if done.returncode == 0 else ''

    def panel_db(self, sql, *args):
        db = sqlite3.connect(f'file:{DATA / "hera.db"}?mode=ro', uri=True, timeout=10)
        try:
            return db.execute(sql, args).fetchall()
        finally:
            db.close()

    def heartbeat(self):
        try:
            db = sqlite3.connect(f'file:{METRICS}?mode=ro', uri=True, timeout=5)
            try:
                row = db.execute("SELECT value FROM meta WHERE key='heartbeat'").fetchone()
            finally:
                db.close()
            return int(row[0]) if row else None
        except (sqlite3.Error, ValueError):
            return None

    def read(self, path):
        try:
            return Path(path).read_text().strip()
        except OSError:
            return None

    def http(self, address, host, path='/'):
        try:
            conn = HTTPConnection(*address, timeout=8)
            conn.request('GET', path, headers={'Host': host})
            status = conn.getresponse().status
            conn.close()
            return status
        except OSError:
            return None

    def marker(self, volume, token=None):
        """Read the marker, or write a fresh one (token) without following a link planted in the volume."""
        path = os.path.join(volume, MARKER)
        if token is None:
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            except OSError:
                return None
            with os.fdopen(fd) as handle:
                return handle.read().strip()
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w') as handle:
            handle.write(token)
        return token

    def remove_marker(self, volume):
        try:
            os.unlink(os.path.join(volume, MARKER))
        except FileNotFoundError:
            pass


def sql(system, query):
    return [line for line in system.out('mariadb', '--no-defaults', '--socket=' + DB_SOCKET, '-uroot', '-N', '-e', query).splitlines() if line]


def collect(system, now=None):
    state = {'time': now if now is not None else time.time()}
    units = {}
    for line in system.out('systemctl', 'list-unit-files', 'hera*', '--no-legend', '--no-pager').splitlines():
        fields = line.split()
        if fields:
            units[fields[0]] = {'enabled': fields[1] if len(fields) > 1 else '',
                                'active': system.out('systemctl', 'is-active', fields[0]).strip() or 'inactive'}
    state['units'] = units
    state['mounts'] = sorted(t for t in system.out('findmnt', '-rn', '-o', 'TARGET').splitlines() if t.startswith(str(SITES) + '/'))
    state['loops'] = sorted(system.out('losetup', '-lnO', 'BACK-FILE').split())
    state['accounts'] = {}
    for line in system.out('getent', 'passwd').splitlines():
        parts = line.split(':')
        if len(parts) > 2 and parts[0].startswith('hp_'):
            state['accounts'][parts[0]] = int(parts[2])
    state['databases'] = sorted(d for d in sql(system, 'SHOW DATABASES') if d.startswith('hp_'))
    state['dbusers'] = sorted(set(sql(system, "SELECT User FROM mysql.user WHERE User LIKE 'hp\\_%'")))
    state['listeners'] = sorted({line.split()[3] for line in system.out('ss', '-ltnH').splitlines() if len(line.split()) > 3})
    state['sites'] = {str(r[0]): dict(domain=r[1], state=r[2], generation=r[3], stopped=bool(r[4]), mode=r[5]) for r in system.panel_db(
        """SELECT s.id,s.domain,d.state,d.generation,
           (p.site IS NOT NULL OR m.blocked OR dl.site IS NOT NULL),s.mode
           FROM sites s JOIN members m ON m.id=s.owner LEFT JOIN deployments d ON d.site=s.id
           LEFT JOIN paused p ON p.site=s.id LEFT JOIN deletions dl ON dl.site=s.id""")}
    state['operations'] = {str(r[0]): dict(site=r[1], kind=r[2], state=r[3], result=r[4]) for r in system.panel_db(
        'SELECT id,site,kind,state,result FROM operations')}
    state['panel'] = system.http((HOST, PORT), f'{HOST}:{PORT}')
    state['http'], state['limits'], state['markers'] = {}, {}, {}
    for site_id, site in state['sites'].items():
        name = f'hp_panel_{site_id}'
        if site['state'] == 'ready' and not site['stopped']:
            state['http'][site_id] = system.http(FRONTEND, site['domain'])
        files = {f: system.read(f'/sys/fs/cgroup/hera_{name}.slice/{f}') for f in ('cpu.max', 'memory.max', 'pids.max')}
        if any(files.values()):
            state['limits'][name] = files
        state['markers'][name] = system.marker(str(SITES / name))
    state['heartbeat'] = system.heartbeat()
    return state


def compare(before, after, inflight=None):
    """Return [(component, message)]. An empty list means the lab came back as it was."""
    problems = []
    new_id = str(inflight['site']) if inflight and inflight['kind'] == 'install' else None
    new_name = f'hp_panel_{new_id}' if new_id else None

    def bad(component, message):
        problems.append((component, message))

    def fresh(name):
        return new_name is not None and re.search(re.escape(new_name) + r'(?![0-9])', name) is not None

    for name, was in before['units'].items():
        now = after['units'].get(name)
        if now is None:
            bad('unit', f'{name} hilang')
            continue
        if was['enabled'] != now['enabled']:
            bad('unit', f"{name} enable berubah: {was['enabled']} -> {now['enabled']}")
        if was['active'] == 'active' and now['active'] != 'active':
            bad('unit', f"{name} tidak aktif lagi ({now['active']})")
    for name in sorted(set(after['units']) - set(before['units'])):
        if not fresh(name):
            bad('unit', f'{name} muncul tanpa diminta')

    for target in sorted(set(before['mounts']) - set(after['mounts'])):
        bad('volume', f'{target} tidak terpasang lagi')
    for target in sorted(set(after['mounts']) - set(before['mounts'])):
        if not fresh(target):
            bad('volume', f'{target} muncul tanpa diminta')
    for path, count in collections.Counter(after['loops']).items():
        if count > 1:
            bad('volume', f'{path} dipasang di {count} loop device (ganda)')
    for path in sorted(set(before['loops']) - set(after['loops'])):
        bad('volume', f'loop device untuk {path} hilang')

    for name, uid in before['accounts'].items():
        if name not in after['accounts']:
            bad('akun', f'{name} hilang')
        elif after['accounts'][name] != uid:
            bad('akun', f'UID {name} berubah')
    for name in sorted(set(after['accounts']) - set(before['accounts'])):
        if not fresh(name):
            bad('akun', f'{name} muncul tanpa diminta')
    for kind in ('databases', 'dbusers'):
        for name in sorted(set(before[kind]) - set(after[kind])):
            bad('database', f'{kind[:-1]} {name} hilang')
        for name in sorted(set(after[kind]) - set(before[kind])):
            if not fresh(name):
                bad('database', f'{kind[:-1]} {name} muncul tanpa diminta')

    for address in sorted(set(before['listeners']) - set(after['listeners'])):
        bad('port', f'{address} tidak mendengarkan lagi')
    if after['panel'] is None or after['panel'] >= 500:
        bad('panel', f"dashboard tidak menjawab ({after['panel']})")

    for site_id, was in before['sites'].items():
        now = after['sites'].get(site_id)
        if now is None:
            bad('situs', f"{was['domain']} hilang dari panel")
            continue
        if was['generation'] != now['generation']:
            bad('situs', f"{was['domain']}: generasi berubah tanpa permintaan")
        if was['state'] == 'ready' and not was['stopped']:
            if now['state'] != 'ready':
                bad('situs', f"{was['domain']} tidak kembali ready ({now['state']})")
            status = after['http'].get(site_id)
            if status is None or status >= 500:
                bad('situs', f"{was['domain']} tidak merespons HTTP ({status})")
    for site_id, now in after['sites'].items():
        if site_id not in before['sites'] and site_id != new_id:
            bad('situs', f"{now['domain']} muncul tanpa diminta")
    if new_id:
        site = after['sites'].get(new_id)
        if site is None or site['state'] != 'ready':
            bad('instalasi', f"situs baru tidak selesai terpasang setelah reboot ({site and site['state']})")
        elif after['http'].get(new_id) is None or after['http'][new_id] >= 500:
            bad('instalasi', 'situs baru tidak merespons HTTP')

    for job, was in before['operations'].items():
        if was['state'] in ENDURING:
            now = after['operations'].get(job)
            if now is None or now['state'] in ENDURING:
                bad('pekerjaan', f"pekerjaan {job} ({was['kind']}) menggantung setelah boot ({now and now['state']})")
            elif now['state'] == 'error' and not json.loads(now['result'] or '{}').get('error'):
                bad('pekerjaan', f'pekerjaan {job} gagal tanpa pesan')
    for job, now in after['operations'].items():
        if now['state'] == 'running':
            bad('pekerjaan', f"pekerjaan {job} ({now['kind']}) masih berstatus running setelah situasi tenang")
    if inflight and inflight['kind'] == 'backup':
        job = str(inflight['job'])
        now = after['operations'].get(job)
        if now is None or now['state'] not in ('done', 'error'):
            bad('pekerjaan', f'backup {job} tidak berakhir jelas ({now and now["state"]})')
        repeated = [j for j, o in after['operations'].items() if int(j) > int(job) and o['site'] == inflight['site'] and o['kind'] == 'backup']
        if repeated:
            bad('pekerjaan', f'backup diulang otomatis tanpa diminta: {repeated}')

    for name, files in before['limits'].items():
        if after['limits'].get(name) != files:
            bad('batas', f'batas cgroup {name} berubah: {files} -> {after["limits"].get(name)}')
    for name, token in before['markers'].items():
        if token is not None and after['markers'].get(name) != token:
            bad('data', f'berkas penanda di volume {name} hilang atau berubah')
    if after['heartbeat'] is None or after['time'] - after['heartbeat'] > 60:
        bad('monitoring', 'pengumpul monitoring tidak menulis denyut terbaru')
    return problems


class Panel:
    """Minimal admin client for the dashboard API."""

    def __init__(self, user='admin', password=None):
        if password is None:
            password = dict(line.split() for line in LOGIN.read_text().splitlines())[user]
        self.cookie = ''
        status, _, headers = self.call('POST', 'login', {'name': user, 'password': password}, expect=204)
        self.cookie = {k.lower(): v for k, v in headers.items()}['set-cookie'].split(';')[0]

    def call(self, method, path, body=None, expect=200):
        conn = HTTPConnection(HOST, PORT, timeout=20)
        conn.request(method, '/api/' + path, json.dumps(body) if body is not None else None,
                     {'Content-Type': 'application/json', 'X-Hera': '1', 'Cookie': self.cookie})
        reply = conn.getresponse()
        raw = reply.read()
        if reply.status != expect:
            raise RuntimeError(f'{path}: HTTP {reply.status} {raw[:200]!r}')
        return reply.status, (json.loads(raw) if raw and expect == 200 else None), dict(reply.getheaders())

    def get(self, path):
        return self.call('GET', path)[1]

    def post(self, path, body):
        return self.call('POST', path, body)[1]

    def backup(self, site):
        job = self.post('ops', {'site': site, 'kind': 'backup', 'payload': {}})['job']
        return job

    def job(self, site, job, kind='backup'):
        return self.post('ops', {'site': site, 'kind': kind, 'job': job, 'payload': {}})

    def wait_job(self, site, job, timeout=300):
        end = time.time() + timeout
        while time.time() < end:
            reply = self.job(site, job)
            if reply['state'] in ('done', 'error'):
                return reply
            time.sleep(2)
        raise RuntimeError(f'pekerjaan {job} tidak selesai dalam {timeout} detik')

    def create_site(self, domain, app, mode):
        me = self.get('me')
        owners = [a for a in me['accounts'] if a['role'] == 'customer' and not a['blocked']]
        if not owners:
            raise RuntimeError('tidak ada akun pelanggan aktif untuk memiliki situs uji')
        reply = self.post('manage', {'action': 'Site', 'id': None, 'domain': domain, 'owner': owners[0]['id'], 'app': app, 'mode': mode})
        site = next(s for s in reply['sites'] if s['domain'] == domain)
        self.post('manage', {'action': 'Deploy', 'id': site['id'], 'cpu': 50, 'ram': 256, 'disk': 1, 'tasks': 64})
        return site['id']

    def delete_site(self, site, domain, password):
        self.post('manage', {'action': 'Delete', 'kind': 'site', 'id': site, 'confirm': domain, 'password': password, 'now': True})


def deployment_state(system, site):
    rows = system.panel_db('SELECT state FROM deployments WHERE site=?', site)
    return rows[0][0] if rows else None


def wait_for(condition, timeout, step=1.0):
    end = time.time() + timeout
    while time.time() < end:
        value = condition()
        if value:
            return value
        time.sleep(step)
    return None


def write_markers(system):
    for target in system.out('findmnt', '-rn', '-o', 'TARGET').splitlines():
        if target.startswith(str(SITES) + '/'):
            system.marker(target, secrets.token_hex(16))


def save(before, inflight):
    SNAPSHOT.write_text(json.dumps({'before': before, 'inflight': inflight}))
    SNAPSHOT.chmod(0o600)


def snapshot(system):
    write_markers(system)
    before = collect(system)
    save(before, None)
    print(f"Snapshot: {len(before['units'])} unit hera, {len(before['mounts'])} volume, {len(before['sites'])} situs, "
          f"{len(before['listeners'])} port. Jalankan 'wsl --shutdown' dari PowerShell, buka distro lagi, lalu 'verify'.")


def busy(system, args):
    write_markers(system)
    before = collect(system)
    panel = Panel()
    ready = [int(i) for i, s in before['sites'].items() if s['state'] == 'ready' and not s['stopped']]
    if args.backup:
        if not ready:
            raise SystemExit('tidak ada situs ready untuk dibackup')
        site = ready[0]
        job = panel.backup(site)
        running = wait_for(lambda: panel.job(site, job)['state'] == 'running', 60, 0.2)
        inflight = {'kind': 'backup', 'site': site, 'job': job}
    else:
        domain = f'reboot-{secrets.token_hex(3)}.example'
        site = panel.create_site(domain, args.app, args.mode)
        running = wait_for(lambda: deployment_state(system, site) == 'running', 120, 0.2)
        inflight = {'kind': 'install', 'site': site, 'domain': domain}
    if not running:
        raise SystemExit('pekerjaan tidak sempat berstatus running. Skenario tidak dapat dibuktikan; ulangi.')
    save(before, inflight)
    print(f"{inflight['kind']} sedang berjalan (situs {site}). SEKARANG jalankan 'wsl --shutdown' dari PowerShell.")
    done = wait_for(lambda: (panel.job(site, job)['state'] in ('done', 'error')) if args.backup
                    else deployment_state(system, site) not in ('queued', 'running'), 600, 0.5)
    if done:
        print('PERINGATAN: pekerjaan selesai sebelum reboot. Skenario tidak terbukti, ulangi dengan reboot lebih cepat.')


def verify(system):
    saved = json.loads(SNAPSHOT.read_text())
    before, inflight = saved['before'], saved['inflight']
    state = system.out('systemctl', 'is-system-running', '--wait').strip()
    print('systemd:', state or 'tidak diketahui')
    if state not in ('running', 'degraded'):
        print('GAGAL [systemd] sistem tidak selesai start:', state)
    time.sleep(20)     # let the agent notice sites that did not come back and queue them

    def quiet():
        busy_rows = system.panel_db("SELECT (SELECT count(*) FROM deployments WHERE state IN ('queued','running'))+"
                                    "(SELECT count(*) FROM operations WHERE state IN ('queued','running'))")
        return busy_rows[0][0] == 0
    calm = wait_for(lambda: quiet() and (time.sleep(10) or quiet()), 600, 5)
    if not calm:
        print('GAGAL [agen] masih ada pekerjaan queued/running setelah 10 menit')
    after = collect(system)
    problems = compare(before, after, inflight)
    if state == 'degraded':
        failed = system.out('systemctl', '--failed', '--no-legend', '--plain')
        print('Unit gagal:\n' + failed)
    if not problems:
        panel = Panel()
        site = next((int(i) for i, s in after['sites'].items() if s['state'] == 'ready' and not s['stopped']), None)
        if site is not None:
            try:
                result = panel.wait_job(site, panel.backup(site))
                if result['state'] != 'done':
                    problems.append(('backup', f'backup setelah reboot gagal: {result["result"]}'))
            except RuntimeError as error:
                problems.append(('backup', str(error)))
        if inflight and inflight['kind'] == 'install':
            try:
                password = dict(line.split() for line in LOGIN.read_text().splitlines())['admin']
                panel.delete_site(inflight['site'], inflight['domain'], password)
                gone = wait_for(lambda: str(inflight['site']) not in collect_site_ids(system), 900, 5)
                if not gone:
                    problems.append(('pembersihan', 'situs uji tidak selesai dihapus dalam 15 menit'))
            except RuntimeError as error:
                problems.append(('pembersihan', str(error)))
    for name in after['markers']:
        if after['markers'][name] is not None:
            system.remove_marker(str(SITES / name))
    for component, message in problems:
        print(f'GAGAL [{component}] {message}')
    if problems:
        sys.exit(1)
    print('Pemulihan setelah reboot lulus untuk semua komponen yang diperiksa.')
    if inflight is None:
        print('Catatan: ini reboot bersih. Skenario pekerjaan berjalan perlu dijalankan terpisah (busy --backup / --install).')


def collect_site_ids(system):
    return {str(r[0]) for r in system.panel_db('SELECT id FROM sites')}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='phase', required=True)
    sub.add_parser('snapshot')
    sub.add_parser('verify')
    work = sub.add_parser('busy')
    group = work.add_mutually_exclusive_group(required=True)
    group.add_argument('--backup', action='store_true')
    group.add_argument('--install', action='store_true')
    work.add_argument('--app', default='WordPress', choices=['PHP', 'WordPress', 'Laravel'])
    work.add_argument('--mode', default='Native', choices=['Native', 'Container'])
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise SystemExit('Jalankan sebagai root di lab WSL.')
    system = System()
    {'snapshot': lambda: snapshot(system), 'busy': lambda: busy(system, args), 'verify': lambda: verify(system)}[args.phase]()


if __name__ == '__main__':
    main()
