"""Optional integration: move site databases between two temporary MariaDB instances.

Run as root on Linux with MariaDB and Restic installed. Both servers use private
temporary sockets and --skip-networking; no system services or site data are used.
"""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time

if os.geteuid() != 0:
    raise SystemExit('Run as root to start the disposable MariaDB instances.')

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import agent
import database
import dbextra
import dbmove
import dbusers
import siteops
import siterestore


def start_instance(root, name):
    data = root / name
    data.mkdir()
    subprocess.run(['mariadb-install-db', '--no-defaults', '--user=root', '--skip-test-db',
                    f'--datadir={data}'], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=True)
    sock = root / (name + '.sock')
    server = subprocess.Popen(['mariadbd', '--no-defaults', '--user=root', '--skip-networking',
                               '--innodb-buffer-pool-size=16M', f'--socket={sock}',
                               f'--datadir={data}', f'--pid-file={root / (name + ".pid")}'],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(120):
            if server.poll() is not None:
                raise RuntimeError(f'{name} exited during startup')
            if sock.is_socket():
                ready = subprocess.run(['mariadb', '--no-defaults', '--socket=' + str(sock), '-uroot',
                                        '-N', '-e', 'SELECT 1'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if ready.returncode == 0:
                    return server, str(sock)
            time.sleep(.25)
        raise TimeoutError(f'{name} did not start')
    except BaseException:
        server.terminate()
        server.wait(timeout=20)
        raise


with tempfile.TemporaryDirectory(prefix='hera-dbmove-test-') as temp:
    root = Path(temp)
    os.environ['RESTIC_CACHE_DIR'] = str(root / 'restic-cache')
    servers = []
    try:
        shared_server, shared = start_instance(root, 'shared')
        servers.append(shared_server)
        dedicated_server, dedicated = start_instance(root, 'dedicated')
        servers.append(dedicated_server)
        allowed = {shared, dedicated}
        real_cmd = siterestore.cmd

        def guarded_cmd(*args, **kwargs):
            if args and args[0] == 'mariadb':
                assert any(arg == '--socket=' + sock for sock in allowed for arg in args)
            return real_cmd(*args, **kwargs)

        siterestore.cmd = guarded_cmd
        database.sock_for = lambda mode, owner: shared if mode == 'Shared' else dedicated
        database.ensure_dedicated = lambda owner, ram: dedicated
        database.retire_dedicated = lambda owner: None
        siteops.ROOT = root
        siteops.BACKUPS = root / 'backups'
        siteops.CONFIG = root / 'config'
        siteops.CONFIG.mkdir()
        dbextra.ROOT = root

        agent.dbpath = str(root / 'panel.sqlite')
        db = agent.connect()
        db.executescript((Path(__file__).resolve().parents[1] / 'src' / 'schema.sql').read_text())
        db.executescript("""INSERT INTO users(id,name,role,digest) VALUES
          (1,'admin','admin','-'),(2,'customer','customer','-'),(3,'other','customer','-');
          INSERT INTO plans(id,manager,name,slots,disk) VALUES(1,1,'test',10,100);
          INSERT INTO subscriptions(uid,plan) VALUES(2,1),(3,1);
          INSERT INTO sites(id,domain,owner,app,mode) VALUES
          (1,'one.example',2,'PHP','Native'),(2,'two.example',2,'PHP','Native'),
          (3,'other.example',3,'PHP','Native');
          INSERT INTO deployments(site,cpu,ram,disk,tasks,state) VALUES
          (1,50,256,1,32,'ready'),(2,50,256,1,32,'ready'),(3,50,256,1,32,'ready');
          INSERT INTO dbmodes(owner,wanted,actual,ram,state) VALUES(2,'Dedicated','Shared',256,'running');""")
        names = ['hp_panel_1', 'hp_panel_2', 'hp_panel_3']
        database.grant_sites(names, shared)
        for index, name in enumerate(names):
            siterestore.sql(f"INSERT INTO `{name}`.lab_check VALUES ({index + 1}, 'original')", shared)
        siterestore.sql('CREATE TABLE `hp_panel_1`.`Café` (id INT PRIMARY KEY) ENGINE=InnoDB', shared)
        extra = dbextra.full_name('hp_panel_1', 'shop')
        siterestore.sql(f"CREATE DATABASE `{extra}` CHARACTER SET utf8mb4; "
                        f"CREATE TABLE `{extra}`.items (id INT PRIMARY KEY, marker VARCHAR(32)) ENGINE=InnoDB; "
                        f"INSERT INTO `{extra}`.items VALUES (1, 'extra-original');", shared)
        dbextra.grant('hp_panel_1', extra, shared)
        dbextra.write_state('hp_panel_1', ['shop'])
        move_site = {'linux_user': 'hp_panel_1', 'database': 'hp_panel_1', 'dbsock': shared}
        dbusers.save(move_site, {'suffix': 'app', 'password': 'Sandi-Move-123!', 'privilege': 'write',
                                 'extras': [{'suffix': 'shop', 'privilege': 'read'}]})

        stopped = []
        assert dbmove.move(db, 2, agent.query, agent.descriptor, lambda site: stopped.append(site['linux_user']),
                           lambda: None, root=root)
        assert set(stopped) == {'hp_panel_1', 'hp_panel_2'}
        assert db.execute('SELECT actual,leftover,state FROM dbmodes WHERE owner=2').fetchone()[:] == ('Dedicated', 'Shared', 'idle')
        for index, name in enumerate(names[:2]):
            assert siterestore.sql(f'SELECT id,marker FROM `{name}`.lab_check', dedicated) == [f'{index + 1}\toriginal']
        assert not dbmove.present(dedicated, 'hp_panel_3')
        assert siterestore.sql('SELECT id,marker FROM `hp_panel_3`.lab_check', shared) == ['3\toriginal']
        assert siterestore.sql(f'SELECT id,marker FROM `{extra}`.items', dedicated) == ['1\textra-original']
        assert dbextra.present(shared, extra)
        expected_users = [dict(name='hp_panel_1_app', suffix='app', privilege='write',
                               extras=[{'suffix': 'shop', 'privilege': 'read'}])]
        assert dbusers.list_users(dict(move_site, dbsock=dedicated)) == expected_users

        siterestore.sql("UPDATE `hp_panel_1`.lab_check SET marker='dedicated-only'", dedicated)
        siterestore.sql(f"UPDATE `{extra}`.items SET marker='extra-dedicated'", dedicated)
        site = agent.descriptor(db.execute(agent.query + ' WHERE d.site=1').fetchone())
        inspection = siteops.inspect_database(site)
        assert inspection['present'] and inspection['tables'] >= 1 and inspection['bytes'] >= 0
        assert any(item['name'] == 'lab_check' and item['kind'] == 'table' for item in inspection['items'])
        assert any(item['name'] == 'Café' and item['kind'] == 'table' for item in inspection['items'])
        # Drive a real queued agent operation with a live session and the temporary socket.
        # Mount verification is stubbed because this fixture only tests the database path.
        siterestore.ROOT = root
        siteops.check_volume = lambda unused: None
        db.execute("UPDATE deployments SET state='ready' WHERE site=1")
        for actor in (2, 3):
            db.execute('INSERT INTO sessions(digest,user_id,expires) VALUES(?,?,?)',
                       (f'fixture-session-{actor}', actor, int(time.time()) + 600))
        def queued(actor, payload='{}'):
            db.execute("INSERT INTO operations(site,actor,session,generation,kind,payload) VALUES(1,?,?,1,'database_inspect',?)",
                       (actor, f'fixture-session-{actor}', payload))
            job = siteops.claim(db)
            assert job is not None
            siteops.execute(db, job, agent.query, agent.descriptor, lambda *_: None, lambda *_: None)
            return db.execute('SELECT state,result FROM operations WHERE id=?', (job['id'],)).fetchone()
        state, result = queued(2)
        assert state == 'done' and any(item['name'] == 'Café' for item in json.loads(result)['items'])
        state, result = queued(3)
        assert state == 'error' and 'items' not in json.loads(result)
        state, result = queued(2, '{"database":"hp_panel_3"}')
        assert state == 'error' and 'items' not in json.loads(result)
        db.execute("INSERT INTO operations(site,actor,session,generation,kind,payload) VALUES(1,2,'fixture-session-2',1,'database_inspect','{}')")
        db.execute("DELETE FROM sessions WHERE digest='fixture-session-2'")
        assert siteops.claim(db) is None
        missing = dict(site, linux_user='hp_panel_99', database='hp_panel_99')
        assert siteops.inspect_database(missing) == {'present': False, 'tables': 0, 'bytes': 0, 'items': [], 'truncated': False}
        try:
            siteops.inspect_database(dict(site, database='hp_panel_3'))
        except ValueError:
            pass
        else:
            raise AssertionError('inspection accepted a different schema')
        volume = root / 'volume'
        volume.mkdir()
        (volume / 'index.php').write_text('temporary')
        site['volume'] = str(volume)
        snapshot = siteops.backup(site, copy_external=False)['snapshot']
        info, = json.loads(siteops.restic('hp_panel_1', 'snapshots', '--json', snapshot))
        metadata = next(item for item in info['paths'] if item != str(volume))
        dump = siteops.restic('hp_panel_1', 'dump', snapshot, metadata + '/database.sql')
        assert b'dedicated-only' in dump
        # Verify the snapshot dump imports into a separate disposable schema.
        siterestore.sql('CREATE DATABASE `fixture_restore` CHARACTER SET utf8mb4', dedicated)
        subprocess.run(['mariadb', '--no-defaults', '--socket=' + dedicated, '-uroot', '--binary-mode',
                        '--local-infile=0', 'fixture_restore'], input=dump, stdout=subprocess.DEVNULL, check=True)
        assert siterestore.sql('SELECT id,marker FROM `fixture_restore`.lab_check', dedicated) == ['1\tdedicated-only']
        assert 'Café' in siterestore.tables('fixture_restore', dedicated)
        siterestore.sql('DROP DATABASE `fixture_restore`', dedicated)

        db.execute("UPDATE dbmodes SET wanted='Shared',state='running' WHERE owner=2")
        assert dbmove.move(db, 2, agent.query, agent.descriptor, lambda site: None, lambda: None, root=root)
        assert db.execute('SELECT actual,leftover,state FROM dbmodes WHERE owner=2').fetchone()[:] == ('Shared', 'Dedicated', 'idle')
        assert siterestore.sql('SELECT id,marker FROM `hp_panel_1`.lab_check', shared) == ['1\tdedicated-only']
        assert siterestore.sql(f'SELECT id,marker FROM `{extra}`.items', shared) == ['1\textra-dedicated']
        assert siterestore.sql('SELECT id,marker FROM `hp_panel_3`.lab_check', shared) == ['3\toriginal']
        assert dbusers.list_users(dict(move_site, dbsock=shared)) == expected_users
        # A failed verification must leave the current instance and other accounts intact.
        original_fingerprint = dbmove.fingerprint
        def mismatched(sock, name):
            result = original_fingerprint(sock, name)
            if sock == dedicated and name == 'hp_panel_1':
                result['lab_check'] = ('injected', 'mismatch')
            return result
        dbmove.fingerprint = mismatched
        db.execute("UPDATE dbmodes SET wanted='Dedicated',state='running' WHERE owner=2")
        assert not dbmove.move(db, 2, agent.query, agent.descriptor, lambda site: None, lambda: None, root=root)
        assert db.execute('SELECT actual,state FROM dbmodes WHERE owner=2').fetchone()[:] == ('Shared', 'failed')
        assert siterestore.sql('SELECT id,marker FROM `hp_panel_1`.lab_check', shared) == ['1\tdedicated-only']
        assert siterestore.sql('SELECT id,marker FROM `hp_panel_3`.lab_check', shared) == ['3\toriginal']
        assert 'ACCOUNT LOCK' not in siterestore.sql("SHOW CREATE USER 'hp_panel_1'@'localhost'", shared)[0]
        assert not dbmove.present(dedicated, 'hp_panel_1') and not dbmove.present(dedicated, 'hp_panel_2')
        db.close()
        print('PASS real isolated MariaDB migration, account isolation and dedicated-instance backup', flush=True)
    finally:
        for server in reversed(servers):
            server.terminate()
            server.wait(timeout=30)
