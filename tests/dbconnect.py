"""Shared SQLite connection helper: WAL, busy timeout and group-readable modes."""
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import dbconnect

with tempfile.TemporaryDirectory() as tmp:
    path = str(Path(tmp) / 'hera.db')
    db = dbconnect.connect(path, isolation_level=None, wal=True)
    try:
        assert db.execute('PRAGMA journal_mode').fetchone()[0].lower() == 'wal'
        assert db.execute('PRAGMA busy_timeout').fetchone()[0] == 10000
        assert db.execute('PRAGMA foreign_keys').fetchone()[0] == 1
        db.execute('CREATE TABLE t(value TEXT)')
        db.execute("INSERT INTO t VALUES ('a')")
        assert db.execute('SELECT value FROM t').fetchall() == [('a',)]
        for suffix in ('', '-wal', '-shm'):
            file = path + suffix
            assert os.path.isfile(file), f'missing {file}'
            assert stat.S_IMODE(os.stat(file).st_mode) == 0o660, file
    finally:
        db.close()

    # A plain connection still sees the committed row after WAL is checkpointed.
    check = sqlite3.connect(path)
    try:
        assert check.execute('SELECT count(*) FROM t').fetchone()[0] == 1
    finally:
        check.close()

print('dbconnect OK')
