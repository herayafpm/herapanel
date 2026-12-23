"""Postfix policy service for authenticated submission on the internal pilot."""
import sqlite3
import sys
import time

WINDOW = 60
LIMIT = 10
TIMEOUT = 10
DATABASE = '/var/lib/hera-mail/rate/submission.sqlite'


def policy(fields, db):
    username = fields.get('sasl_username', '').lower()
    if fields.get('protocol_state') != 'END-OF-MESSAGE' or not username:
        return 'DUNNO'
    count = int(fields.get('recipient_count', '0'))
    if not 1 <= count <= LIMIT:
        return '451 4.7.1 Invalid recipient count'
    now = int(time.time())
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('DELETE FROM deliveries WHERE time<=?', (now - WINDOW,))
        used, = db.execute('SELECT COALESCE(SUM(recipients), 0) FROM deliveries WHERE sender=?',
                           (username,)).fetchone()
        if used + count > LIMIT:
            return '451 4.7.1 Mailbox submission rate limit, retry later'
        db.execute('INSERT INTO deliveries VALUES (?, ?, ?)', (username, now, count))
    return 'DUNNO'


def main():
    with sqlite3.connect(DATABASE, timeout=TIMEOUT) as db:
        db.execute(f'PRAGMA busy_timeout={TIMEOUT * 1000}')
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA synchronous=NORMAL')
        db.execute('CREATE TABLE IF NOT EXISTS deliveries (sender TEXT, time INTEGER, recipients INTEGER)')
        fields = {}
        for line in sys.stdin:
            line = line.rstrip('\r\n')
            if line:
                key, separator, value = line.partition('=')
                if separator:
                    fields[key] = value
                continue
            try:
                action = policy(fields, db)
            except (sqlite3.Error, ValueError):
                action = '451 4.7.1 Send policy unavailable'
            print(f'action={action}\n', flush=True)
            fields.clear()


if __name__ == '__main__':
    main()
