"""Module catalog, planner and installer.

One planner serves the dashboard's Module Manager (it only *plans*) and the command line (it plans and applies).
The planner is pure: catalog, recorded state, health and usage go in, a plan comes out. Applying runs as root, takes a
lock, runs one module at a time, checks each module's health before recording it, and can simply be run again after an
interruption because the plan is recomputed from what is recorded. Disabling stops a module's own services and keeps all
data; permanent removal is outside this tool.

    python3 modules.py status | detect | plan | apply [--profile minimal|standard|full] [--add ID]... [--remove ID]... [--dry-run]
"""
import argparse
import copy
import fcntl
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import dbconnect
import sysinfo
import webserver

HERE = Path(__file__).resolve().parent
STATE = Path(os.environ.get('HERA_MODULES_STATE', '/var/lib/hera-agent/modules.json'))
LOCK = STATE.with_suffix('.lock')
HISTORY = 200


class PlanError(ValueError):
    pass


# ---- catalog ----

def load_catalog(path=None):
    catalog = json.loads(Path(path or HERE / 'modules.json').read_text())
    validate(catalog)
    return catalog


def validate(catalog):
    """A broken catalog must never reach a plan: unknown references, cycles, and unsafe install data."""
    modules = catalog['modules']
    for mid, m in modules.items():
        if not mid.replace('_', '').replace('-', '').isalnum() or not mid.islower():
            raise PlanError(f'ID modul tidak valid: {mid}')
        for field in ('requires', 'conflicts'):
            for other in m.get(field, []):
                if other not in modules:
                    raise PlanError(f'{mid}: {field} merujuk modul yang tidak ada: {other}')
        if m.get('required') and m.get('available', True) is False:
            raise PlanError(f'{mid}: modul wajib harus tersedia')
        install = m.get('install')
        if install:
            for argv in install.get('scripts', []):
                if not argv or not all(isinstance(a, str) for a in argv):
                    raise PlanError(f'{mid}: skrip pemasangan tidak valid')
            for pkg in install.get('packages', []):
                if not isinstance(pkg, str) or not pkg or pkg.startswith('-') or ' ' in pkg:
                    raise PlanError(f'{mid}: nama paket tidak valid: {pkg}')
            provider = install.get('provided_by')
            if provider and provider not in modules:
                raise PlanError(f'{mid}: provided_by tidak dikenal')
        for field in ('enable_scripts', 'disable_scripts'):
            for argv in m.get(field, []):
                if not argv or not all(isinstance(a, str) for a in argv):
                    raise PlanError(f'{mid}: {field} tidak valid')
        for field in ('min_ram_mb', 'recommended_ram_mb'):
            value = m.get(field, 0)
            if type(value) is not int or value < 0:
                raise PlanError(f'{mid}: {field} tidak valid')
        for check in m.get('check', []):
            if len(check) != 1 or next(iter(check)) not in ('service', 'socket', 'file', 'command', 'user'):
                raise PlanError(f'{mid}: pemeriksaan kesehatan tidak valid')
    # Dependency cycles, by depth-first search.
    state = {}

    def visit(mid, path):
        if state.get(mid) == 'done':
            return
        if state.get(mid) == 'active':
            raise PlanError('Dependensi melingkar: ' + ' > '.join(path + [mid]))
        state[mid] = 'active'
        for other in modules[mid].get('requires', []):
            visit(other, path + [mid])
        state[mid] = 'done'
    for mid in modules:
        visit(mid, [])
    for name, profile in catalog['profiles'].items():
        for mid in profile['install'] + profile['optional']:
            if mid not in modules:
                raise PlanError(f'Profil {name} merujuk modul yang tidak ada: {mid}')


def info(catalog, mid):
    """What the dashboard may show about a module. Install commands stay on the server."""
    m = catalog['modules'][mid]
    return dict(id=mid, name=m['name'], group=m.get('group', ''), description=m.get('description', ''),
                required=bool(m.get('required')), requires=m.get('requires', []), conflicts=m.get('conflicts', []),
                available=m.get('available', True), availability=m.get('availability', ''), experimental=bool(m.get('experimental')),
                disk_mb=m.get('disk_mb', 0), ports=m.get('ports', []), packages=(m.get('install') or {}).get('packages', []),
                services=m.get('services', []), manual=m.get('manual', ''),
                min_ram_mb=m.get('min_ram_mb', 0), recommended_ram_mb=m.get('recommended_ram_mb', 0))


# ---- state ----

def load_state(path=None):
    path = Path(path or STATE)
    if not path.exists():
        return dict(profile=None, modules={}, history=[])
    state = json.loads(path.read_text())
    state.setdefault('modules', {})
    state.setdefault('history', [])
    return state


def save_state(state, path=None):
    path = Path(path or STATE)
    path.parent.mkdir(parents=True, exist_ok=True)
    state['history'] = state['history'][-HISTORY:]
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.modules-')
    with os.fdopen(fd, 'w') as out:
        json.dump(state, out, indent=1)
        out.flush()
        os.fsync(out.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def record(state, mid, enabled, version='1'):
    state['modules'][mid] = dict(enabled=enabled, version=version, time=int(time.time()))


# ---- health ----

def run(argv, **kwargs):
    return subprocess.run(argv, capture_output=True, timeout=kwargs.pop('timeout', 5), **kwargs).returncode


def passes(check, runner=run):
    (kind, value), = check.items()
    if kind == 'service':
        return runner(['systemctl', 'is-active', '--quiet', value + '.service']) == 0
    if kind == 'socket':
        return Path(value).is_socket()
    if kind == 'file':
        return Path(value).is_file()
    if kind == 'command':
        return shutil.which(value) is not None
    if kind == 'user':
        return runner(['getent', 'passwd', value]) == 0
    return False


def health(catalog, mid, runner=run):
    """(healthy, first failing check or ''). A module without checks is healthy once recorded."""
    for check in catalog['modules'][mid].get('check', []):
        try:
            ok = passes(check, runner)
        except (OSError, subprocess.SubprocessError):
            ok = False
        if not ok:
            (kind, value), = check.items()
            return False, f'{kind}: {value}'
    return True, ''


# ---- planning ----

def closure(catalog, ids):
    """ids plus everything they need, dependencies first."""
    modules, order, seen = catalog['modules'], [], set()

    def visit(mid):
        if mid in seen:
            return
        seen.add(mid)
        for other in modules[mid].get('requires', []):
            visit(other)
        order.append(mid)
    for mid in ids:
        visit(mid)
    return order


WEB_SERVERS = {'nginx': 'webserver', 'openlitespeed': 'openlitespeed'}


def current_web_server(catalog, state):
    for choice, mid in WEB_SERVERS.items():
        if state['modules'].get(mid, {}).get('enabled'):
            return choice
    return state.get('web_server')


def with_web_server(catalog, choice):
    """The catalog as it applies to one web-server choice: the chosen server becomes the required one and
    everything that needed "a web server" needs it."""
    if choice == 'nginx':
        return catalog
    view = copy.deepcopy(catalog)
    chosen, other = WEB_SERVERS[choice], WEB_SERVERS['nginx']
    view['modules'][other]['required'] = False
    view['modules'][chosen]['required'] = True
    for mid, m in view['modules'].items():
        if mid != chosen and other in m.get('requires', []):
            m['requires'] = [chosen if r == other else r for r in m['requires']]
    return view


def plan(catalog, state, request, usage=None, memory_mb=None):
    """Turn a request {profile, add, remove} into a reviewed plan. Never touches the system."""
    usage = usage or {}
    memory_mb = sysinfo.memory_mb() if memory_mb is None else memory_mb
    profile, add, remove = request.get('profile'), list(request.get('add', [])), list(request.get('remove', []))
    asked = request.get('web_server')
    if asked is not None and asked not in WEB_SERVERS:
        raise PlanError('Web server tidak dikenal.')
    running = current_web_server(catalog, state)
    choice = asked or running or 'nginx'
    catalog = with_web_server(catalog, choice)
    modules, profiles = catalog['modules'], catalog['profiles']
    if profile is not None and profile not in profiles:
        raise PlanError('Profil tidak dikenal.')
    for mid in add + remove:
        if mid not in modules:
            raise PlanError(f'Modul tidak dikenal: {mid}')
    if set(add) & set(remove):
        raise PlanError('Satu modul tidak boleh ditambah dan dihapus sekaligus.')
    installed = {mid for mid in state['modules'] if mid in modules}
    wanted = list(add)
    reasons = {mid: 'diminta' for mid in add}
    if profile:
        for mid in [m for m, c in modules.items() if c.get('required')] + profiles[profile]['install']:
            if mid not in reasons:
                wanted.append(mid)
                reasons[mid] = f'profil {profiles[profile]["name"]}'
    blocked = []
    if running and choice != running:
        blocked.append(dict(module=WEB_SERVERS[choice], reason='Pergantian web server pada instalasi berjalan memerlukan rencana migrasi tersendiri.'))
    for mid in wanted:
        if modules[mid].get('available', True) is False:
            blocked.append(dict(module=mid, reason=modules[mid].get('availability') or 'Modul belum tersedia.'))
    # Dependencies come first and carry the reason that pulled them in.
    needed = closure(catalog, [m for m in wanted if m not in {b['module'] for b in blocked}])
    for mid in needed:
        if mid not in reasons:
            asker = next(w for w in wanted if mid in closure(catalog, [w]))
            reasons[mid] = f'dependensi {modules[asker]["name"]}'
    warnings = []
    for mid in needed:
        if mid in {b['module'] for b in blocked}:
            continue
        m = modules[mid]
        minimum, recommended = m.get('min_ram_mb', 0), m.get('recommended_ram_mb', 0)
        if minimum and memory_mb and memory_mb < minimum:
            blocked.append(dict(module=mid, reason=f'Membutuhkan RAM minimal {minimum} MiB (terdeteksi {memory_mb} MiB).'))
        elif recommended and memory_mb and memory_mb < recommended:
            warnings.append(f'RAM disarankan {recommended} MiB untuk {m["name"]} (terdeteksi {memory_mb} MiB).')
    removing = set(remove)
    for mid in remove:
        if modules[mid].get('required'):
            blocked.append(dict(module=mid, reason='Modul wajib tidak bisa dinonaktifkan.'))
        elif mid not in installed:
            blocked.append(dict(module=mid, reason='Modul belum terpasang.'))
        for other in sorted(installed - removing):
            if mid in modules[other].get('requires', []) and state['modules'][other]['enabled']:
                blocked.append(dict(module=mid, reason=f'Masih dibutuhkan oleh {modules[other]["name"]}.'))
        for why in usage.get(mid, []):
            blocked.append(dict(module=mid, reason=why))
    for mid in needed:
        if mid in removing:
            blocked.append(dict(module=mid, reason='Dibutuhkan oleh modul yang diminta.'))
    final = ({m for m in installed if state['modules'][m]['enabled']} | set(needed)) - removing
    for mid in sorted(final):
        for other in modules[mid].get('conflicts', []):
            if other in final:
                blocked.append(dict(module=mid, reason=f'Bertentangan dengan {modules[other]["name"]}.'))
    steps = []
    for mid in needed:
        if mid in {b['module'] for b in blocked}:
            continue
        if mid not in installed:
            steps.append(dict(module=mid, action='install', reason=reasons[mid]))
        elif not state['modules'][mid]['enabled']:
            steps.append(dict(module=mid, action='enable', reason=reasons[mid]))
    # Dependents are stopped before what they depend on.
    for mid in reversed(closure(catalog, [m for m in remove if m in installed])):
        if mid in removing and state['modules'].get(mid, {}).get('enabled') and mid not in {b['module'] for b in blocked}:
            steps.append(dict(module=mid, action='disable', reason='diminta'))
    adding = [s['module'] for s in steps if s['action'] in ('install', 'enable')]
    manual = [m for m in adding if modules[m].get('manual') and not modules[m].get('install')
              and not modules[m].get('flag') and m not in installed]
    packages = sorted({p for m in adding if m not in installed for p in (modules[m].get('install') or {}).get('packages', [])})
    return dict(ok=not blocked, blocked=blocked, steps=steps, packages=packages, manual=manual,
                disk_mb=sum(modules[m].get('disk_mb', 0) for m in adding if m not in installed),
                ports=sorted({p for m in adding for p in modules[m].get('ports', [])}),
                services=[s for m in adding for s in modules[m].get('services', [])],
                profile=profile, web_server=choice,
                warnings=sorted(set(warnings) | {modules[s['module']]['availability'] for s in steps
                                 if modules[s['module']].get('experimental') and s['action'] != 'disable'}),
                memory_mb=memory_mb,
                summary=summarize(catalog, steps, blocked, manual))


def summarize(catalog, steps, blocked, manual):
    names = lambda ids: ', '.join(catalog['modules'][i]['name'] for i in ids)
    parts = []
    for action, label in (('install', 'Pasang'), ('enable', 'Aktifkan'), ('disable', 'Nonaktifkan')):
        ids = [s['module'] for s in steps if s['action'] == action]
        if ids:
            parts.append(f'{label}: {names(ids)}.')
    if manual:
        parts.append(f'Perlu langkah manual: {names(manual)}.')
    if blocked:
        parts.append('Ditahan: ' + '; '.join(f'{catalog["modules"][b["module"]]["name"]} ({b["reason"]})' for b in blocked))
    return ' '.join(parts) or 'Tidak ada perubahan.'


def command_for(request):
    """The exact command that applies a request, for the dashboard to show."""
    argv = ['sudo', 'python3', '/opt/hera/lab/modules.py', 'apply', '--checkpoint']
    if request.get('profile'):
        argv += ['--profile', request['profile']]
    if request.get('web_server'):
        argv += ['--web-server', request['web_server']]
    for mid in request.get('add', []):
        argv += ['--add', mid]
    for mid in request.get('remove', []):
        argv += ['--remove', mid]
    return ' '.join(shlex.quote(a) for a in argv)


# ---- usage (what keeps a module in use) ----

def usage_from_db(db, config=Path('/etc/hera')):
    """Reasons that forbid disabling a module. Read-only queries on the panel database."""
    def count(sql):
        try:
            return db.execute(sql).fetchone()[0]
        except sqlite3.Error:
            return 0
    found = {}

    def note(mid, n, text):
        if n:
            found.setdefault(mid, []).append(f'{n} {text}')
    sites = count('SELECT count(*) FROM deployments')
    note('mariadb', sites, 'situs terpasang memakai database.')
    note('container', count("SELECT count(*) FROM sites WHERE mode='Container'"), 'situs mode Container masih ada.')
    note('git', count('SELECT count(*) FROM hooks WHERE enabled=1'), 'situs memakai deploy otomatis Git.')
    mailboxes = count('SELECT count(*) FROM mail_domains')
    note('mail', mailboxes, 'domain email aktif.')
    note('roundcube', mailboxes, 'domain email memakai webmail.')
    note('reseller', count("SELECT count(*) FROM users WHERE role='reseller'"), 'akun reseller masih ada.')
    dns = 0
    for path in Path(config).glob('hp_panel_*.json'):
        # /etc/hera also stores non-profile JSON (e.g. hp_panel_ID.domains.json alias lists).
        if re.fullmatch(r'hp_panel_[1-9][0-9]{0,11}\.json', path.name) is None:
            continue
        try:
            profile = json.loads(path.read_text())
            dns += isinstance(profile, dict) and profile.get('provider') == 'powerdns'
        except (OSError, ValueError):
            pass
    note('powerdns', dns, 'situs memakai zona PowerDNS.')
    return found


# ---- applying ----

class Locked(Exception):
    pass


def lock():
    STATE.parent.mkdir(parents=True, exist_ok=True)
    handle = open(LOCK, 'w')
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        raise Locked('Perubahan modul lain sedang berjalan.') from None
    return handle


def commands(catalog, step):
    """The system commands one step runs. Pure, so a dry run and a real run show the same thing."""
    m = catalog['modules'][step['module']]
    install = m.get('install') or {}
    out = []
    if step['action'] == 'install':
        if install.get('packages'):
            out.append(['apt-get', 'install', '-y', '--no-install-recommends', *install['packages']])
        out += [list(a) for a in install.get('scripts', [])]
        if install.get('services'):
            out += [['systemctl', 'enable', '--now', s + '.service'] for s in install['services']]
    elif step['action'] == 'enable':
        out += [['systemctl', 'enable', '--now', s + '.service'] for s in m.get('services', []) if s != 'hera-db']
        out += [list(a) for a in m.get('enable_scripts', [])]
    elif step['action'] == 'disable':
        out += [['systemctl', 'disable', '--now', s + '.service'] for s in m.get('services', [])]
        out += [list(a) for a in m.get('disable_scripts', [])]
    return out


def create_checkpoint(runner=None, out=print):
    """Create and verify a panel state restore point before a risky module change."""
    runner = runner or subprocess.run
    script = HERE / 'panelstate.py'
    if not script.is_file():
        raise RuntimeError('Alat backup state panel tidak ditemukan.')
    backup = runner([sys.executable, '-B', str(script), 'backup', '--keep', '7'],
                    capture_output=True, text=True, timeout=1800)
    if backup.returncode != 0:
        detail = (backup.stderr or backup.stdout or '').strip()[:300]
        raise RuntimeError('Titik pulih gagal dibuat.' + ((' ' + detail) if detail else ''))
    try:
        info = json.loads(backup.stdout)
        snapshot = info.get('snapshot')
    except (ValueError, TypeError):
        snapshot = None
    if not isinstance(snapshot, str) or re.fullmatch(r'[a-f0-9]{64}', snapshot) is None:
        raise RuntimeError('Titik pulih tidak mengembalikan ID snapshot yang valid.')
    listing = runner([sys.executable, '-B', str(script), 'list'], capture_output=True, text=True, timeout=120)
    if listing.returncode != 0 or snapshot not in (listing.stdout or ''):
        raise RuntimeError('Titik pulih tidak terverifikasi setelah dibuat.')
    out(f'[checkpoint] Titik pulih terverifikasi: {snapshot}')
    return snapshot


def apply(catalog, state, the_plan, runner=None, check=None, dry_run=False, out=print, save=save_state, actor='cli'):
    """Run a plan one module at a time. Returns (ok, message). The state is saved after every module."""
    runner = runner or (lambda argv: subprocess.run(argv, check=True, timeout=1800,
        env=dict(os.environ, DEBIAN_FRONTEND='noninteractive') if argv and argv[0] == 'apt-get' else None))
    check = check or (lambda mid: health(catalog, mid))
    if not the_plan['ok']:
        return False, 'Rencana ditahan: ' + the_plan['summary']
    if the_plan['manual']:
        return False, ('Modul berikut harus dipasang manual lebih dulu (lalu jalankan "modules.py detect"): '
                       + ', '.join(the_plan['manual']))
    done = []
    provided = set()
    for step in the_plan['steps']:
        mid, m = step['module'], catalog['modules'][step['module']]
        out(f'[{step["action"]}] {m["name"]} ({step["reason"]})')
        if m.get('flag') or (step['action'] == 'install' and (m.get('install') or {}).get('provided_by') in provided):
            commands_to_run = []
        else:
            commands_to_run = commands(catalog, step)
        try:
            for argv in commands_to_run:
                out('  $ ' + ' '.join(argv))
                if not dry_run:
                    runner(argv)
            if (m.get('install') or {}).get('scripts') and step['action'] == 'install':
                provided.add(mid)
            if dry_run:
                continue
            if step['action'] != 'disable':
                ok, detail = check(mid)
                if not ok and not m.get('flag'):
                    raise RuntimeError(f'Pemeriksaan kesehatan gagal ({detail}).')
            record(state, mid, step['action'] != 'disable')
            done.append(mid)
            state['history'].append(dict(time=int(time.time()), actor=actor, module=mid, action=step['action'], result='ok'))
            save(state)
        except Exception as error:
            state['history'].append(dict(time=int(time.time()), actor=actor, module=mid, action=step['action'], result='gagal'))
            save(state)
            return False, f'Gagal pada {m["name"]}: {error}. Modul sebelumnya tetap tercatat; jalankan lagi setelah memperbaiki.'
    if the_plan.get('profile') and not dry_run:
        state['profile'] = the_plan['profile']
        save(state)
    return True, 'Selesai (uji coba, tidak ada yang diubah).' if dry_run else f'Selesai. {len(done)} modul diubah.'


def detect(catalog, state, runner=run, choice=None):
    """Record modules that are already installed and healthy, for servers set up before the Module Manager."""
    choice = choice or webserver.name()
    other = WEB_SERVERS['openlitespeed' if choice == 'nginx' else 'nginx']
    found = []
    for mid, m in catalog['modules'].items():
        if mid == other:
            continue
        if mid in state['modules'] or m.get('available', True) is False or not m.get('check'):
            continue
        if health(catalog, mid, runner)[0]:
            record(state, mid, True)
            found.append(mid)
    return found


# ---- agent hooks ----

def statuses(catalog, state, runner=run):
    rows = []
    for mid in catalog['modules']:
        recorded = state['modules'].get(mid)
        ok, detail = health(catalog, mid, runner) if recorded else (False, '')
        rows.append(dict(id=mid, info=json.dumps(info(catalog, mid)), installed=int(bool(recorded)),
                         enabled=int(bool(recorded and recorded['enabled'])), healthy=int(bool(recorded and ok)), detail=detail))
    return rows


def refresh(db, catalog, state, runner=run):
    now = int(time.time())
    for row in statuses(catalog, state, runner):
        db.execute("""INSERT INTO modules(id,info,installed,enabled,healthy,detail,updated)
                      VALUES(:id,:info,:installed,:enabled,:healthy,:detail,:now)
                      ON CONFLICT(id) DO UPDATE SET info=excluded.info,installed=excluded.installed,enabled=excluded.enabled,
                      healthy=excluded.healthy,detail=excluded.detail,updated=excluded.updated""", dict(row, now=now))


def process(db, catalog, state, usage):
    """Answer the plans admins asked for in the dashboard. Planning only; nothing on the system changes."""
    for job in db.execute("SELECT id,request FROM module_plans WHERE state='queued' ORDER BY id LIMIT 8").fetchall():
        try:
            request = json.loads(job['request'])
            result = plan(catalog, state, request, usage())
            result['command'] = command_for(request) if result['ok'] and result['steps'] else ''
            db.execute("UPDATE module_plans SET state='done',result=? WHERE id=?", (json.dumps(result), job['id']))
        except (PlanError, ValueError, KeyError, TypeError) as error:
            message = str(error) if isinstance(error, PlanError) else 'Permintaan tidak valid.'
            db.execute("UPDATE module_plans SET state='error',result=? WHERE id=?", (json.dumps(dict(error=message)), job['id']))
    db.execute("DELETE FROM module_plans WHERE created<unixepoch()-3600")


# ---- command line ----

def main(argv=None):
    parser = argparse.ArgumentParser(description='HeraPanel module planner and installer')
    parser.add_argument('command', choices=['status', 'detect', 'plan', 'apply'])
    parser.add_argument('--profile', choices=['minimal', 'standard', 'full'])
    parser.add_argument('--web-server', choices=sorted(WEB_SERVERS))
    parser.add_argument('--add', action='append', default=[])
    parser.add_argument('--remove', action='append', default=[])
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--checkpoint', action='store_true',
                        help='buat dan verifikasi snapshot state panel sebelum apply')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    if args.checkpoint and args.command != 'apply':
        print('--checkpoint hanya untuk apply.', file=sys.stderr)
        return 2
    catalog = load_catalog()
    request = dict(profile=args.profile, add=args.add, remove=args.remove, web_server=args.web_server)
    if args.command in ('detect', 'apply') and not args.dry_run and os.geteuid() != 0:
        print('Perintah ini harus dijalankan sebagai root.', file=sys.stderr)
        return 2
    try:
        handle = lock() if args.command in ('detect', 'apply') and not args.dry_run else None
    except Locked as error:
        print(error, file=sys.stderr)
        return 3
    try:
        state = load_state()
        if args.command == 'detect':
            found = detect(catalog, state, choice=args.web_server)
            save_state(state)
            print('Tercatat: ' + (', '.join(found) or 'tidak ada yang baru'))
            return 0
        if args.command == 'status':
            for row in statuses(catalog, state):
                if row['installed'] and not row['enabled']:
                    mark = 'terpasang, nonaktif'
                else:
                    mark = 'sehat' if row['healthy'] else ('terpasang, tidak sehat' if row['installed'] else 'belum terpasang')
                print(f'{row["id"]:14} {mark}{" — " + row["detail"] if row["detail"] else ""}')
            return 0
        usage = {}
        dbfile = Path(os.environ.get('HERA_DATA', '/var/lib/hera-panel/data')) / 'hera.db'
        if dbfile.exists():
            db = dbconnect.connect(dbfile, readonly=True)
            usage = usage_from_db(db)
            db.close()
        result = plan(catalog, state, request, usage)
        if args.command == 'plan':
            print(json.dumps(result, indent=1, ensure_ascii=False) if args.json else result['summary'])
            return 0 if result['ok'] else 1
        checkpoint = None
        if args.checkpoint and not args.dry_run and result['ok'] and result['steps']:
            try:
                checkpoint = create_checkpoint(out=print)
            except (RuntimeError, OSError, subprocess.SubprocessError) as error:
                print('Rencana ditahan: ' + str(error))
                return 4
            state.setdefault('checkpoints', []).append(dict(time=int(time.time()), snapshot=checkpoint))
            save_state(state)
        ok, message = apply(catalog, state, result, dry_run=args.dry_run)
        if ok and not args.dry_run and args.web_server:
            state['web_server'] = args.web_server
            save_state(state)
            webserver.write(args.web_server)    # the agent reads this and renders the matching frontend
        print(message)
        return 0 if ok else 1
    finally:
        if handle:
            handle.close()


if __name__ == '__main__':
    sys.exit(main())
