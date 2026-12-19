"""Read-only integration checks for the provisioned demo, run as root in WSL."""
from http.client import HTTPConnection
import json
from pathlib import Path
import pwd

from hera_bind import HOST, PORT

credentials = dict(line.split() for line in Path('/root/hera-panel-login').read_text().splitlines())


def api(path, cookie='', body=None, status=200):
    conn = HTTPConnection(HOST, PORT, timeout=10)
    conn.request('POST' if body is not None else 'GET', '/api/'+path, json.dumps(body) if body is not None else None,
                 {'Content-Type':'application/json','X-Hera':'1','Cookie':cookie})
    res = conn.getresponse()
    data = res.read()
    assert res.status == status, (path,res.status)
    if path == 'login':
        return res.getheader('set-cookie').split(';')[0]
    if data and status == 200:
        return json.loads(data)


for user in ['studio','selaras','admin']:
    cookie = api('login',body={'name':user,'password':credentials[user]},status=204)
    me = api('me',cookie)
    assert me['linux']
    # Invalid quota cannot trigger a deployment even if authorization regresses.
    api('manage',cookie,dict(action='Deploy',id=3,cpu=0,ram=512,disk=1,tasks=128),
        400 if user=='admin' else 403)
    api('logout',cookie,{},204)
    if user == 'selaras':
        assert all(s['owner']=='selaras' for s in me['sites'])

for sid in [1,2,3]:
    site = next(s for s in me['sites'] if s['id']==sid)
    assert site['state']=='ready'
    name = f'hp_panel_{sid}'
    uid = pwd.getpwnam(name).pw_uid
    native = site['mode']=='Native'
    cg = Path('/sys/fs/cgroup') / (f'hera_{name}.slice' if native else f'user.slice/user-{uid}.slice')
    q,period = map(int,(cg/'cpu.max').read_text().split())
    assert q*100==period*site['cpu']
    assert int((cg/'memory.max').read_text())==site['ram']*1048576
    assert int((cg/'pids.max').read_text())==site['tasks']
    volume = Path('/srv/hera/sites')/name
    assert volume.is_mount() and volume.stat().st_uid==uid
    assert (Path('/var/lib/hera-agent')/(name+'.ext4')).stat().st_size==site['volume']*1024**3
    conn=HTTPConnection('127.0.0.1',18788,timeout=10)
    conn.request('GET','/',headers={'Host':site['domain']+':18788'})
    response=conn.getresponse()
    data=response.read()
    assert response.status==200 and data
    if site['app']=='PHP':
        assert json.loads(data)['site']==site['domain']
    else:
        assert (b'HeraLaravel' if site['app']=='Laravel' else b'wp-content') in data
    print('PASS',site['domain'],site['mode'],site['cpu'],site['ram'],site['tasks'],site['volume'])
