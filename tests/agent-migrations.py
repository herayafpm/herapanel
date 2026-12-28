"""Agent starts queued web server migrations outside hera-agent and the transient runner records results."""
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

LAB = Path(__file__).parent.parent / 'lab'
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
import agent  # noqa: E402

schema = (LAB.parent / 'src/schema.sql').read_text()
db = sqlite3.connect(':memory:', isolation_level=None)
db.row_factory = sqlite3.Row
db.executescript(schema)
db.execute("INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-')")
db.execute("INSERT INTO module_migrations(id,actor,target) VALUES(1,1,'openlitespeed')")
calls = []


class Result:
    returncode = 0
    stdout = ''
    stderr = ''


def fake_run(argv, **kwargs):
    calls.append(argv)
    return Result()


original = agent.subprocess.run
agent.subprocess.run = fake_run
try:
    agent.module_migrations_task(db)
    assert db.execute('SELECT state FROM module_migrations WHERE id=1').fetchone()[0] == 'running'
    assert calls and calls[0][0] == 'systemd-run'
    assert 'hp-migrate-1' in calls[0] and agent.MIGRATION_RUNNER in calls[0] and calls[0][-1] == '1', calls
    db.execute("INSERT INTO module_migrations(id,actor,target) VALUES(2,1,'nginx')")

    class Fail(Result):
        returncode = 1

    agent.subprocess.run = lambda argv, **kwargs: Fail()
    agent.module_migrations_task(db)
    row = db.execute('SELECT state,result FROM module_migrations WHERE id=2').fetchone()
    assert row['state'] == 'error' and json.loads(row['result'])['ok'] is False, dict(row)
finally:
    agent.subprocess.run = original

# Transient runner: parse the migration JSON, record checkpoint, and sanitize failures.
tmp = Path(tempfile.mkdtemp())
data = tmp / 'data'
data.mkdir()
runner_db = data / 'hera.db'
conn = sqlite3.connect(str(runner_db))
conn.executescript(schema)
conn.execute("INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-')")
conn.execute("INSERT INTO module_migrations(id,actor,target,state) VALUES(1,1,'openlitespeed','running')")
conn.execute("INSERT INTO module_migrations(id,actor,target,state) VALUES(2,1,'nginx','running')")
conn.commit()
conn.close()
os.environ['HERA_DATA'] = str(data)
spec = importlib.util.spec_from_file_location('migration_runner', LAB / 'migration-runner.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
checkpoint = 'a' * 64
runner_calls = []


def runner_success(argv, **kwargs):
    runner_calls.append(argv)
    class Done(Result):
        stdout = json.dumps({'ok': True, 'from': 'nginx', 'to': 'openlitespeed',
                             'checkpoint': checkpoint, 'sites': ['one.test'], 'verified': True})
    return Done()


runner.subprocess.run = runner_success
assert runner.main(1) == 0
conn = sqlite3.connect(str(runner_db))
state, result = conn.execute('SELECT state,result FROM module_migrations WHERE id=1').fetchone()
conn.close()
data_result = json.loads(result)
assert state == 'done' and data_result['ok'] is True and data_result['checkpoint'] == checkpoint, data_result
assert data_result['sites'] == ['one.test'] and '--to' in runner_calls[0] and runner_calls[0][-1] == 'openlitespeed'


def runner_failure(argv, **kwargs):
    class Failed(Result):
        returncode = 1
        stderr = 'Migrasi gagal, mengembalikan nginx: situs tidak merespons'
    return Failed()


runner.subprocess.run = runner_failure
assert runner.main(2) == 1
conn = sqlite3.connect(str(runner_db))
state, result = conn.execute('SELECT state,result FROM module_migrations WHERE id=2').fetchone()
conn.close()
data_result = json.loads(result)
assert state == 'error' and data_result['ok'] is False and 'Migrasi gagal' in data_result['error'], data_result
assert runner.main(999) == 1
print('agent migrations OK')
