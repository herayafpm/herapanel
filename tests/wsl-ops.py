"""Run against the demo after provisioning. Writes small file fixtures."""
import base64
import http.client
import json
from pathlib import Path
import secrets
import subprocess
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
        post('ops',dict(site=3,kind='cron',payload={'jobs':[]}),403)
        post('ops',dict(site=3,kind='protect',payload={'paths':[],'users':[]}),403)
        post('ops',dict(site=3,kind='ip_block',payload={'ips':[]}),403)
        post('ops',dict(site=3,kind='logs',payload={'log':'access'}),403)
        post('logout',{},204)

# Use the 404 fallback in this suite so removed redirects/aliases/protection stay observable as 404.
assert op(3, 'routing', fallback='404')['routing'] == '404'
assert op(3, 'info')['routing'] == '404'

for sid in (1,3):
    path='test-'+secrets.token_hex(5)+'.txt'
    content=base64.b64encode(b'A'*50000).decode()
    version=op(sid,'write',path=path,content=content)['version']
    assert op(sid,'read',path=path)['content']==content
    assert 'error' in op(4-sid,'read',path=path)
    assert 'version' in op(sid,'write',path=path,content='Qg==',version=version)
    assert 'error' in op(sid,'write',path=path,content='Qw==',version=version)
    assert op(sid,'read',path=path)['content']=='Qg=='
    assert 'error' not in op(sid,'file_chmod',path=path,mode='0644')
    assert next(row for row in op(sid,'list',path='')['entries'] if row['name']==path)['mode']==0o644
    assert 'error' in op(sid,'file_chmod',path=path,mode='0777')
    assert 'error' not in op(sid,'file_chmod',path=path,mode='0660')
    assert 'error' not in op(sid,'file_chmod',path=path,mode='0600')
    copied=path+'.copy'
    moved=path+'.moved'
    assert 'error' not in op(sid,'file_copy',path=path,target=copied)
    assert op(sid,'read',path=copied)['content']=='Qg=='
    assert 'error' in op(sid,'file_copy',path=path,target=copied)
    assert 'error' in op(4-sid,'file_move',path=copied,target=moved)
    assert 'error' not in op(sid,'file_move',path=copied,target=moved)
    assert op(sid,'read',path=moved)['content']=='Qg=='
    assert 'error' not in op(sid,'file_trash',path=moved)
    entry=next(row for row in op(sid,'trash_list')['entries'] if row['path']==moved)
    assert 'error' in op(4-sid,'trash_restore',id=entry['id'])
    assert 'error' not in op(sid,'trash_restore',id=entry['id'])
    assert op(sid,'read',path=moved)['content']=='Qg=='
    assert 'error' not in op(sid,'file_trash',path=moved)
    entry=next(row for row in op(sid,'trash_list')['entries'] if row['path']==moved)
    assert 'error' not in op(sid,'trash_delete',id=entry['id'])
    assert 'error' in op(sid,'read',path=moved)
    assert 'error' in op(sid,'read',path='../etc/passwd')
    assert 'error' in op(sid,'read',path='www/wp-config.php')
    upload=dict(path='test-upload-'+secrets.token_hex(5),upload='a'*64,size=6)
    assert op(sid,'upload_start',**upload)['offset']==0
    assert op(sid,'upload_chunk',**upload,offset=0,content='YWJj')['offset']==3
    assert op(sid,'upload_start',**upload)['offset']==3
    assert 'error' not in op(sid,'upload_cancel',**upload)
    assert op(sid,'upload_start',**upload)['offset']==0
    assert 'error' not in op(sid,'upload_cancel',**upload)
    assert 'error' in op(sid,'read',path=upload['path'])
    folder='test-folder-'+secrets.token_hex(5)
    moved_folder=folder+'-moved'
    assert 'error' not in op(sid,'mkdir',path=folder)
    assert 'version' in op(sid,'write',path=folder+'/inside.txt',content='Qg==')
    assert 'error' in op(4-sid,'file_move',path=folder,target=moved_folder)
    assert 'error' not in op(sid,'file_move',path=folder,target=moved_folder)
    assert op(sid,'read',path=moved_folder+'/inside.txt')['content']=='Qg=='
    usage=op(sid,'disk_usage',path=moved_folder)
    assert not usage['truncated'] and next(row for row in usage['entries'] if row['name']=='inside.txt')['folder'] is False
    assert usage['bytes'] >= 0 and usage['scanned'] >= 1
    folder_copy=moved_folder+'-copy'
    assert 'error' not in op(sid,'file_copy',path=moved_folder,target=folder_copy)
    assert op(sid,'read',path=folder_copy+'/inside.txt')['content']=='Qg=='
    assert 'error' in op(sid,'file_copy',path=moved_folder,target=folder_copy)
    folder_archive=moved_folder+'.zip'
    extracted=moved_folder+'-extracted'
    assert 'error' not in op(sid,'file_zip',path=moved_folder,target=folder_archive)
    assert 'error' not in op(sid,'file_unzip',path=folder_archive,target=extracted)
    assert op(sid,'read',path=extracted+'/'+moved_folder+'/inside.txt')['content']=='Qg=='
    assert 'error' in op(sid,'file_unzip',path=folder_archive,target=extracted)
    tar_archive=moved_folder+'.tar.gz'
    tar_extracted=moved_folder+'-tar-extracted'
    assert 'error' not in op(sid,'file_zip',path=moved_folder,target=tar_archive)
    assert 'error' not in op(sid,'file_unzip',path=tar_archive,target=tar_extracted)
    assert op(sid,'read',path=tar_extracted+'/'+moved_folder+'/inside.txt')['content']=='Qg=='
    gzip_file = 'test-gzip-' + secrets.token_hex(5) + '.txt'
    assert 'version' in op(sid, 'write', path=gzip_file, content='aGVsbG8=')
    assert 'error' not in op(sid, 'file_zip', path=gzip_file, target=gzip_file + '.gz')
    assert 'error' not in op(sid, 'file_unzip', path=gzip_file + '.gz', target=gzip_file + '.out')
    assert op(sid, 'read', path=gzip_file + '.out')['content'] == 'aGVsbG8='
    assert 'error' in op(sid, 'file_unzip', path=gzip_file + '.gz', target=gzip_file + '.out')
    assert 'error' not in op(sid,'file_trash',path=moved_folder)
    entry=next(row for row in op(sid,'trash_list')['entries'] if row['path']==moved_folder)
    assert entry['folder'] and not entry['empty']
    assert 'error' not in op(sid,'trash_restore',id=entry['id'])
    assert op(sid,'read',path=moved_folder+'/inside.txt')['content']=='Qg=='
    assert 'error' not in op(sid,'file_trash',path=moved_folder)
    entry=next(row for row in op(sid,'trash_list')['entries'] if row['path']==moved_folder)
    assert 'error' not in op(sid,'trash_delete',id=entry['id'])
    assert 'error' in op(sid,'read',path=moved_folder+'/inside.txt')
    print('PASS file isolation and conflict',sid,flush=True)

path = '/promo-' + secrets.token_hex(4)
rules = [{'from': path, 'to': '/tujuan', 'status': 301}]
try:
    assert op(3,'redirect',rules=[{'from': '/', 'to': '/tujuan', 'status': 301}])['error']
    assert op(3,'redirect',rules=rules)['rules'] == rules
    assert op(3,'info')['redirects'] == rules
    conn = http.client.HTTPConnection('127.0.0.1', 18788, timeout=10)
    conn.request('GET', path + '?a=b', headers={'Host': 'selaras.example:18788'})
    response = conn.getresponse()
    response.read()
    assert response.status == 301 and response.getheader('Location', '').endswith('/tujuan?a=b'), response.getheader('Location')
    conn.close()
finally:
    op(3,'redirect',rules=[])
assert op(3,'info')['redirects'] == []
conn = http.client.HTTPConnection('127.0.0.1', 18788, timeout=10)
conn.request('GET', path, headers={'Host': 'selaras.example:18788'})
response = conn.getresponse()
response.read()
assert response.status == 404, response.status
conn.close()
print('PASS redirect validation, Nginx apply and cleanup')
prefix = '/pref-' + secrets.token_hex(4)
try:
    assert 'error' in op(3, 'redirect', rules=[{'from': prefix + '/*', 'to': '/baru?x=1', 'status': 301}])
    assert 'error' in op(3, 'redirect', rules=[{'from': '/*', 'to': '/baru', 'status': 301}])
    assert op(3, 'redirect', rules=[{'from': prefix + '/*', 'to': '/baru', 'status': 302}])['rules'] == [
        {'from': prefix + '/*', 'to': '/baru', 'status': 302}]
    for target, expected in [(prefix + '/a/b?x=1', '/baru/a/b?x=1'),
                             (prefix + '/a/b', '/baru/a/b'),
                             (prefix + '/', '/baru/')]:
        conn = http.client.HTTPConnection('127.0.0.1', 18788, timeout=10)
        conn.request('GET', target, headers={'Host': 'selaras.example:18788'})
        response = conn.getresponse()
        response.read()
        assert response.status == 302 and response.getheader('Location', '').endswith(expected), (response.status, response.getheader('Location'))
        conn.close()
    conn = http.client.HTTPConnection('127.0.0.1', 18788, timeout=10)
    conn.request('GET', prefix, headers={'Host': 'selaras.example:18788'})
    response = conn.getresponse()
    response.read()
    assert response.status == 404, response.status
    conn.close()
finally:
    op(3, 'redirect', rules=[])
assert op(3, 'info')['redirects'] == []
print('PASS prefix wildcard redirect, suffix and query preservation')

# Per-site cron jobs are stored by the agent and written to the site account's own crontab.
jobs = [
    {'schedule': '*/5 * * * *', 'command': 'echo hera-cron >/dev/null', 'enabled': True},
    {'schedule': '@daily', 'command': 'echo hera-cron-off >/dev/null', 'enabled': False},
]
try:
    assert 'error' in op(3, 'cron', jobs=[{'schedule': '61 * * * *', 'command': 'id', 'enabled': True}])
    assert 'error' in op(3, 'cron', jobs=[{'schedule': '@daily', 'command': 'echo 50%', 'enabled': True}])
    assert op(3, 'cron', jobs=jobs)['jobs'] == jobs
    assert op(3, 'info')['cron'] == jobs
    listed = subprocess.run(['crontab', '-u', 'hp_panel_3', '-l'], check=True, capture_output=True, text=True).stdout
    assert '*/5 * * * * echo hera-cron >/dev/null' in listed and 'hera-cron-off' not in listed, listed
    assert op(3, 'cron', jobs=[])['jobs'] == [] and op(3, 'info')['cron'] == []
    assert subprocess.run(['crontab', '-u', 'hp_panel_3', '-l'], capture_output=True).returncode != 0
finally:
    op(3, 'cron', jobs=[])
print('PASS per-site cron validation, crontab apply and cleanup')

# Directory privacy hashes passwords, writes an Nginx htpasswd and enforces HTTP Basic auth.
def guarded(path, credentials=None, source=None):
    conn = http.client.HTTPConnection('127.0.0.1', 18788, timeout=10, source_address=source)
    headers = {'Host': 'selaras.example:18788'}
    if credentials:
        headers['Authorization'] = 'Basic ' + base64.b64encode(credentials.encode()).decode()
    conn.request('GET', path, headers=headers)
    response = conn.getresponse()
    response.read()
    status, challenge = response.status, response.getheader('WWW-Authenticate')
    conn.close()
    return status, challenge


try:
    assert 'error' in op(3, 'protect', paths=['members'], users=[{'name': 'tester', 'password': 'Password123!'}])
    assert 'error' in op(3, 'protect', paths=['/members'], users=[])
    assert 'error' in op(3, 'protect', paths=['/members'], users=[{'name': 'tester'}])
    saved = op(3, 'protect', paths=['/members', '/rahasia/'], users=[{'name': 'tester', 'password': 'Password123!'}])
    assert saved['protect'] == {'paths': ['/members', '/rahasia'], 'users': ['tester']} and 'hash' not in json.dumps(saved)
    assert op(3, 'info')['protect'] == saved['protect']
    # Leaving the password blank keeps the stored hash for an existing user.
    assert op(3, 'protect', paths=['/members'], users=[{'name': 'tester'}])['protect']['paths'] == ['/members']
    status, challenge = guarded('/members')
    assert status == 401 and 'Basic' in (challenge or ''), (status, challenge)
    assert guarded('/members/anak')[0] == 401
    assert guarded('/')[0] == 200
    assert guarded('/members', 'tester:salah')[0] == 401
    assert guarded('/members', 'tester:Password123!')[0] == 404
    assert guarded('/members/anak', 'tester:Password123!')[0] == 404
    assert guarded('/rahasia', 'tester:Password123!')[0] == 404
    assert op(3, 'protect', paths=[], users=[])['protect'] == {'paths': [], 'users': []}
    assert guarded('/members')[0] == 404
finally:
    op(3, 'protect', paths=[], users=[])
print('PASS directory privacy: hashed htpasswd, Nginx Basic auth and cleanup')

# Site IP block list renders deny rules and can be removed without locking out others.
try:
    assert 'error' in op(3, 'ip_block', ips=['bukan-ip'])
    assert 'error' in op(3, 'ip_block', ips=['127.0.0.1/32'])
    assert 'error' in op(3, 'ip_block', ips=['::1'])
    assert op(3, 'ip_block', ips=['203.0.113.0/24'])['ips'] == ['203.0.113.0/24']
    assert op(3, 'info')['ips'] == ['203.0.113.0/24'] and guarded('/')[0] == 200
    assert op(3, 'ip_block', ips=['127.0.0.2/32'])['ips'] == ['127.0.0.2/32']
    assert guarded('/', source=('127.0.0.2', 0))[0] == 403
    assert guarded('/')[0] == 200
    assert op(3, 'ip_block', ips=[])['ips'] == [] and op(3, 'info')['ips'] == []
    assert guarded('/', source=('127.0.0.2', 0))[0] == 200
finally:
    op(3, 'ip_block', ips=[])
print('PASS IP blocker: validation, Nginx deny and cleanup')

# Subdomain aliases are rendered on the public Nginx listener and restricted to the site's own domain.
def alias_status(host):
    conn = http.client.HTTPConnection('127.0.0.1', 18788, timeout=10)
    conn.request('GET', '/', headers={'Host': host + ':18788'})
    response = conn.getresponse()
    response.read()
    status = response.status
    conn.close()
    return status


try:
    assert 'error' in op(3, 'aliases', aliases=['selaras.example'])
    assert 'error' in op(3, 'aliases', aliases=['other.example'])
    assert 'error' in op(3, 'aliases', aliases=['www.selaras.example', 'www.selaras.example'])
    saved_aliases = op(3, 'aliases', aliases=['www.selaras.example', 'blog.selaras.example'])
    assert saved_aliases['aliases'] == ['blog.selaras.example', 'www.selaras.example']
    assert op(3, 'info')['aliases'] == saved_aliases['aliases']
    assert alias_status('www.selaras.example') == 200
    assert alias_status('blog.selaras.example') == 200
    assert alias_status('other.selaras.example') == 404
    assert op(3, 'aliases', aliases=[])['aliases'] == []
    assert alias_status('www.selaras.example') == 404
finally:
    op(3, 'aliases', aliases=[])
print('PASS subdomain aliases: validation, Nginx host routing and cleanup')

# Bounded site log tails contain this site's own Nginx access log; invalid kinds are rejected.
post('ops',dict(site=3,kind='logs',payload={'log':'other'}),400)
post('ops',dict(site=3,kind='logs',payload={'log':'access','extra':1}),400)
logs = op(3, 'logs', log='access')
assert logs['kind'] == 'access' and isinstance(logs['text'], str) and isinstance(logs['size'], int), logs
assert 'GET / HTTP/1.1' in logs['text'] and logs['size'] > 0, logs
# The log grows across repeated lab runs, so an old site log can be truncated at the 64 KiB tail.
assert logs['truncated'] is False or (logs['size'] > 65536 and len(logs['text'].encode()) <= 65536), logs
summary = logs['summary']
assert summary['requests'] >= 1 and summary['bytes'] >= 0 and summary['errors'] >= 0 and summary['truncated'] is False, summary
assert op(3, 'logs', log='error')['kind'] == 'error' and 'summary' not in op(3, 'logs', log='error')
assert op(3, 'logs', log='php')['kind'] == 'php'
print('PASS per-site log tail: access log read, invalid kind rejected')

post('ops',dict(site=3,kind='resize',payload={'size':1}),400)
assert 'error' in op(3,'dns')
assert 'error' in op(3,'https')
assert 'error' in op(3,'publish',branch='main',commit='0'*40)
assert 'error' in op(3,'routing',fallback='../index.php')
assert 'error' in op(3,'routing',fallback='index.html')
assert op(3, 'routing', fallback='index.php')['routing'] == 'index.php'
assert op(3, 'info')['routing'] == 'index.php'
print('PASS invalid resize, DNS, HTTPS, routing and Git guards')
post('logout',{},204)
