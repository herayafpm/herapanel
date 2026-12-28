#!/usr/bin/env python3
"""Host filesystem user quota for per-site data outside the ext4 site volume.

Each site already has its own Linux UID (`hp_panel_<id>`), so a host filesystem user quota for
that UID acts as the site's project quota for files the site can create outside its size-limited
ext4 volume (home directory, temporary files, cron output). The feature is opt-in: the filesystem
holding `/var/lib/hera-lab/homes` must be mounted with `usrquota` (ext4) or `uquota`/`usrquota`
(xfs), and the `quota` package (`setquota`) must be installed. Without both, the agent treats the
feature as unavailable and does nothing.
"""
import argparse
import os
import pwd
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

HOMES = Path('/var/lib/hera-lab/homes')
NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')
BLOCK = 1024
SUPPORTED = {'ext4': {'usrquota'}, 'ext3': {'usrquota'}, 'xfs': {'uquota', 'usrquota'}}


def find_tool(which=shutil.which):
    found = which('setquota')
    if found:
        return found
    for candidate in ('/usr/sbin/setquota', '/sbin/setquota'):
        if Path(candidate).is_file():
            return candidate
    return None


def mount_info(path=HOMES, runner=subprocess.run):
    try:
        result = runner(
            ['findmnt', '-n', '-o', 'TARGET,FSTYPE,OPTIONS', '--target', str(path)],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    line = (result.stdout or '').strip().splitlines()
    if not line:
        return None
    parts = line[0].split(None, 2)
    if len(parts) < 3:
        return None
    return {'target': parts[0], 'fstype': parts[1], 'options': parts[2]}


def quota_reason(info):
    if not info:
        return 'Mount filesystem untuk direktori home situs tidak ditemukan.'
    tokens = set(info['options'].replace(',', ' ').split())
    required = SUPPORTED.get(info['fstype'])
    if not required:
        return f"Filesystem {info['fstype']} tidak mendukung kuota user yang didukung alat ini."
    if not tokens & required:
        wanted = '/'.join(sorted(required))
        return f"Filesystem {info['fstype']} di {info['target']} tidak dipasang dengan {wanted}."
    return ''


def status(path=HOMES, runner=subprocess.run, which=shutil.which):
    info = mount_info(path, runner)
    reason = quota_reason(info)
    tool = find_tool(which)
    if not reason and not tool:
        reason = 'Paket quota (setquota) belum terpasang.'
    out = {
        'available': bool(info and not reason and tool),
        'path': str(path),
        'mount': info['target'] if info else None,
        'filesystem': info['fstype'] if info else None,
        'options': info['options'] if info else None,
        'tool': tool,
        'reason': reason,
    }
    return out


def require_name(username):
    if not isinstance(username, str) or NAME.fullmatch(username) is None:
        raise ValueError('Identitas akun situs tidak valid.')
    return username


def sync_user(username, limit_bytes, path=HOMES, runner=subprocess.run, which=shutil.which):
    """Apply a 1 KiB block quota for one site UID. Returns a result dict when quota is active."""
    require_name(username)
    if type(limit_bytes) is not int or limit_bytes < BLOCK:
        raise ValueError('Batas kuota tidak valid.')
    state = status(path, runner, which)
    if not state['available']:
        return {'applied': False, 'user': username, 'reason': state['reason']}
    blocks = (limit_bytes + BLOCK - 1) // BLOCK
    result = runner(
        [state['tool'], '-u', username, str(blocks), str(blocks), '0', '0', state['mount']],
        capture_output=True, text=True, timeout=30,
    )
    if result.returncode != 0:
        detail = ((result.stderr or '') + ' ' + (result.stdout or '')).strip()[:300]
        raise RuntimeError('Kuota filesystem gagal diterapkan: ' + (detail or 'setquota gagal.'))
    return {'applied': True, 'user': username, 'limit_bytes': blocks * BLOCK, 'mount': state['mount']}


def clear_user(username, path=HOMES, runner=subprocess.run, which=shutil.which):
    """Remove limits for a site UID. Best effort; returns False when quota is inactive."""
    require_name(username)
    state = status(path, runner, which)
    if not state['available']:
        return False
    result = runner(
        [state['tool'], '-u', username, '0', '0', '0', '0', state['mount']],
        capture_output=True, text=True, timeout=30,
    )
    if result.returncode != 0:
        detail = ((result.stderr or '') + ' ' + (result.stdout or '')).strip()[:300]
        raise RuntimeError('Kuota filesystem gagal dihapus: ' + (detail or 'setquota gagal.'))
    return True


def sync_database(db, path=HOMES, runner=subprocess.run, which=shutil.which):
    """Apply site disk limits (GiB) to every deployed site UID with a Linux account."""
    state = status(path, runner, which)
    if not state['available']:
        return {'available': False, 'reason': state['reason'], 'applied': []}
    applied = []
    try:
        rows = db.execute(
            'SELECT s.id,d.disk FROM deployments d JOIN sites s ON s.id=d.site ORDER BY s.id'
        ).fetchall()
    except sqlite3.Error as error:
        raise RuntimeError('Database panel tidak dapat dibaca: ' + str(error)) from None
    for row in rows:
        site_id, disk = int(row[0]), int(row[1])
        name = f'hp_panel_{site_id}'
        try:
            pwd.getpwnam(name)
        except KeyError:
            continue
        result = sync_user(name, disk * 1024 ** 3, path, runner, which)
        if result.get('applied'):
            applied.append(result)
    return {'available': True, 'reason': '', 'applied': applied}


def main(argv=None):
    parser = argparse.ArgumentParser(description='Kuota filesystem user per situs untuk data di luar volume ext4')
    parser.add_argument('command', choices=['status', 'sync'])
    args = parser.parse_args(argv)
    if args.command == 'status':
        import json
        print(json.dumps(status(), indent=2, ensure_ascii=False))
        return 0
    if os.geteuid() != 0:
        print('Perintah ini harus dijalankan sebagai root.', file=sys.stderr)
        return 2
    state = status()
    if not state['available']:
        import json
        print(json.dumps(state, indent=2, ensure_ascii=False))
        return 2
    import dbconnect
    import json
    dbfile = Path(os.environ.get('HERA_DATA', '/var/lib/hera-panel/data')) / 'hera.db'
    db = dbconnect.connect(dbfile, readonly=True)
    try:
        result = sync_database(db)
    finally:
        db.close()
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
