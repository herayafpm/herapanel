"""Journaled restore of a managed site's ext4 volume and MariaDB tables."""
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import shutil
import subprocess
import traceback

import dbextra
import siteid
from database import endpoint
from downloads import volume_lock
from siteops import ROOT, active, backup, cmd, require, restic, volume_image


def directory(name):
    return ROOT / (name + '.restore')


def maintenance(name):
    journal = directory(name) / 'journal'
    return journal.exists() and json.loads(journal.read_text())['phase'] in ('maintenance', 'cutover')


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def store(path, value):
    tmp = path.with_suffix('.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w') as out:
            fd = -1
            out.write(value)
            out.flush()
            os.fsync(out.fileno())
        tmp.replace(path)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        tmp.unlink(missing_ok=True)
        raise
    sync_dir(path.parent)


def sock_of(state):
    """The instance the site's database lives on. Journals written before dedicated instances have no `sock`."""
    return state.get('sock', endpoint)


def record(work, state, phase):
    store(work / 'journal', json.dumps(dict(state, phase=phase)))
    state['phase'] = phase


def sql(query, sock=endpoint):
    return cmd('mariadb', '--no-defaults', '--socket='+sock, '-uroot',
               '--batch', '--skip-column-names', input=query.encode()).decode().splitlines()


def ident(name):
    return '`' + name.replace('`', '``') + '`'


def tables(schema, sock=endpoint, marker=True):
    require(re.fullmatch('[a-z0-9_]+', schema), 'Nama database tidak valid.')
    rows = sql(f"""SELECT HEX(TABLE_NAME), TABLE_TYPE, COALESCE(ENGINE, '')
        FROM information_schema.TABLES WHERE TABLE_SCHEMA='{schema}'""", sock)
    result = []
    for row in rows:
        name, kind, engine = row.split('\t')
        require(kind == 'BASE TABLE' and engine == 'InnoDB',
                'Restore penuh mendukung tabel InnoDB pada profil terkelola.')
        result.append(bytes.fromhex(name).decode())
    unsupported = sql(f"""SELECT 1 FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA='{schema}'
        UNION SELECT 1 FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA='{schema}'
        UNION SELECT 1 FROM information_schema.EVENTS WHERE EVENT_SCHEMA='{schema}'
        UNION SELECT 1 FROM information_schema.KEY_COLUMN_USAGE
        WHERE (TABLE_SCHEMA='{schema}' OR REFERENCED_TABLE_SCHEMA='{schema}')
          AND REFERENCED_TABLE_SCHEMA<>TABLE_SCHEMA""", sock)
    require(not unsupported, 'Database berisi objek atau relasi lintas skema di luar profil restore.')
    if marker:
        require('lab_check' in result, 'Tabel penanda database situs tidak ditemukan.')
    return result


def stage_sql(work, state, dump):
    live, stage, old = (state[key] for key in ('name', 'stage', 'old'))
    sock = sock_of(state)
    defaults, = sql(f"""SELECT DEFAULT_CHARACTER_SET_NAME, DEFAULT_COLLATION_NAME
        FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='{live}'""", sock)
    charset, collation = defaults.split('\t')
    for value in (charset, collation):
        require(re.fullmatch('[a-zA-Z0-9_]+', value), 'Konfigurasi database tidak valid.')
    password = secrets.token_hex(24)
    account = f"'{stage}'@'localhost'"
    grant = stage.replace('_', r'\_')
    sql(f"""CREATE DATABASE `{stage}` CHARACTER SET {charset} COLLATE {collation};
        CREATE DATABASE `{old}` CHARACTER SET {charset} COLLATE {collation};
        CREATE USER {account} IDENTIFIED BY '{password}';
        GRANT SELECT, INSERT, CREATE, DROP, ALTER, INDEX, REFERENCES, LOCK TABLES
        ON `{grant}`.* TO {account};""", sock)
    settings = work / 'client.ini'
    store(settings, f'[client]\nuser={stage}\npassword={password}\nsocket={sock}\n')
    try:
        with dump.open('rb') as source:
            subprocess.run(['mariadb', '--defaults-file='+str(settings), '--binary-mode',
                            '--local-infile=0', stage], stdin=source, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, check=True, timeout=900)
    except subprocess.CalledProcessError:
        raise ValueError('Dump MariaDB gagal diimpor ke database sementara.') from None
    finally:
        settings.unlink(missing_ok=True)
        sql(f'DROP USER IF EXISTS {account}', sock)
    return tables(stage, sock)


def extra_name(prefix, token, tag):
    value = f'hera_{prefix}_{token}_{tag}'
    require(re.fullmatch(r'[a-z0-9_]{1,64}', value) is not None, 'Nama database sementara tidak valid.')
    return value


def schema_exists(schema, sock):
    require(re.fullmatch(r'[a-z0-9_]{1,64}', schema) is not None, 'Nama database tidak valid.')
    return bool(sql(f"SELECT 1 FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='{schema}'", sock))


def extra_tables(schema, sock):
    return tables(schema, sock, marker=False) if schema_exists(schema, sock) else []


def move_tables(pairs, sock):
    if not pairs:
        return
    sql('RENAME TABLE ' + ', '.join(
        f'`{source}`.{ident(table)} TO `{target}`.{ident(table)}' for source, target, table in pairs), sock)


def stage_extra(work, state, item, dump):
    sock = state['sock']
    account = 'u' + state['token']
    password = secrets.token_hex(24)
    sql(f"""CREATE DATABASE `{item['stage']}` CHARACTER SET {item['charset']} COLLATE {item['collation']};
        CREATE USER '{account}'@'localhost' IDENTIFIED BY '{password}';
        GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, DROP, ALTER, INDEX, REFERENCES, LOCK TABLES, CREATE TEMPORARY TABLES
        ON `{item['stage']}`.* TO '{account}'@'localhost';""", sock)
    settings = work / 'extra-client.ini'
    store(settings, f'[client]\nuser={account}\npassword={password}\nsocket={sock}\n')
    try:
        with dump.open('rb') as source:
            subprocess.run(['mariadb', '--defaults-file=' + str(settings), '--binary-mode',
                            '--local-infile=0', item['stage']], stdin=source, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, check=True, timeout=900)
    except (OSError, subprocess.SubprocessError):
        raise ValueError('Dump database tambahan gagal diimpor ke database sementara.') from None
    finally:
        settings.unlink(missing_ok=True)
        sql(f"DROP USER IF EXISTS '{account}'@'localhost';", sock)
    return extra_tables(item['stage'], sock)


def swap_extras(state):
    sock, name = state['sock'], state['name']
    incoming = state.get('extras_incoming', [])
    outgoing = state.get('extras_outgoing', [])
    outgoing_map = {item['schema']: item for item in outgoing}
    incoming_map = {item['schema']: item for item in incoming}
    for item in outgoing:
        old, live = item['old'], item['schema']
        sql(f"CREATE DATABASE `{old}` CHARACTER SET {item['charset']} COLLATE {item['collation']};", sock)
        if schema_exists(live, sock):
            move_tables([(live, old, table) for table in extra_tables(live, sock)], sock)
        item['moved_out'] = True
    for item in incoming:
        live, stage = item['schema'], item['stage']
        if schema_exists(live, sock):
            require(not extra_tables(live, sock), 'Database tambahan masih berisi tabel saat pemulihan.')
            sql(f"DROP DATABASE `{live}`;", sock)
        sql(f"CREATE DATABASE `{live}` CHARACTER SET {item['charset']} COLLATE {item['collation']};", sock)
        move_tables([(stage, live, table) for table in extra_tables(stage, sock)], sock)
        item['moved_in'] = True
        dbextra.grant(name, live, sock)
    for item in outgoing:
        if item['schema'] in incoming_map:
            continue
        live = item['schema']
        if schema_exists(live, sock):
            require(not extra_tables(live, sock), 'Database tambahan masih berisi tabel saat pemulihan.')
            sql(f"DROP DATABASE `{live}`;", sock)
        try:
            sql(f"REVOKE ALL PRIVILEGES ON `{live}`.* FROM '{name}'@'localhost';", sock)
        except ValueError:
            pass
    dbextra.write_state(name, [dbextra.suffix_of(name, item['schema']) for item in incoming])
    state['extras_swapped'] = True


def reverse_extras(state):
    sock, name = state['sock'], state['name']
    incoming = state.get('extras_incoming', [])
    outgoing = state.get('extras_outgoing', [])
    outgoing_map = {item['schema']: item for item in outgoing}
    for item in incoming:
        live = item['schema']
        if item.get('moved_in'):
            if schema_exists(live, sock):
                sql(f"DROP DATABASE `{live}`;", sock)
            item['moved_in'] = False
        elif live not in outgoing_map and schema_exists(live, sock):
            sql(f"DROP DATABASE `{live}`;", sock)
    for item in outgoing:
        if not item.get('moved_out'):
            continue
        live, old = item['schema'], item['old']
        if schema_exists(live, sock):
            require(not extra_tables(live, sock), 'Database tambahan tidak dapat dikembalikan.')
            sql(f"DROP DATABASE `{live}`;", sock)
        sql(f"CREATE DATABASE `{live}` CHARACTER SET {item['charset']} COLLATE {item['collation']};", sock)
        if schema_exists(old, sock):
            move_tables([(old, live, table) for table in extra_tables(old, sock)], sock)
            sql(f"DROP DATABASE `{old}`;", sock)
        item['moved_out'] = False
        dbextra.grant(name, live, sock)
    for item in incoming:
        if item['schema'] not in outgoing_map:
            try:
                sql(f"REVOKE ALL PRIVILEGES ON `{item['schema']}`.* FROM '{name}'@'localhost';", sock)
            except ValueError:
                pass
    dbextra.write_state(name, state.get('extras_state_before', []))
    state['extras_swapped'] = False


def swap(state, *, reverse=False):
    live, stage, old = (state[key] for key in ('name', 'stage', 'old'))
    def moves(names, source, target):
        return [f'`{source}`.{ident(name)} TO `{target}`.{ident(name)}' for name in names]
    incoming = state['incoming'] + [state['marker']]
    if reverse:
        pairs = moves(incoming, live, stage) + moves(state['outgoing'], old, live)
    else:
        pairs = moves(state['outgoing'], live, old) + moves(incoming, stage, live)
    # MariaDB executes the entire InnoDB rename as one atomic DDL statement.
    sql('RENAME TABLE ' + ', '.join(pairs), sock_of(state))


def mounted_stage(work):
    return work / 'mount'


def remap_owners(root, uid, gid, chown=None):
    """Give the restored tree to the target site account; numeric owners can differ across hosts."""
    chown = chown or os.lchown
    for current, dirs, files in os.walk(root, followlinks=False):
        if current == os.fspath(root) and 'lost+found' in dirs:
            dirs.remove('lost+found')
        chown(current, uid, gid)
        for entry in [*dirs, *files]:
            chown(os.path.join(current, entry), uid, gid)


def stage_volume(work, site, state, source, size):
    mount = mounted_stage(work)
    mount.mkdir()
    image = work / 'candidate.ext4'
    cmd('truncate', '-s', str(size), image)
    cmd('mkfs.ext4', '-q', '-m', '0', '-F', image)
    cmd('mount', '-o', 'loop,nodev,nosuid,noexec', image, mount)
    try:
        require(source.is_dir() and not source.is_symlink(), 'Volume snapshot tidak ditemukan.')
        release = state['release']
        if release:
            root = source / ('.hera-releases/' + release)
            require((root / 'index.php').is_file() and (root / 'index.php').resolve().is_relative_to(source),
                    'Entry point rilis tidak ditemukan dalam snapshot.')
        require(not source.stat().st_mode & 0o022, 'Izin akar volume snapshot tidak valid.')
        cmd('cp', '-a', '--reflink=auto', '--', str(source) + '/.', mount, timeout=1800)
        user = pwd.getpwnam(site['linux_user'])
        # Numeric UIDs can differ on another host; map restored ownership to the target site account.
        remap_owners(mount, user.pw_uid, user.pw_gid)
        os.chown(mount, user.pw_uid, user.pw_gid)
        mount.chmod(0o700)
    finally:
        cmd('umount', mount)


def pointer(name, suffix, value):
    path = ROOT / (name + suffix)
    if value is None:
        path.unlink(missing_ok=True)
        sync_dir(ROOT)
    else:
        store(path, value)


def mount_unit(site):
    return cmd('systemd-escape', '--path', '--suffix=mount', site['volume']).decode().strip()


def lock_account(name, sock=endpoint):
    sql(f"ALTER USER '{name}'@'localhost' ACCOUNT LOCK", sock)
    sql(f"KILL USER '{name}'", sock)


def unlock_account(name, sock=endpoint):
    sql(f"ALTER USER '{name}'@'localhost' ACCOUNT UNLOCK", sock)


def cleanup(work, state):
    stage, old = state['stage'], state['old']
    sock = sock_of(state)
    sql(f"DROP USER IF EXISTS '{stage}'@'localhost'; DROP DATABASE IF EXISTS `{stage}`; DROP DATABASE IF EXISTS `{old}`;", sock)
    for item in [*state.get('extras_incoming', []), *state.get('extras_outgoing', [])]:
        for key in ('stage', 'old'):
            schema = item.get(key)
            if isinstance(schema, str) and re.fullmatch(r'[a-z0-9_]{1,64}', schema):
                sql(f"DROP DATABASE IF EXISTS `{schema}`;", sock)
    mount = mounted_stage(work)
    if mount.is_mount():
        cmd('umount', mount)
    # Rename out of the active journal path before recursively removing files.
    garbage = work.with_suffix('.restore-clean')
    if garbage.exists():
        shutil.rmtree(garbage)
    work.rename(garbage)
    sync_dir(ROOT)
    shutil.rmtree(garbage)


def rollback(work, state, site, row, routes, stop, setup, probe):
    name = state['name']
    routes()
    stop(site)
    sock = sock_of(state)
    lock_account(name, sock)
    if state['phase'] == 'cutover':
        marker = state['marker']
        if sql(f"SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA='{name}' AND TABLE_NAME='{marker}'", sock):
            swap(state, reverse=True)
        extras = [*state.get('extras_incoming', []), *state.get('extras_outgoing', [])]
        if extras and (state.get('extras_swapped') or any(item.get('moved_in') or item.get('moved_out') for item in extras)):
            reverse_extras(state)
        unit = mount_unit(site)
        cmd('systemctl', 'stop', unit)
        image = ROOT / (name + '.ext4')
        saved = work / 'original.ext4'
        if saved.stat().st_ino != image.stat().st_ino:
            link = work / 'rollback.ext4'
            link.unlink(missing_ok=True)
            os.link(saved, link)
            link.replace(image)
            sync_dir(ROOT)
        cmd('systemctl', 'start', unit)
        pointer(name, '.release', state['release_before'])
        pointer(name, '.previous', state['previous_before'])
    unlock_account(name, sock)
    if not row['stopped']:
        setup(site, row)
        routes(site, state['token'])
        probe(site, state['token'])
    record(work, state, 'rolled_back')
    routes()


def finish(work, state):
    if state['phase'] == 'committed':
        sql(f"DROP TABLE IF EXISTS `{state['name']}`.`{state['marker']}`", sock_of(state))
    cleanup(work, state)


def restore(site, current, job, data, auth, routes, stop, setup, probe):
    snap = data.get('snapshot')
    require(isinstance(snap, str) and re.fullmatch('[a-f0-9]{64}', snap), 'Snapshot tidak valid.')
    name = site['linux_user']
    image, _ = volume_image(site)
    work = directory(name)
    require(not work.exists(), 'Ada pemulihan yang masih memerlukan pemulihan otomatis oleh agen.')
    token = secrets.token_hex(12)
    state = dict(name=name, token=token, stage='hera_stage_'+token, old='hera_old_'+token,
                 marker='hera_restore_'+token, job=job['id'], sock=site.get('dbsock', endpoint))
    work.mkdir(mode=0o700)
    record(work, state, 'staging')
    try:
        snapshot, = json.loads(restic(name, 'snapshots', '--json', snap))
        paths = snapshot['paths']
        volume = site['volume']
        extras = [p for p in paths if re.fullmatch(str(ROOT) + r'/tmp[a-zA-Z0-9_]+', p)]
        require(set(paths) == {volume, *extras} and len(extras) == 1 and name in snapshot['tags'],
                'Snapshot bukan cadangan lengkap situs ini.')
        size = json.loads(restic(name, 'stats', '--mode', 'restore-size', '--json', snap))['total_size']
        require(shutil.disk_usage(work).free > 2 * size + 64 * 1024**2,
                'Ruang host tidak cukup untuk menyiapkan restore.')
        target = work / 'snapshot'
        restic(name, 'restore', snap, '--sparse', '--verify', '--target', target, timeout=1800)
        metadata = target / extras[0].lstrip('/')
        require(all(p.is_file() and not p.is_symlink() for p in
                    (metadata/'site.json', metadata/'database.sql')), 'Metadata atau dump snapshot tidak lengkap.')
        saved = json.loads((metadata/'site.json').read_text())
        version = saved.pop('release', '')
        extras_saved = saved.pop('extras', [])
        require(siteid.same(saved, site) and isinstance(version, str) and
                (not version or re.fullmatch('[a-f0-9]{40}-[a-f0-9]{10}', version)),
                'Identitas situs atau versi snapshot tidak cocok.')
        require(isinstance(extras_saved, list) and len(extras_saved) <= dbextra.MAX_DATABASES,
                'Metadata database tambahan tidak valid.')
        incoming = []
        for index, item in enumerate(extras_saved):
            require(isinstance(item, dict) and set(item) == {'schema', 'charset', 'collation'},
                    'Metadata database tambahan tidak valid.')
            schema = item['schema']
            dbextra.suffix_of(name, schema)
            require(all(isinstance(other['schema'], str) and other['schema'] != schema for other in incoming),
                    'Metadata database tambahan duplikat.')
            charset, collation = item['charset'], item['collation']
            require(all(isinstance(value, str) and re.fullmatch('[A-Za-z0-9_]{1,64}', value)
                        for value in (charset, collation)), 'Metadata database tambahan tidak valid.')
            filename = 'extra-' + schema + '.sql'
            extra_dump = metadata / filename
            require(extra_dump.is_file() and not extra_dump.is_symlink(), 'Dump database tambahan tidak lengkap.')
            incoming.append(dict(schema=schema, charset=charset, collation=collation,
                                 stage=extra_name('xs', token, str(index)), old=extra_name('xo', token, str(index)),
                                 dump=filename, moved_in=False))
        state['release'] = version
        state['extras_incoming'] = incoming
        state['extras_outgoing'] = []
        record(work, state, 'staging')
        stage_volume(work, site, state, target / volume.lstrip('/'), image.stat().st_size)
        state['incoming'] = stage_sql(work, state, metadata/'database.sql')
        for item in incoming:
            stage_extra(work, state, item, metadata / item['dump'])
        shutil.rmtree(target)
        sql(f"CREATE TABLE `{state['stage']}`.`{state['marker']}` (id INT) ENGINE=InnoDB", state['sock'])
        try:
            with volume_lock(name, exclusive=True):
                activate(work, state, site, current, auth, routes, stop, setup, probe, image)
        except BlockingIOError:
            raise ValueError('Unduhan situs masih berlangsung. Coba restore lagi setelah unduhan selesai.') from None
    except Exception:
        if state['phase'] == 'staging':
            finish(work, state)
        raise
    try:
        finish(work, state)
    except Exception:
        traceback.print_exc()
        return dict(snapshot=snap, message='Situs dipulihkan. Pembersihan menunggu agen dimulai ulang.')
    return dict(snapshot=snap, before=state['before'], message='Situs dan MariaDB dipulihkan. Snapshot sebelum restore tersimpan.')


def activate(work, state, site, current, auth, routes, stop, setup, probe, image):
    name = state['name']
    auth()
    state['release_before'] = active(name) if (ROOT/(name+'.release')).exists() else None
    previous = ROOT / (name + '.previous')
    state['previous_before'] = previous.read_text() if previous.exists() else None
    record(work, state, 'maintenance')
    try:
        routes()
        stop(site)
        lock_account(name, state['sock'])
        state['outgoing'] = tables(name, state['sock'])
        state['extras_state_before'] = dbextra.load(name)
        incoming_map = {item['schema']: item for item in state.get('extras_incoming', [])}
        extras_outgoing = []
        for index, schema in enumerate(dbextra.names(name)):
            charset, collation = dbextra.encoding(schema, state['sock'])
            old = incoming_map[schema]['old'] if schema in incoming_map else extra_name('xo', state['token'], f'o{index}')
            extras_outgoing.append(dict(schema=schema, charset=charset, collation=collation,
                                        old=old, moved_out=False))
        state['extras_outgoing'] = extras_outgoing
        state['before'] = backup(site, copy_external=False, timeout=1800)['snapshot']
        os.link(image, work / 'original.ext4')
        row = auth()
        record(work, state, 'cutover')
        unit = mount_unit(site)
        cmd('systemctl', 'stop', unit)
        (work / 'candidate.ext4').replace(image)
        sync_dir(ROOT)
        cmd('systemctl', 'start', unit)
        swap(state)
        if state.get('extras_incoming') or state.get('extras_outgoing'):
            swap_extras(state)
            record(work, state, 'cutover')
        pointer(name, '.release', state['release'] or None)
        pointer(name, '.previous', None)
        unlock_account(name, state['sock'])
        setup(site, row)
        routes(site, state['token'])
        probe(site, state['token'])
        auth()
        record(work, state, 'committed')
        routes()
    except Exception:
        traceback.print_exc()
        try:
            # A failed public reload still has the original data available.
            if state['phase'] == 'committed':
                record(work, state, 'cutover')
            rollback(work, state, site, current(), routes, stop, setup, probe)
        except Exception:
            traceback.print_exc()
            raise ValueError('Rollback belum selesai. Periksa jurnal hera-agent.') from None
        try:
            finish(work, state)
        except Exception:
            traceback.print_exc()
        raise ValueError('Restore gagal. File dan MariaDB sebelumnya sudah dipulihkan.') from None


def recover(site, row, routes, stop, setup, probe):
    name = site['linux_user']
    work = directory(name)
    garbage = work.with_suffix('.restore-clean')
    if garbage.exists():
        shutil.rmtree(garbage)
    if not work.exists():
        return
    journal = work / 'journal'
    if not journal.exists():
        # The agent had not started staging any resources.
        shutil.rmtree(work)
        return
    state = json.loads(journal.read_text())
    with volume_lock(name, exclusive=True):
        if maintenance(name):
            rollback(work, state, site, row, routes, stop, setup, probe)
        elif state['phase'] in ('committed', 'rolled_back'):
            routes()
        finish(work, state)
        return state
