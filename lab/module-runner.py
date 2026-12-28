#!/usr/bin/env python3
"""Transient systemd helper that applies a reviewed module plan after creating a verified checkpoint.

Runs outside hera-agent.service so the checkpoint's panel state backup (which stops Hera services) does
not interrupt the apply itself. Updates module_actions in the panel database with a sanitized result.
"""
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = Path(os.environ.get('HERA_DATA', '/var/lib/hera-panel/data')) / 'hera.db'


def update(action_id, state, result):
    conn = sqlite3.connect(str(DB), timeout=15, isolation_level=None)
    try:
        conn.execute('PRAGMA busy_timeout=15000')
        conn.execute("UPDATE module_actions SET state=?,result=?,updated=unixepoch() WHERE id=? AND state='running'",
                     (state, json.dumps(result, ensure_ascii=False)[:8000], action_id))
    finally:
        conn.close()


def main(action_id):
    try:
        conn = sqlite3.connect('file:' + str(DB) + '?mode=ro', uri=True, timeout=15)
        row = conn.execute("SELECT request FROM module_actions WHERE id=? AND state='running'", (action_id,)).fetchone()
        conn.close()
        if not row:
            return 1
        request = json.loads(row[0])
        argv = [sys.executable, '-B', str(HERE / 'modules.py'), 'apply', '--checkpoint']
        if request.get('profile'):
            argv += ['--profile', str(request['profile'])]
        if request.get('web_server'):
            argv += ['--web-server', str(request['web_server'])]
        for mid in request.get('add') or []:
            argv += ['--add', str(mid)]
        for mid in request.get('remove') or []:
            argv += ['--remove', str(mid)]
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=3600)
        output = (proc.stdout or '') + ('\n' + proc.stderr if proc.stderr else '')
        checkpoint = ''
        for line in (proc.stdout or '').splitlines():
            if line.startswith('[checkpoint]'):
                checkpoint = line.split()[-1]
        result = {'ok': proc.returncode == 0, 'checkpoint': checkpoint or None, 'output': output[-4000:]}
        update(action_id, 'done' if proc.returncode == 0 else 'error', result)
        return 0 if proc.returncode == 0 else 1
    except Exception:
        update(action_id, 'error', {'ok': False, 'error': 'Penerapan modul gagal dijalankan.'})
        return 1


if __name__ == '__main__':
    if len(sys.argv) != 2 or not sys.argv[1].isdigit():
        raise SystemExit(2)
    sys.exit(main(int(sys.argv[1])))
