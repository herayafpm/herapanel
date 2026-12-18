"""Exercise real internal delivery on the two synthetic lab accounts only."""
from email import message_from_bytes
from email.policy import default
from pathlib import Path
import json
import runpy
import secrets
import socket
import subprocess
import tempfile
import time

helpers = runpy.run_path(str(Path(__file__).with_name('wsl-mail-controls.py')))
api, login, mail = (helpers[k] for k in ('api', 'login', 'mail'))
config = Path('/etc/hera-mail')
broker = runpy.run_path('/opt/hera/mail-admin.py')


def messages(client):
    assert client.select("INBOX")[0] == "OK"
    rc, data = client.uid('SEARCH', None, 'HEADER', 'X-Hera-S3', '""')
    assert rc == 'OK'
    return set(data[0].split())


def check(root):
    boxes = [mail.ALICE, mail.BUDI]
    assert not any(json.loads(p.read_text())['enabled'] for p in config.glob('schedule-*.json'))
    assert all(not list(config.glob(pattern)) for pattern in ('notice-*.json', 'offsite-*.json', 'retry-*.json', 's3-last-*.json'))
    admin, a, b = map(login, ('admin', 'aksara', 'selaras'))
    access, secret = secrets.token_hex(10), secrets.token_hex(20)
    (root/'mail-test').mkdir()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        host = '127.0.0.1:' + str(sock.getsockname()[1])
    server = subprocess.Popen(['rclone', 'serve', 's3', str(root), '--addr', host,
                               '--auth-key', access + ',' + secret])
    paths = []
    try:
        time.sleep(.6)
        assert server.poll() is None
        with mail.imap(boxes[0]) as alice, mail.imap(boxes[1]) as budi:
            for box, owner, foreign, inbox, neighbor in ((boxes[0], a, b, alice, budi),
                                                         (boxes[1], b, a, budi, alice)):
                domain = box.split('@')[1]
                recipient = box
                foreign_box = boxes[1] if box == boxes[0] else boxes[0]
                for action in ('test_notice', 'notice_recipient'):
                    request = dict(action=action, domain=domain, recipient=box)
                    api('POST','mail',request,foreign,403)
                    api('POST','mail',dict(request,recipient=foreign_box),owner,403)
                    api('POST','mail',dict(request,recipient=foreign_box),admin,expect_error=True)
                    for bad in [None, [box], 'unknown-'+secrets.token_hex(8)+'@'+domain,
                                'bad..user@'+domain, 'user\r\nBcc: x@'+domain]:
                        api('POST','mail',dict(request,recipient=bad),owner,expect_error=True)
                before, other = messages(inbox), messages(neighbor)
                probe = dict(action='test_notice',domain=domain,recipient=box)
                api('POST','mail',dict(probe,recipient=''),owner,expect_error=True)
                api('POST','mail',probe,owner)
                uid, = messages(inbox) - before
                _, parts = inbox.uid('FETCH',uid,'(BODY.PEEK[])')
                test = message_from_bytes(parts[0][1],policy=default)
                assert test['To'] == box and test['X-Hera-S3'] == 'test'
                assert messages(neighbor) == other and not broker['notice_path'](domain).exists()
                if box == mail.ALICE:
                    listing = api('GET','mail',cookie=owner)
                    for alias in listing['aliases']:
                        api('POST','mail',dict(probe,recipient=alias['address']),owner,expect_error=True)
                    box = next(m['address'] for m in listing['mailboxes'] if m['address'].startswith('recovery-'))
                    paths.append(broker['notice_path'](domain))
                    saved = api('POST','mail',dict(probe,action='notice_recipient'),owner)
                    assert saved['schedules'][0]['recipient'] == recipient
                    assert paths[-1].stat().st_mode & 0o777 == 0o600
                    assert recipient not in str(api('GET','mail',cookie=foreign))
                print('PASS',domain,'recipient validation, test mail and scope',flush=True)
                paths.extend([config/('offsite-'+domain+'.json'), config/('retry-'+domain+'.json'),
                              config/('s3-last-'+box+'.json')])
                before, other = messages(inbox), messages(neighbor)
                target = dict(action='offsite', domain=domain, enabled=True, bucket='mail-test',
                              endpoint='http://' + host, region='us-east-1', access=access, secret=secret)
                api('POST','mail',dict(target,secret='invalid'),admin)
                api('POST','mail',dict(action='retry_policy',domain=domain,limit=1,initial=30,maximum=60),owner)
                request = dict(action='backup',address=box,offsite=True)
                api('POST','mail',request,foreign,403)
                api('POST','mail',request,owner,expect_error=True)
                assert messages(inbox) == before

                def retry(fail):
                    job = api('POST','mail',dict(action='mail_status'),owner)['backups'][0]['jobs'][0]
                    api('POST','mail',dict(action='retry_now',address=box,kind='manual',token=job['token']),
                        owner,expect_error=fail)

                retry(True)
                failed = messages(inbox) - before
                assert len(failed) == 1, failed
                retry(True)
                subprocess.run(['systemctl','start','hera-mail-backup.service'],check=True)
                state = json.loads(paths[-1].read_text())
                incident = state['incidents']['manual']
                # Replay the delivery as if the broker lost its local acknowledgement.
                broker['deliver_notice'](box, dict(incident=incident, kind='manual', recovered=False, recipient=recipient,
                                                  time=state['history'][0]['time']))
                assert messages(inbox) - before == failed
                assert messages(neighbor) == other
                api('POST','mail',target,admin)
                retry(False)
                subprocess.run(['systemctl','start','hera-mail-backup.service'],check=True)
                recovered = messages(inbox) - before - failed
                assert len(recovered) == 1
                assert messages(neighbor) == other
                for uid, phase in ((next(iter(failed)), 'limit'),(next(iter(recovered)), 'recovered')):
                    rc, parts = inbox.uid('FETCH',uid,'(BODY.PEEK[])')
                    note = message_from_bytes(parts[0][1],policy=default)
                    assert note['To'] == recipient and note['X-Hera-S3'] == phase
                    assert incident in note['Message-ID'] and box in note.get_content()
                    assert all(v not in str(note) for v in (access, secret, host, 'invalid-secret'))
                assert not json.loads(paths[-1].read_text())['outbox']
                if recipient != box:
                    assert not subprocess.check_output(['doveadm','-c',config/'dovecot.conf','search',
                        '-u',box,'mailbox','INBOX','header','Message-ID',incident]).strip()
                    reset = api('POST','mail',dict(probe,action='notice_recipient',recipient=''),owner)
                    assert reset['schedules'][0]['recipient'] == ''
                print('PASS',domain,'one limit, one recovery, replay deduplicated, neighbor unchanged',flush=True)
    finally:
        for path in paths:
            path.unlink(missing_ok=True)
        server.terminate()
        server.wait()
        for cookie in (admin,a,b):
            api('POST','logout',{},cookie,204)


with tempfile.TemporaryDirectory() as tmp:
    check(Path(tmp))
