"""Run as root with unshare --mount --propagation private python3 -B tests/wsl-restore.py."""
import hashlib
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import dbextra
import downloads
import sitefiles
import siteops
import siterestore as restore


def exercise(root):
    name = 'hp_panel_1'
    site = dict(linux_user=name, site='fixture.example', domain='fixture.example', database=name,
                app='PHP', backend='systemd', socket=str(root/'php.sock'), volume=str(root/'volume'),
                dbsock=str(root/'test.sock'))
    volume = Path(site['volume'])
    volume.mkdir()
    image = root / (name + '.ext4')
    endpoint = root / 'test.sock'
    subprocess.run(['mariadb-install-db', '--no-defaults', '--user=root',
                    '--skip-test-db', f'--datadir={root}/db'], stdout=subprocess.DEVNULL, check=True)
    with subprocess.Popen(['mariadbd', '--no-defaults', '--user=root', '--skip-networking',
                           f'--socket={endpoint}', f'--datadir={root}/db', f'--pid-file={root}/db.pid'],
                          stderr=subprocess.DEVNULL) as server:
        try:
            for _ in range(100):
                if endpoint.is_socket():
                    break
                time.sleep(.1)
            restore.endpoint = siteops.endpoint = str(endpoint)
            restore.ROOT = downloads.ROOT = siteops.ROOT = dbextra.ROOT = root
            siteops.BACKUPS = root / 'backups'
            restore.pwd = SimpleNamespace(getpwnam=lambda _: SimpleNamespace(pw_uid=65534, pw_gid=65534))
            command = restore.cmd
            def mount():
                command('mount', '-o', 'loop,nodev,nosuid,noexec', image, volume)
            def system(*args, **kwargs):
                if args[:2] == ('systemctl', 'stop'):
                    if volume.is_mount():
                        return command('umount', volume)
                    return b''
                if args[:2] == ('systemctl', 'start'):
                    return mount()
                return command(*args, **kwargs)
            restore.cmd = system
            command('truncate', '-s', '64M', image)
            command('mkfs.ext4', '-q', '-F', image)
            mount()
            volume.chmod(0o700)
            # Default arguments are bound at import time; explicitly use the temporary server.
            sql = lambda query: restore.sql(query, str(endpoint))
            sql(f"""CREATE DATABASE {name}; CREATE DATABASE neighbor;
                CREATE USER '{name}'@'localhost';
                CREATE TABLE {name}.lab_check (id INT PRIMARY KEY) ENGINE=InnoDB;
                CREATE TABLE {name}.child (id INT PRIMARY KEY,
                    CONSTRAINT fk_parent FOREIGN KEY (id) REFERENCES lab_check(id)) ENGINE=InnoDB;
                CREATE TABLE neighbor.data (id INT PRIMARY KEY) ENGINE=InnoDB;
                INSERT INTO neighbor.data VALUES (88);
                INSERT INTO {name}.lab_check VALUES (1);
                INSERT INTO {name}.child VALUES (1);
                CREATE DATABASE `{name}_extra` CHARACTER SET utf8mb4;
                CREATE TABLE `{name}_extra`.items (id INT PRIMARY KEY, marker VARCHAR(32)) ENGINE=InnoDB;
                INSERT INTO `{name}_extra`.items VALUES (1, 'backup-extra');
                GRANT ALL PRIVILEGES ON `{name}_extra`.* TO '{name}'@'localhost';""")
            dbextra.write_state(name, ['extra'])
            binary = secrets.token_bytes(3 * 1024**2 + 17)
            (volume/'large.bin').write_bytes(binary)
            (volume/'hidden-link').symlink_to('large.bin')
            backed_up = 'a' * 40 + '-' + 'a' * 10
            latest = 'b' * 40 + '-' + 'b' * 10
            release = volume / '.hera-releases' / backed_up
            release.mkdir(parents=True)
            (release/'index.php').touch()
            restore.pointer(name, '.release', backed_up)
            snapshot = siteops.backup(site)['snapshot']
            job = dict(id=1)
            row = dict(stopped=False)
            def noop(*_):
                pass
            def run(probe):
                current = lambda: row
                return restore.restore(site, current, job, {'snapshot': snapshot},
                                       current, noop, noop, noop, probe)
            def update():
                restore.pointer(name, '.release', latest)
                restore.pointer(name, '.previous', backed_up)
                (volume/'large.bin').write_bytes(b'current')
                (volume/'new.txt').touch()
                sql(f"""DELETE FROM {name}.child; DELETE FROM {name}.lab_check;
                    INSERT INTO {name}.lab_check VALUES (2);
                    CREATE TABLE {name}.current_only (id INT) ENGINE=InnoDB;
                    UPDATE `{name}_extra`.items SET marker='current-extra';
                    CREATE DATABASE `{name}_later` CHARACTER SET utf8mb4;
                    CREATE TABLE `{name}_later`.more (id INT PRIMARY KEY) ENGINE=InnoDB;
                    INSERT INTO `{name}_later`.more VALUES (7);
                    GRANT ALL PRIVILEGES ON `{name}_later`.* TO '{name}'@'localhost';""")
                dbextra.write_state(name, ['extra', 'later'])

            def check(expected):
                assert siteops.active(name) == (backed_up if expected == 1 else latest)
                assert (root/(name+'.previous')).exists() == (expected == 2)
                assert (volume/'large.bin').read_bytes() == (binary if expected == 1 else b'current')
                assert (volume/'new.txt').exists() == (expected == 2)
                assert sql(f'SELECT id FROM {name}.lab_check') == [str(expected)]
                assert sql('SELECT id FROM neighbor.data') == ['88']
                assert set(restore.tables(name, str(endpoint))) == {'lab_check', 'child'} | (
                    {'current_only'} if expected == 2 else set())
                assert sql(f'SELECT marker FROM `{name}_extra`.items') == ['backup-extra' if expected == 1 else 'current-extra']
                later = sql(f"SELECT 1 FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='{name}_later'")
                assert bool(later) == (expected == 2)
                if expected == 2:
                    assert sql(f'SELECT id FROM `{name}_later`.more') == ['7']
                assert dbextra.load(name) == (['extra'] if expected == 1 else ['extra', 'later'])
            update()
            def fail(*_):
                if (volume/'new.txt').exists():
                    return
                raise RuntimeError('Injected HTTP failure')
            try:
                run(fail)
            except ValueError as exc:
                assert 'sudah dipulihkan' in str(exc), str(exc)
            else:
                raise AssertionError('Expected rollback')
            check(2)

            class Interrupted(BaseException):
                pass
            def interrupted(*_):
                raise Interrupted
            try:
                run(interrupted)
            except Interrupted:
                pass
            else:
                raise AssertionError('Expected interruption')
            assert restore.maintenance(name)
            assert restore.recover(site, row, noop, noop, noop, noop)['phase'] == 'rolled_back'
            check(2)

            assert run(noop)['before']
            check(1)
            assert sql(f'SELECT id FROM {name}.child') == ['1']
            leftovers = sql(f"SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME LIKE 'hera\\_x%' OR SCHEMA_NAME LIKE 'hera\\_stage%' OR SCHEMA_NAME LIKE 'hera\\_old%'")
            assert not leftovers, leftovers
            print('PASS restore, extras, rollback after failed probe, and recovery after interrupted cutover')

            script = ("import sys; sys.path.insert(0, sys.argv[1]); import sitefiles;"
                      "sitefiles.download(sys.argv[2])")
            args = [sys.executable, '-B', '-c', script, str(Path(sitefiles.__file__).parent)]
            output = subprocess.check_output(args + ['large.bin'], cwd=volume)
            length, contents = output.split(b'\n', 1)
            assert int(length) == len(binary)
            assert hashlib.sha256(contents).digest() == hashlib.sha256(binary).digest()
            for denied in ('hidden-link', '../db', 'www/wp-config.php'):
                assert subprocess.run(args + [denied], cwd=volume, capture_output=True).returncode != 0
            print('PASS binary download beyond the editor limit and protected path checks')
        finally:
            if volume.is_mount():
                subprocess.run(['umount', volume], check=True)
            server.terminate()
            server.wait(timeout=15)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='hera-restore-test-') as tmp:
        exercise(Path(tmp))
