"""Run as root with a temporary PowerDNS SQLite backend on loopback."""
from pathlib import Path
import json
import io
import os
import secrets
import runpy
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"lab"))
import public_site as dns


def panel_test(token, http):
    controls = runpy.run_path(str(Path(__file__).with_name("wsl-mail-controls.py")))
    api, login = controls["api"], controls["login"]
    cookie = login("admin")
    folder = Path("/etc/hera")
    domain = "selaras.example"
    profile = dict(domain=domain,zone=domain,provider="powerdns",port=http,ipv4="192.0.2.20")
    created = []
    def op(kind):
        req = dict(site=3,kind=kind,payload={})
        job = api("POST","ops",req,cookie)["job"]
        for _ in range(80):
            reply = api("POST","ops",dict(req,job=job),cookie)
            if reply["state"] in ("done","error"):
                assert reply["state"] == "done",reply["state"]
                assert token not in json.dumps(reply)
                return reply["result"]
            time.sleep(.4)
        raise TimeoutError(kind)
    try:
        assert any(s["id"]==3 and s["domain"]==domain for s in api("GET","me",cookie=cookie)["sites"])
        for suffix, value in [("key",token), ("json",json.dumps(profile))]:
            path = folder/("hp_panel_3."+suffix)
            with open(path,"x",opener=lambda p,f: os.open(p,f,0o600)) as f:
                created.append((path,os.fstat(f.fileno()).st_ino))
                f.write(value)
        for actor in ("studio","selaras"):
            other = login(actor)
            try:
                api("POST","ops",dict(site=3,kind="dns",payload={}),other,403)
            finally:
                api("POST","logout",{},other,204)
        assert op("info")["public"]["provider"]=="powerdns"
        assert "PowerDNS" in op("dns")["message"]
        print("PASS live panel, admin DNS job, secret exclusion and reseller/customer denial")
    finally:
        for path,inode in reversed(created):
            if path.exists() and path.lstat().st_ino==inode:
                path.unlink()
        api("POST","logout",{},cookie,204)


def reject(call):
    try:
        call()
    except ValueError:
        return
    raise AssertionError("unexpected success")


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run(folder, root):
    sys.path.insert(0,str(root/"usr/lib/python3/dist-packages"))
    from dns import message, query, flags
    dns.config = folder
    dns.cfdns.CONFIG = folder
    lib = root/"usr/lib/x86_64-linux-gnu"
    db = sqlite3.connect(folder/"zones.db")
    db.executescript((root/"usr/share/pdns-backend-sqlite3/schema/schema.sqlite3.sql").read_text())
    for i, zone in enumerate(["a.test","b.test","selaras.example"],1):
        db.execute("INSERT INTO domains(id,name,type) VALUES(?,?,'NATIVE')",(i,zone))
        for kind, value, priority in [
            ("SOA",f"ns.{zone} admin.{zone} 1 3600 600 86400 60",None),
            ("NS","ns."+zone,None),("MX","mail."+zone,10),("TXT",'"v=spf1 -all"',None)]:
            db.execute("INSERT INTO records(domain_id,name,type,content,ttl,prio) VALUES(?,?,?,?,300,?)",
                       (i,zone,kind,value,priority))
    db.commit()
    token = secrets.token_hex(24)
    http = port()
    service = port()
    def answers():
        records = {}
        for kind in ("A","MX","TXT","SOA"):
            req = message.make_query("a.test.",kind)
            for send in (query.udp,query.tcp):
                reply = send(req,"127.0.0.1",port=service,timeout=2)
                assert reply.flags & flags.AA
                value = reply.answer[0][0].to_text()
                assert records.setdefault(kind,value)==value
        assert records["A"]=="192.0.2.10" and records["MX"]=="10 mail.a.test."
        assert records["TXT"]=='"v=spf1 -all"'
        return records
    (folder/"pdns.conf").write_text(f"""launch=gsqlite3
module-dir={lib}/pdns
gsqlite3-database={folder}/zones.db
local-address=127.0.0.1
local-port={service}
api=yes
api-key={token}
webserver=yes
webserver-address=127.0.0.1
webserver-port={http}
socket-dir={folder}
cache-ttl=0
query-cache-ttl=0
""")
    site = dict(linux_user="hp_panel_1",domain="a.test")
    settings = dict(domain="a.test",ipv4="192.0.2.10",provider="powerdns",zone="a.test",port=http)
    path = folder/"hp_panel_1.json"
    key = folder/"hp_panel_1.key"
    key.write_text(token)
    key.chmod(0o600)
    def save(**changes):
        path.write_text(json.dumps(dict(settings,**changes)))
    def publish():
        return dns.apply(site,"dns",None,lambda: True)
    def snapshot():
        return db.execute("SELECT domain_id,name,type,content,prio,ttl FROM records WHERE type!='SOA' ORDER BY id").fetchall()
    original = snapshot()
    save()
    def start():
        with folder.joinpath("log").open("w") as log:
            server = subprocess.Popen([root/"usr/sbin/pdns_server","--config-dir="+str(folder),"--daemon=no","--guardian=no"],
                    env=dict(os.environ,LD_LIBRARY_PATH=str(lib)),stdout=subprocess.DEVNULL,stderr=log)
        for _ in range(100):
            if server.poll() is not None:
                raise RuntimeError((folder/"log").read_text()[-500:])
            try:
                socket.create_connection(("127.0.0.1",http),.2).close()
                return server
            except OSError:
                time.sleep(.05)
        server.terminate()
        server.wait(timeout=8)
        raise TimeoutError("PowerDNS")
    server = start()
    try:
        key.write_text("revoked")
        reject(publish)
        key.write_text(token)
        reject(lambda:dns.apply(dict(site,domain="b.test"),"dns",None,lambda:True))
        save(zone="b.test")
        reject(publish)
        assert snapshot()==original
        save()
        publish()
        publish()
        before = answers()
        with sqlite3.connect(folder/"recovery.db") as backup:
            db.backup(backup)
        backup.close()
        assert snapshot()==original+[(1,"a.test","A","192.0.2.10",0,300)],snapshot()
        save(ipv4="192.0.2.11")
        reject(publish)
        save()
        print(next(x for x in Path(f"/proc/{server.pid}/status").read_text().splitlines() if x.startswith("VmRSS")))
    finally:
        server.terminate()
        server.wait(timeout=8)
    reject(publish)
    new_token = secrets.token_hex(24)
    profile = folder/"pdns.conf"
    profile.write_text(profile.read_text().replace(token,new_token).replace("zones.db","recovery.db"))
    server = start()
    try:
        reject(publish)
        key.write_text(new_token)
        publish()
        assert before == answers()
        if "--panel" in sys.argv:
            panel_test(new_token,http)
            assert before == answers()
        print("PASS UDP/TCP, restored zone, rotated API key, unchanged SOA/MX/TXT")
    finally:
        server.terminate()
        server.wait(timeout=8)
    save(provider="manual")
    with patch.object(socket,"gethostbyname_ex",return_value=("a.test",[],["192.0.2.10"])):
        publish()
    with patch.object(socket,"gethostbyname_ex",return_value=("a.test",[],["192.0.2.20"])):
        reject(publish)
    assert snapshot()==original+[(1,"a.test","A","192.0.2.10",0,300)]
    print("PASS PowerDNS write/read, conflict, revoked key, outage, manual resolver, MX/TXT and zone isolation")
    site["domain"]="shop.example.org"
    save(provider="cloudflare",domain=site["domain"],zone_id="a"*32,ipv4="1.1.1.1")
    creds = folder/"hp_panel_1.ini"
    creds.write_text("dns_cloudflare_api_token = fixture")
    creds.chmod(0o600)
    def response(result,success=True):
        return io.BytesIO(json.dumps(dict(result=result,success=success)).encode())
    mx = dict(type="MX",name=site["domain"],content="mail.example.org")
    record = dict(type="A",name=site["domain"],content="1.1.1.1",proxied=False)
    with patch.object(dns.cfdns, "opener") as client:
        requests = client.open
        requests.side_effect = [response([],False),response([mx]),response(record),response([mx,record])]
        reject(publish)
        publish()
        calls = [call.args[0] for call in requests.call_args_list]
        assert [req.method for req in calls]==["GET","GET","POST","GET"]
        assert json.loads(calls[2].data)==dict(record,ttl=300,comment="hera:hp_panel_1")
    print("PASS simulated Cloudflare token denial, scoped A write and readback")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp),Path(sys.argv[1]) if len(sys.argv)>1 else Path("/"))
