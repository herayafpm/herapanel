"""Run against the demo after provisioning. Writes two small file fixtures."""
import base64
import http.client
import json
from pathlib import Path
import secrets
import time

from hera_bind import HOST, PORT

credentials = dict(line.split() for line in Path('/root/hera-panel-login').read_text().splitlines())


def post(action, data, expected=200):
    conn=http.client.HTTPConnection(HOST,PORT,timeout=10)
    conn.request('POST','/api/'+action,json.dumps(data),{'Cookie':cookie,'Content-Type':'application/json','X-Hera':'1'})
    response=conn.getresponse()
    body=response.read()
    assert response.status==expected,(response.status,body[:120])
    if action=='login':
        return response.getheader('set-cookie').split(';')[0]
    if expected==200:
        return json.loads(body)


def op(site,kind,**payload):
    job=post('ops',dict(site=site,kind=kind,payload=payload))['job']
    for _ in range(90):
        result=post('ops',dict(site=site,kind=kind,job=job))
        if result['state'] in ('done','error'):
            return result['result']
        time.sleep(.5)
    raise TimeoutError(kind)


for actor in ['selaras','studio','admin']:
    cookie=''
    cookie=post('login',dict(name=actor,password=credentials[actor]),204)
    if actor!='admin':
        post('ops',dict(site=3,kind='list',payload={}),403)
        post('logout',{},204)

for sid in (1,3):
    path='test-'+secrets.token_hex(5)+'.txt'
    content=base64.b64encode(b'A'*50000).decode()
    version=op(sid,'write',path=path,content=content)['version']
    assert op(sid,'read',path=path)['content']==content
    assert 'error' in op(4-sid,'read',path=path)
    assert 'version' in op(sid,'write',path=path,content='Qg==',version=version)
    assert 'error' in op(sid,'write',path=path,content='Qw==',version=version)
    assert op(sid,'read',path=path)['content']=='Qg=='
    assert 'error' in op(sid,'read',path='../etc/passwd')
    assert 'error' in op(sid,'read',path='www/wp-config.php')
    print('PASS file isolation and conflict',sid,flush=True)

post('ops',dict(site=3,kind='resize',payload={'size':1}),400)
assert 'error' in op(3,'dns')
assert 'error' in op(3,'https')
assert 'error' in op(3,'publish',branch='main',commit='0'*40)
print('PASS invalid resize, DNS, HTTPS and Git guards')
post('logout',{},204)
