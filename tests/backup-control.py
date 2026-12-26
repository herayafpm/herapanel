"""Unit checks for the agent-side admin backup control queue. No root, no services."""
import sqlite3
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lab'))
sys.dont_write_bytecode = True
import agent  # noqa: E402

schema = (ROOT / 'src' / 'schema.sql').read_text(encoding='utf-8')
with tempfile.TemporaryDirectory(prefix='hera-backup-control-') as temp:
    db = sqlite3.connect(Path(temp) / 'hera.db', isolation_level=None)
    db.row_factory = sqlite3.Row
    db.executescript(schema)
    db.execute("INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-')")

    def queue(action, at=None, delay=None):
        cur = db.execute("INSERT INTO backup_controls(actor,action,at,delay_minutes) VALUES(1,?,?,?)",
                         (action, at, delay))
        return cur.lastrowid

    def row(ident):
        return db.execute("SELECT state,message FROM backup_controls WHERE id=?", (ident,)).fetchone()

    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        if argv[0] == 'systemctl':
            return SimpleNamespace(returncode=0, stdout=b'', stderr=b'')
        return SimpleNamespace(returncode=0, stdout='ok', stderr='')

    with patch.object(agent.subprocess, 'run', side_effect=run):
        ident = queue('trigger')
        agent.backup_control_task(db)
        assert calls == [['systemctl', 'start', '--no-block', 'hera-state-backup.service']], calls
        assert row(ident)['state'] == 'done' and 'Permintaan backup dikirim' in row(ident)['message']

        calls.clear()
        ident = queue('schedule', '03:15', 2)
        agent.backup_control_task(db)
        assert calls == [[sys.executable, '-B', '/opt/hera/lab/panelstate.py', 'schedule',
                          '--at', '03:15', '--delay-minutes', '2']], calls
        assert row(ident)['state'] == 'done' and row(ident)['message'] == 'Jadwal backup disimpan.'

        calls.clear()
        ident = queue('reset')
        agent.backup_control_task(db)
        assert calls == [[sys.executable, '-B', '/opt/hera/lab/panelstate.py', 'schedule', '--reset']], calls
        assert row(ident)['state'] == 'done' and 'dikembalikan ke bawaan' in row(ident)['message']

    calls.clear()
    ident = queue('schedule', '25:00', 2)
    agent.backup_control_task(db)
    assert calls == [] and row(ident)['state'] == 'error' and 'tidak valid' in row(ident)['message']

    def failing(argv, **kwargs):
        calls.append(argv)
        return SimpleNamespace(returncode=1, stdout=b'', stderr=b'gagal start')

    calls.clear()
    ident = queue('trigger')
    with patch.object(agent.subprocess, 'run', side_effect=failing):
        agent.backup_control_task(db)
    assert calls and row(ident)['state'] == 'error' and 'gagal start' in row(ident)['message']

    assert db.execute("SELECT count(*) FROM backup_controls WHERE state='queued'").fetchone()[0] == 0
    assert agent.backup_control_task(db) is None
    db.close()

print('backup control OK')
