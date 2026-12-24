"""Move every database of one hosting account between the shared MariaDB and the account's dedicated instance.

Runs as root, once per account, with all the account's sites reserved (see workpool). The move copies with a dump
and verifies every table (row count and CHECKSUM TABLE) before anything switches. The switch is one SQLite
transaction in the panel database (`dbmodes.actual` and the owner's sites queued); the normal reconcile then
rewrites each site's sandbox to bind the new socket. Before that point a failure only unlocks the old accounts and
drops the partial copy. The old copy is kept, locked, until an admin discards it.
"""
import re
import shutil
import subprocess
import tempfile
import traceback
from pathlib import Path

import database
import dbextra
import dbusers
import siteops
from siterestore import ident, lock_account, sql, tables, unlock_account

NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')

# Fixed sentences: the panel shows them as they are and the UI translates them.
MESSAGES = {
    'instance': 'Pemindahan database gagal: instance tujuan tidak bisa disiapkan. Data semula tidak diubah.',
    'stop': 'Pemindahan database gagal: situs tidak bisa dihentikan. Data semula tidak diubah.',
    'copy': 'Pemindahan database gagal saat menyalin data. Data semula tidak diubah.',
    'verify': 'Pemindahan database dibatalkan: isi salinan berbeda dari sumber. Data semula tidak diubah.',
    'switch': 'Pemindahan database gagal saat menyimpan hasilnya. Data semula tidak diubah.',
    'interrupted': 'Pemindahan database terputus. Data semula tidak diubah; ajukan lagi.',
    'discard': 'Salinan lama gagal dihapus. Coba lagi.',
}


class MoveError(Exception):
    def __init__(self, step):
        super().__init__(step)
        self.step = step


def sites_of(db, query, descriptor, owner):
    return [descriptor(r) for r in db.execute(query + ' WHERE s.owner=? ORDER BY s.id', (owner,))]


def present(sock, name):
    if not NAME.fullmatch(name):
        raise ValueError('Unexpected site name')
    return bool(sql(f"SELECT 1 FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='{name}'", sock))


def fingerprint(sock, schema):
    """Row count and checksum of every table. Raises for anything the dump profile does not cover."""
    result = {}
    for table in tables(schema, sock):
        full = f'`{schema}`.{ident(table)}'
        count, = sql(f'SELECT COUNT(*) FROM {full}', sock)
        row, = sql(f'CHECKSUM TABLE {full}', sock)
        result[table] = (count, row.split('\t')[-1])
    return result


def copy(name, src, dst, work, timeout=1800):
    if src == dst:
        raise ValueError('Source and target are the same instance')
    # Anything in the target under this name is a leftover (an earlier attempt or an old copy): the source is the truth.
    sql(f"DROP DATABASE IF EXISTS `{name}`;", dst)
    database.grant_sites([name], dst)
    unlock_account(name, dst)
    dump = work / (name + '.sql')
    with dump.open('wb') as out:
        subprocess.run(['mariadb-dump', '--no-defaults', '--socket=' + src, '--single-transaction', '--quick',
                        '--skip-lock-tables', name], stdout=out, check=True, timeout=timeout)
    with dump.open('rb') as source:
        subprocess.run(['mariadb', '--no-defaults', '--socket=' + dst, '-uroot', '--binary-mode',
                        '--local-infile=0', name], stdin=source, stdout=subprocess.DEVNULL, check=True, timeout=timeout)
    dump.unlink()


def fail(db, owner, key):
    db.execute("UPDATE dbmodes SET state='failed',message=? WHERE owner=? AND state='running'", (MESSAGES[key], owner))


def move(db, owner, query, descriptor, stop, routes, root=None):
    """Switch the account to the instance its `wanted` mode names. The caller has already set state='running'."""
    row = db.execute('SELECT * FROM dbmodes WHERE owner=?', (owner,)).fetchone()
    wanted, actual = row['wanted'], row['actual']
    if wanted == actual:
        db.execute("UPDATE dbmodes SET state='idle' WHERE owner=?", (owner,))
        return
    src, dst = database.sock_for(actual, owner), database.sock_for(wanted, owner)
    sites = sites_of(db, query, descriptor, owner)
    work = Path(tempfile.mkdtemp(prefix='dbmove-', dir=root or siteops.ROOT))
    step, locked, copied = 'instance', [], []
    copied_extra = []
    try:
        # Both instances must be up; the dedicated one is the source or the target.
        database.ensure_dedicated(owner, row['ram'])
        step = 'stop'
        db.execute("UPDATE deployments SET state='queued' WHERE state IN ('ready','stopped','failed') "
                   "AND site IN (SELECT id FROM sites WHERE owner=?)", (owner,))
        routes()
        for site in sites:
            stop(site)
        # A site that was never installed has no database yet; setup creates it on the new instance.
        names = [site['linux_user'] for site in sites if present(src, site['linux_user'])]
        extra_schemas = {}
        for name in names:
            extras = [schema for schema in dbextra.names(name) if dbextra.present(src, schema)]
            if extras:
                extra_schemas[name] = extras
        step = 'copy'
        for name in names:
            lock_account(name, src)
            locked.append(name)
        before = {name: fingerprint(src, name) for name in names}
        before_extra = {schema: dbextra.fingerprint(src, schema)
                        for schemas in extra_schemas.values() for schema in schemas}
        for name in names:
            copied.append(name)
            copy(name, src, dst, work)
            for schema in extra_schemas.get(name, []):
                copied_extra.append((name, schema))
                dbextra.copy(name, schema, src, dst, work)
        for name in names:
            dbusers.copy_users(name, src, dst)
        step = 'verify'
        for name in names:
            if fingerprint(dst, name) != before[name]:
                raise ValueError('Copy differs from the source: ' + name)
        for schema, expected in before_extra.items():
            if dbextra.fingerprint(dst, schema) != expected:
                raise ValueError('Extra database copy differs from the source: ' + schema)
        step = 'switch'
        db.execute('BEGIN IMMEDIATE')
        try:
            changed = db.execute("UPDATE dbmodes SET actual=?,leftover=?,state='idle',message='' "
                                 "WHERE owner=? AND state='running' AND wanted=? AND actual=?",
                                 (wanted, actual, owner, wanted, actual)).rowcount
            if changed != 1:
                raise ValueError('The request changed during the move')
            db.execute("UPDATE deployments SET state='queued' WHERE state IN ('ready','stopped','failed') "
                       "AND site IN (SELECT id FROM sites WHERE owner=?)", (owner,))
            db.execute('COMMIT')
        except BaseException:
            db.execute('ROLLBACK')
            raise
    except Exception:
        traceback.print_exc()
        for name in locked:
            try:
                unlock_account(name, src)
            except Exception:
                traceback.print_exc()
        for name in copied:
            try:
                sql(f"DROP DATABASE IF EXISTS `{name}`;", dst)
                dbusers.drop_all(name, dst)
            except Exception:
                traceback.print_exc()
        for _, schema in copied_extra:
            try:
                dbextra.sql(f"DROP DATABASE IF EXISTS `{schema}`;\n", dst)
            except Exception:
                traceback.print_exc()
        fail(db, owner, step)
        return False
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if actual == 'Dedicated':
        try:
            database.retire_dedicated(owner)
        except Exception:
            traceback.print_exc()
    return True


def discard(db, owner, query, descriptor):
    """Delete the old copy. Never touches the instance the sites use now."""
    row = db.execute('SELECT * FROM dbmodes WHERE owner=?', (owner,)).fetchone()
    leftover = row['leftover']
    try:
        if leftover not in ('Shared', 'Dedicated') or leftover == row['actual']:
            raise ValueError('Nothing to discard')
        if leftover == 'Dedicated':
            database.remove_dedicated(owner)
        else:
            for site in sites_of(db, query, descriptor, owner):
                name = site['linux_user']
                if not NAME.fullmatch(name):
                    raise ValueError('Unexpected site name')
                sql(f"DROP DATABASE IF EXISTS `{name}`; DROP USER IF EXISTS '{name}'@'localhost';", database.endpoint)
                dbusers.drop_all(name, database.endpoint)
                dbextra.drop_all(name, database.endpoint)
    except Exception:
        traceback.print_exc()
        db.execute("UPDATE dbmodes SET state='failed',message=?,discard=0 WHERE owner=?", (MESSAGES['discard'], owner))
        return False
    db.execute("UPDATE dbmodes SET leftover=NULL,discard=0,state='idle',message='' WHERE owner=?", (owner,))
    db.execute("DELETE FROM dbmodes WHERE owner=? AND wanted='Shared' AND actual='Shared' AND leftover IS NULL", (owner,))
    return True


def recover(db, query, descriptor):
    """After an agent restart: a move that was cut short never switched anything, so unlock the old accounts."""
    for row in db.execute("SELECT * FROM dbmodes WHERE state='running'").fetchall():
        owner = row['owner']
        try:
            if row['actual'] == 'Dedicated':
                database.ensure_dedicated(owner, row['ram'])
            src = database.sock_for(row['actual'], owner)
            for site in sites_of(db, query, descriptor, owner):
                if present(src, site['linux_user']):
                    unlock_account(site['linux_user'], src)
        except Exception:
            traceback.print_exc()
        fail(db, owner, 'interrupted')
    # The switch committed but the old dedicated instance was not stopped yet.
    for row in db.execute("SELECT owner FROM dbmodes WHERE actual='Shared' AND leftover='Dedicated'").fetchall():
        try:
            database.retire_dedicated(row['owner'])
        except Exception:
            traceback.print_exc()
