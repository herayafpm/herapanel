"""Agent side of Monitoring notification settings: sync notify.json (0600) and run test requests."""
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

if os.geteuid() != 0:
    agent.os.fchown = lambda *args: None

tmp = Path(tempfile.mkdtemp())
db = sqlite3.connect(':memory:', isolation_level=None)
db.row_factory = sqlite3.Row
db.executescript((LAB.parent / 'src/schema.sql').read_text())
db.execute("INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-')")
agent.NOTIFY_FILE = tmp / 'notify' / 'notify.json'
db.execute(
    "INSERT INTO monitor_notify(id,enabled,notify_resolved,webhook_url,webhook_secret,telegram_token,telegram_chat,"
    "email_host,email_port,email_ssl,email_starttls,email_username,email_password,email_from,email_to,applied) "
    "VALUES(1,1,1,'https://hooks.example.test/x','rahasia','123:token','42','smtp.example.test',587,0,1,"
    "'user','sandi','monitor@example.test','a@example.test,b@example.test',0)")
agent.monitor_notify_tasks(db)
target = agent.NOTIFY_FILE
assert target.is_file() and oct(target.stat().st_mode & 0o777) == '0o600'
config = json.loads(target.read_text())
assert config['enabled'] is True and config['notify_resolved'] is True
assert config['webhook'] == {'url': 'https://hooks.example.test/x', 'secret': 'rahasia'}
assert config['telegram'] == {'token': '123:token', 'chat_id': '42'}
assert config['email']['to'] == ['a@example.test', 'b@example.test']
assert config['email']['starttls'] is True and config['email']['ssl'] is False
assert db.execute('SELECT applied FROM monitor_notify WHERE id=1').fetchone()[0] == 1

# Disabled configuration writes no secrets and still records success.
db.execute("UPDATE monitor_notify SET enabled=0,applied=0,webhook_url='' WHERE id=1")
agent.monitor_notify_tasks(db)
assert json.loads(target.read_text()) == {'enabled': False}
assert db.execute('SELECT applied FROM monitor_notify WHERE id=1').fetchone()[0] == 1

# Test request runs the monitor CLI helper and stores its secret-free JSON result.
cli = tmp / 'fake-monitor.py'
cli.write_text("import json; print(json.dumps({'ok': True, 'channels': [{'channel':'telegram','ok':True,'error':''}]}))\n")
agent.NOTIFY_MONITOR = str(cli)
db.execute("INSERT INTO monitor_notify_actions(actor,action) VALUES(1,'test')")
agent.monitor_notify_tasks(db)
row = db.execute('SELECT state,result FROM monitor_notify_actions ORDER BY id DESC LIMIT 1').fetchone()
assert row['state'] == 'done' and json.loads(row['result'])['ok'] is True, dict(row)

cli.write_text("print('not json')\n")
db.execute("INSERT INTO monitor_notify_actions(actor,action) VALUES(1,'test')")
agent.monitor_notify_tasks(db)
row = db.execute('SELECT state,result FROM monitor_notify_actions ORDER BY id DESC LIMIT 1').fetchone()
assert row['state'] == 'error' and json.loads(row['result'])['ok'] is False, dict(row)

print('agent notify OK')
