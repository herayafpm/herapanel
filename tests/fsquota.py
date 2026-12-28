"""Host filesystem user quota helper, with fake findmnt/setquota: no root or mounted quota filesystem needed."""
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest import mock

LAB = Path(__file__).parent.parent / 'lab'
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
import fsquota  # noqa: E402


class Result:
    returncode = 0
    stdout = ''
    stderr = ''


def runner_for(options='rw,relatime,usrquota', fstype='ext4', setquota_rc=0):
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        result = Result()
        if argv[0] == 'findmnt':
            result.stdout = f'/var/lib/hera-lab/homes {fstype} {options}\n'
        elif argv[0].endswith('setquota'):
            result.returncode = setquota_rc
            if setquota_rc:
                result.stderr = 'quota write failed'
        return result

    return run, calls


tool = lambda name: '/usr/sbin/setquota' if name == 'setquota' else None
missing = lambda name: None

run, _ = runner_for(options='rw,relatime')
state = fsquota.status(runner=run, which=tool)
assert not state['available'] and 'usrquota' in state['reason'], state
assert state['mount'] == '/var/lib/hera-lab/homes' and state['filesystem'] == 'ext4', state
run, _ = runner_for(options='rw,uquota', fstype='xfs')
assert fsquota.status(runner=run, which=tool)['available']
run, _ = runner_for(options='rw,usrquota', fstype='tmpfs')
assert not fsquota.status(runner=run, which=tool)['available']
run, _ = runner_for()
state = fsquota.status(runner=run, which=missing)
assert not state['available'] and 'setquota' in state['reason'], state

# Inactive quota is a no-op and never calls setquota.
run, calls = runner_for(options='rw')
result = fsquota.sync_user('hp_panel_3', 1024 ** 3, runner=run, which=tool)
assert result['applied'] is False and all(argv[0] == 'findmnt' for argv in calls), calls
assert fsquota.clear_user('hp_panel_3', runner=run, which=tool) is False

# Active quota applies the 1 KiB block limit and clears limits by UID.
run, calls = runner_for()
result = fsquota.sync_user('hp_panel_3', 1024 ** 3, runner=run, which=tool)
assert result == {'applied': True, 'user': 'hp_panel_3', 'limit_bytes': 1024 ** 3,
                  'mount': '/var/lib/hera-lab/homes'}, result
assert calls[-1] == ['/usr/sbin/setquota', '-u', 'hp_panel_3', '1048576', '1048576', '0', '0',
                     '/var/lib/hera-lab/homes'], calls[-1]
run, calls = runner_for(options='rw,uquota', fstype='xfs')
assert fsquota.clear_user('hp_panel_3', runner=run, which=tool) is True
assert calls[-1] == ['/usr/sbin/setquota', '-u', 'hp_panel_3', '0', '0', '0', '0',
                     '/var/lib/hera-lab/homes'], calls[-1]

# Bad input and setquota failures are rejected.
for username in ('root', 'hp_panel_0', '../hp_panel_3', 'hp_panel_3;id'):
    try:
        fsquota.sync_user(username, 1024 ** 3, runner=runner_for()[0], which=tool)
        raise AssertionError('bad username accepted: ' + username)
    except ValueError:
        pass
try:
    fsquota.sync_user('hp_panel_3', 0, runner=runner_for()[0], which=tool)
    raise AssertionError('zero limit accepted')
except ValueError:
    pass
run, _ = runner_for(setquota_rc=1)
try:
    fsquota.sync_user('hp_panel_3', 1024 ** 3, runner=run, which=tool)
    raise AssertionError('failed setquota accepted')
except RuntimeError as error:
    assert 'Kuota filesystem gagal' in str(error) and 'quota write failed' in str(error), error

# Database sync applies disk GiB for every deployed site with an existing account.
db = sqlite3.connect(':memory:')
db.executescript((LAB.parent / 'src/schema.sql').read_text())
db.execute("INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-')")
db.execute("INSERT INTO sites(id,domain,owner,mode) VALUES(3,'three.test',1,'Native'),(5,'five.test',1,'Native')")
db.execute("INSERT INTO deployments(site,cpu,ram,disk,tasks) VALUES(3,50,256,1,64),(5,50,256,2,64)")
run, calls = runner_for()
with mock.patch.object(fsquota.pwd, 'getpwnam', side_effect=lambda name: type('U', (), {'pw_uid': 1000})()):
    synced = fsquota.sync_database(db, runner=run, which=tool)
assert synced['available'] is True and [item['user'] for item in synced['applied']] == ['hp_panel_3', 'hp_panel_5'], synced
setquota = [argv for argv in calls if argv[0].endswith('setquota')]
assert setquota[0][3:5] == ['1048576', '1048576'] and setquota[1][3:5] == ['2097152', '2097152'], setquota
with mock.patch.object(fsquota.pwd, 'getpwnam', side_effect=KeyError('missing')):
    assert fsquota.sync_database(db, runner=runner_for()[0], which=tool)['applied'] == []
run, _ = runner_for(options='rw')
assert fsquota.sync_database(db, runner=run, which=tool) == {'available': False, 'reason': fsquota.quota_reason(fsquota.mount_info(runner=run)), 'applied': []}
try:
    fsquota.sync_database(sqlite3.connect(':memory:'), runner=runner_for()[0], which=tool)
    raise AssertionError('missing schema accepted')
except RuntimeError:
    pass
print('fsquota OK')
