"""Consistent SQLite connection settings for the shared panel database.

The panel and agent both use `hera.db`; WAL plus a 10 second busy timeout lets
readers continue while a writer commits and makes writers wait for each other
instead of failing immediately with SQLITE_BUSY.
"""
import os
import sqlite3

TIMEOUT = 10


def connect(path, *, timeout=TIMEOUT, readonly=False, isolation_level=None, wal=False):
    if readonly:
        db = sqlite3.connect(f'file:{path}?mode=ro', uri=True, timeout=timeout,
                             isolation_level=isolation_level)
    else:
        db = sqlite3.connect(path, timeout=timeout, isolation_level=isolation_level)
    db.execute(f'PRAGMA busy_timeout={int(timeout * 1000)}')
    if not readonly:
        db.execute('PRAGMA foreign_keys=ON')
        if wal:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA synchronous=NORMAL')
            # Force WAL/SHM creation so root-owned files are visible to the
            # hera-panel service through the shared hera-data group.
            db.execute('SELECT count(*) FROM sqlite_master').fetchone()
            for suffix in ('', '-wal', '-shm'):
                try:
                    os.chmod(f'{path}{suffix}', 0o660)
                except FileNotFoundError:
                    pass
    return db
