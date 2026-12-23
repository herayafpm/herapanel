"""Agent rechecks session, site ownership and operation kind before inspecting a database."""
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import agent
import siteops
import siterestore

with tempfile.TemporaryDirectory() as temp:
    agent.dbpath = str(Path(temp) / 'panel.sqlite')
    db = agent.connect()
    db.executescript((Path(__file__).resolve().parents[1] / 'src' / 'schema.sql').read_text())
    db.executescript("""INSERT INTO users(id,name,role,parent,digest) VALUES
      (1,'admin','admin',NULL,'-'),(2,'owner','customer',4,'-'),
      (3,'other','customer',NULL,'-'),(4,'reseller','reseller',NULL,'-');
      INSERT INTO plans(id,manager,name,slots,disk) VALUES(1,1,'test',10,100);
      INSERT INTO subscriptions(uid,plan) VALUES(2,1),(3,1),(4,1);
      INSERT INTO sites(id,domain,owner,app,mode) VALUES(1,'one.example',2,'PHP','Native');
      INSERT INTO deployments(site,cpu,ram,disk,tasks,state) VALUES(1,50,256,1,32,'ready');""")
    for uid in (1, 2, 3, 4):
        db.execute('INSERT INTO sessions(digest,user_id,expires) VALUES(?,?,?)', (f'session-{uid}', uid, int(time.time()) + 3600))

    def run(actor, kind='database_inspect', session=None, payload='{}'):
        job = dict(site=1, generation=1, actor=actor, session=session or f'session-{actor}', kind=kind, payload=payload)
        return siteops.perform(db, job, agent.query, agent.descriptor, lambda *_: None, lambda *_: None)

    def denied(actor, **kwargs):
        try:
            run(actor, **kwargs)
        except ValueError:
            return
        raise AssertionError(f'agent accepted actor {actor} for {kwargs}')

    with patch.object(siteops, 'check_volume'), patch.object(siterestore, 'maintenance', return_value=False), \
         patch.object(siteops, 'inspect_database', return_value={'present': True, 'tables': 1, 'bytes': 0}) as inspect:
        assert run(1)['present'] and run(2)['present']
        denied(3)
        denied(4)  # A reseller can see a managed customer, but does not own this site.
        denied(2, kind='backup')
        denied(2, payload='{"database":"hp_panel_3"}')
        denied(2, session='revoked')
        db.execute("UPDATE sessions SET expires=unixepoch()-1 WHERE digest='session-2'")
        denied(2)
        db.execute("UPDATE sessions SET expires=unixepoch()+600 WHERE digest='session-2'")
        db.execute('INSERT INTO paused(site) VALUES(1)')
        denied(2)
        db.execute('DELETE FROM paused WHERE site=1')
        db.execute("UPDATE deployments SET generation=2 WHERE site=1")
        denied(2)
        db.execute("UPDATE deployments SET generation=1 WHERE site=1")
        db.execute('UPDATE subscriptions SET suspended=1 WHERE uid=2')
        denied(2)
        assert inspect.call_count == 2
    db.close()
print('agent database inspect authorization OK')
