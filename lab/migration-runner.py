#!/usr/bin/env python3
"""Transient systemd helper that runs a web server migration requested from the dashboard.

Runs outside hera-agent.service so the checkpoint backup (which stops Hera services) does not
interrupt the migration. Updates module_migrations in the panel database with a sanitized result.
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
        conn.execute(
            "UPDATE module_migrations SET state=?,result=?,updated=unixepoch() WHERE id=? AND state='running'",
            (state, json.dumps(result, ensure_ascii=False)[:8000], action_id),
        )
    finally:
        conn.close()


def parse_migration(stdout):
    for line in reversed((stdout or '').splitlines()):
        line = line.strip()
        if line.startswith('{'):
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict):
                return value
    return {}


def main(action_id):
    try:
        conn = sqlite3.connect('file:' + str(DB) + '?mode=ro', uri=True, timeout=15)
        row = conn.execute(
            "SELECT target FROM module_migrations WHERE id=? AND state='running'", (action_id,)
        ).fetchone()
        conn.close()
        if not row:
            return 1
        target = row[0]
        if target not in ('nginx', 'openlitespeed'):
            update(action_id, 'error', {'ok': False, 'error': 'Target web server tidak dikenal.'})
            return 1
        proc = subprocess.run(
            [sys.executable, '-B', str(HERE / 'webserver-migrate.py'), '--to', target],
            capture_output=True,
            text=True,
            timeout=3600,
        )
        output = (proc.stdout or '') + ('\n' + proc.stderr if proc.stderr else '')
        parsed = parse_migration(proc.stdout)
        checkpoint = parsed.get('checkpoint')
        if not isinstance(checkpoint, str) or len(checkpoint) != 64:
            checkpoint = None
        if proc.returncode == 0:
            result = {
                'ok': True,
                'from': parsed.get('from'),
                'to': parsed.get('to') or target,
                'checkpoint': checkpoint,
                'sites': parsed.get('sites') if isinstance(parsed.get('sites'), list) else [],
                'output': output[-4000:],
            }
            update(action_id, 'done', result)
            return 0
        lines = [line.strip() for line in ((proc.stderr or proc.stdout or '').splitlines()) if line.strip()]
        detail = parsed.get('error') or (lines[-1] if lines else 'Migrasi web server gagal.')
        result = {
            'ok': False,
            'error': str(detail)[:500],
            'checkpoint': checkpoint,
            'output': output[-4000:],
        }
        update(action_id, 'error', result)
        return 1
    except Exception:
        update(action_id, 'error', {'ok': False, 'error': 'Migrasi web server gagal dijalankan.'})
        return 1


if __name__ == '__main__':
    if len(sys.argv) != 2 or not sys.argv[1].isdigit():
        raise SystemExit(2)
    sys.exit(main(int(sys.argv[1])))
