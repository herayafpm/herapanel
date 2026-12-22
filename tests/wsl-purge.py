"""Destructive test for newly created fixtures only, on a dedicated HeraPanel WSL lab.

Creates two PHP sites with random .example domains and removes them through the panel.
Retained Restic repositories are intentional. A failed run leaves its fixtures for inspection.
Run as root: python3 -B tests/wsl-purge.py
"""
import importlib.util
import json
import os
from pathlib import Path
import pwd
import secrets
import sqlite3
import subprocess
import time

spec = importlib.util.spec_from_file_location('reboot_checks', Path(__file__).with_name('wsl-reboot.py'))
reboot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reboot)

if os.geteuid() != 0:
    raise SystemExit('Run as root in the dedicated WSL lab')

panel = reboot.Panel()
password = dict(line.split() for line in reboot.LOGIN.read_text().splitlines())['admin']


def rows(query, *args):
    return reboot.System().panel_db(query, *args)


def wait(condition, message, timeout=180):
    result = reboot.wait_for(condition, timeout, 1)
    if not result:
        raise RuntimeError(message)
    return result


def site_view(site):
    return next((s for s in panel.get('me')['sites'] if s['id'] == site), None)


def present_account(name):
    try:
        return pwd.getpwnam(name)
    except KeyError:
        return None


def run(mode):
    domain = 'purgetest-' + secrets.token_hex(6) + '.example'
    site = panel.create_site(domain, 'PHP', mode)
    name = f'hp_panel_{site}'
    print(f'Fixture: {domain} ({name}, {mode})', flush=True)
    wait(lambda: reboot.deployment_state(reboot.System(), site) == 'ready', 'fixture did not become ready')
    account = present_account(name)
    if account is None:
        raise RuntimeError('fixture account missing')
    uid = account.pw_uid
    volume = Path('/srv/hera/sites') / name
    if not volume.is_mount():
        raise RuntimeError('fixture volume is not mounted')
    loop = subprocess.check_output(['findmnt', '-nr', '-o', 'SOURCE', '--mountpoint', str(volume)],
                                   text=True).strip()
    if not loop.startswith('/dev/loop'):
        raise RuntimeError(f'unexpected fixture mount source: {loop}')
    folder = Path('/var/backups/hera') / name
    if folder.exists():
        raise RuntimeError('fixture unexpectedly inherited an existing backup repository')
    marker = volume / 'purge-fixture.txt'
    marker.write_text('isolated purge fixture\n')

    panel.post('manage', {'action': 'Delete', 'kind': 'site', 'id': site,
                          'confirm': domain, 'password': password})
    wait(lambda: (site_view(site) or {}).get('state') == 'stopped', 'site not marked stopped')
    if not marker.exists() or not rows('SELECT site FROM deletions WHERE site=? AND phase=?', site, 'waiting'):
        raise RuntimeError('waiting deletion did not preserve fixture data')
    panel.post('manage', {'action': 'CancelDelete', 'id': site})
    wait(lambda: (site_view(site) or {}).get('state') == 'ready', 'site not reactivated after cancellation')
    if not marker.exists() or rows('SELECT site FROM deletions WHERE site=?', site):
        raise RuntimeError('cancellation did not preserve data')

    panel.delete_site(site, domain, password)
    def removed():
        pending = rows('SELECT phase,message FROM deletions WHERE site=?', site)
        if pending and pending[0][0] == 'failed':
            raise RuntimeError(f'purge failed: {pending[0][1]}')
        return not rows('SELECT id FROM sites WHERE id=?', site)
    wait(removed, 'purge did not finish', timeout=300)
    for path in (volume, Path('/var/lib/hera-agent') / (name + '.ext4'),
                 Path('/var/lib/hera-agent') / (name + '.json'),
                 Path('/etc/systemd/system') / ('hera-' + name + '.service'),
                 Path('/etc/containers/systemd/users') / str(uid) / ('hera-' + name + '.container')):
        if path.exists() or path.is_mount():
            raise RuntimeError(f'fixture artifact remains: {path}')
    if present_account(name):
        raise RuntimeError('fixture account remains')
    loop_info = subprocess.run(['losetup', '-n', '-l', '-O', 'BACK-FILE', loop],
                               capture_output=True, text=True)
    if str(Path('/var/lib/hera-agent') / (name + '.ext4')) in loop_info.stdout:
        raise RuntimeError('fixture loop device still references the removed image')
    mysql = subprocess.run(['mariadb', '--no-defaults', '--socket=/run/hera-db/mariadb.sock', '-N',
                            '-e', f"SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='{name}'; "
                                  f"SELECT User FROM mysql.user WHERE User='{name}' AND Host='localhost'"],
                           check=True, capture_output=True, text=True)
    if mysql.stdout.strip():
        raise RuntimeError('fixture database remains')
    snapshots = subprocess.run(['restic', '-r', str(folder / 'repo'), '-p', str(folder / 'key'),
                                'snapshots', '--json'], check=True, capture_output=True, text=True)
    if not json.loads(snapshots.stdout):
        raise RuntimeError('final backup snapshot missing')
    print(f'PASS waiting, cancellation, final backup and purge: {name}', flush=True)
    return site


ids = [run(fixture_mode) for fixture_mode in ('Native', 'Container')]
if len(set(ids)) != len(ids):
    raise RuntimeError(f'deleted site ID was reused: {ids}')
