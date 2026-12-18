"""Run on a lab with no active schedules or previously configured S3 targets."""
import json
from pathlib import Path
import runpy
import secrets
import socket
import subprocess
import tempfile
import time

tenant = runpy.run_path(str(Path(__file__).with_name('wsl-mail-tenants.py')))
api, login = tenant['api'], tenant['login']


def rotation(box, manual, history):
    assert not (Path('/var/backups/hera-mail') / box / 'repo').exists()
    ids = []
    for day in (1, 2, 3, 3):
        ids.append(subprocess.check_output(['/opt/hera/mailbox-backup.py', 'automatic', box,
                                            f'2026-01-0{day}', '2', '--offsite'], text=True).strip())
    assert ids[2] == ids[3]
    rows = history()
    assert {r['id'] for r in rows if r['automatic']} == set(ids[1:]) and len(rows) == 3
    assert [r['id'] for r in rows if not r['automatic']] == [manual]
    print('PASS S3 rotation, retry and manual preservation', flush=True)


def checks(admin, customer, body):
    probe = dict(body, action='test_s3')
    api('POST', 'mail', probe, customer, 403)
    assert api('POST', 'mail', probe, admin) == {'ok': True}
    assert api('POST', 'mail', dict(probe, access='', secret=''), admin)['ok']
    address = 'alice@aksara.mail.test'
    backup = dict(action='backup', address=address, offsite=True)
    status = dict(action='mail_status')
    other = login('selaras')
    try:
        with socket.socket() as offline:
            offline.bind(('127.0.0.1', 0))
            endpoint = 'http://127.0.0.1:' + str(offline.getsockname()[1])
            for changes, expected in ((dict(secret='wrong-secret'), 'ditolak'),
                                      (dict(endpoint=endpoint), 'dijangkau')):
                before = api('POST', 'mail', status, customer)
                failed = api('POST', 'mail', dict(probe, **changes), admin, expect_error=True)
                assert expected in failed['error'], failed
                assert api('POST', 'mail', dict(probe, access='', secret=''), admin)['ok']
                assert api('POST', 'mail', status, customer) == before
                api('POST', 'mail', dict(body, **changes), admin)
                failed = api('POST', 'mail', backup, customer, expect_error=True)
                assert expected in failed['error'], failed
                row = api('POST', 'mail', status, customer)['backups'][0]
                assert row['address'] == address and expected in row['error'] and row['lastSuccess']
                assert address not in str(api('POST', 'mail', status, other))
                api('POST', 'mail', body, admin)
                print('PASS probe and backup failure:', expected, flush=True)
        job = row['jobs'][0]
        saved = api('POST', 'mail', dict(action='retry_now', address=address,
                                         kind='manual', token=job['token']), customer)
        row = saved['backups'][0]
        assert row['snapshot'] == saved['result'] and not row.get('error')
        print('PASS recovery clears alert and tenant isolation', flush=True)
    finally:
        api('POST', 'logout', {}, other, 204)


def exercise(root):
    config = Path('/etc/hera-mail')
    assert not list(config.glob('offsite-*.json')) and not list(config.glob('s3-last-*.json'))
    assert not any(json.loads(p.read_text())['enabled'] for p in config.glob('schedule-*.json'))
    admin, customer = tenant['login']('admin'), login('aksara')
    domains = api('GET', 'mail', cookie=admin)['domains']
    access, secret = secrets.token_hex(8), secrets.token_hex(20)
    (root / 'mail-test').mkdir()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        host = '127.0.0.1:' + str(sock.getsockname()[1])
    server = subprocess.Popen(['rclone', 'serve', 's3', str(root), '--addr', host,
                               '--auth-key', access + ',' + secret])
    created = []
    try:
        time.sleep(0.6)
        assert server.poll() is None
        for domain in domains:
            body = dict(action='offsite', enabled=True, domain=domain, bucket='mail-test',
                        endpoint='http://' + host, region='us-east-1', access=access, secret=secret)
            api('POST', 'mail', body, customer, 403)
            api('POST', 'mail', dict(body, endpoint='http://example.com'), admin, expect_error=True)
            created.append(config / ('offsite-' + domain + '.json'))
            result = api('POST', 'mail', body, admin)
            assert secret not in str(result) and access not in str(result)
            assert created[-1].stat().st_mode & 0o777 == 0o600
            if domain == 'aksara.mail.test':
                api('POST', 'mail', dict(action='backup', address='alice@aksara.mail.test', offsite=True), customer)
                checks(admin, customer, body)
                assert not list(root.rglob('.probe-*'))
        assert host not in str(api('GET', 'mail', cookie=customer))
        tenant['main'](True, rotation)
        for domain in domains:
            assert list((root / 'mail-test' / 'hera-mail' / domain).glob('*/config'))
    finally:
        tested = {'alice@aksara.mail.test', 'budi@selaras.mail.test'}
        tested.update(p.parent.name for p in root.glob('mail-test/hera-mail/*/recovery-*/config'))
        for path in created + [config / ('s3-last-' + key + '.json') for key in tested]:
            path.unlink(missing_ok=True)
        server.terminate()
        server.wait()
        for cookie in (admin, customer):
            api('POST', 'logout', {}, cookie, 204)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp))
