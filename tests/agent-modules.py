"""Agent starts queued dashboard module applies in a transient unit outside hera-agent."""
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

LAB = Path(__file__).parent.parent / 'lab'
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
import agent  # noqa: E402

db = sqlite3.connect(':memory:', isolation_level=None)
db.row_factory = sqlite3.Row
db.executescript((LAB.parent / 'src/schema.sql').read_text())
db.execute("INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-')")
db.execute("INSERT INTO module_plans(id,actor,request,state,result) VALUES(1,1,'{}','done','{}')")
db.execute("INSERT INTO module_actions(id,actor,plan_id,request) VALUES(1,1,1,'{\"add\":[\"reseller\"]}')")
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
    agent.module_actions_task(db)
    assert db.execute('SELECT state FROM module_actions WHERE id=1').fetchone()[0] == 'running'
    assert calls and calls[0][0] == 'systemd-run'
    assert 'hp-modules-1' in calls[0] and agent.MODULE_RUNNER in calls[0] and calls[0][-1] == '1', calls
    # A queued action whose transient unit cannot be started is marked as error.
    db.execute("INSERT INTO module_actions(id,actor,plan_id,request) VALUES(2,1,1,'{\"add\":[\"reseller\"]}')")


    class Fail(Result):
        returncode = 1


    agent.subprocess.run = lambda argv, **kwargs: Fail()
    agent.module_actions_task(db)
    row = db.execute('SELECT state,result FROM module_actions WHERE id=2').fetchone()
    assert row['state'] == 'error' and json.loads(row['result'])['ok'] is False, dict(row)
finally:
    agent.subprocess.run = original
print('agent modules OK')
