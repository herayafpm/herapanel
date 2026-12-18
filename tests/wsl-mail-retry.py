"""Lab-only S3 interruption test using the installed one-minute timer."""
from datetime import datetime
from pathlib import Path
import json
import runpy
import secrets
import socket
import subprocess
import tempfile
import time

helpers = runpy.run_path(str(Path(__file__).with_name('wsl-mail-controls.py')))
api, login = helpers['api'], helpers['login']
box = 'alice@aksara.mail.test'
config = Path('/etc/hera-mail/offsite-aksara.mail.test.json')
state = Path('/etc/hera-mail/s3-last-' + box + '.json')


def test(root):
    assert not config.exists() and not state.exists()
    assert not any(json.loads(p.read_text())['enabled'] for p in config.parent.glob('schedule-*.json'))
    admin, owner, other = map(login, ('admin', 'aksara', 'selaras'))
    access, secret = secrets.token_hex(8), secrets.token_hex(20)
    (root / 'mail-test').mkdir()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        host = '127.0.0.1:' + str(sock.getsockname()[1])

    def start():
        process = subprocess.Popen(['rclone', 'serve', 's3', str(root), '--addr', host,
                                    '--auth-key', access + ',' + secret])
        time.sleep(.6)
        assert process.poll() is None
        return process

    def post(action, **fields):
        return api('POST', 'mail', dict(action=action, address=box, **fields), owner)

    server = start()
    try:
        body = dict(domain='aksara.mail.test', enabled=True, bucket='mail-test',
                    endpoint='http://' + host, region='us-east-1', access=access, secret=secret)
        api('POST', 'mail', dict(action='test_s3', **body), admin)
        api('POST', 'mail', dict(action='offsite', **body), admin)
        server.terminate()
        server.wait()
        api('POST', 'mail', dict(action='backup', address=box, offsite=True), owner, expect_error=True)
        api('POST', 'mail', dict(action='backup_history', address=box), other, 403)
        first = post('mail_status')['backups'][0]
        assert 'dijangkau' in first['error']
        assert (datetime.fromisoformat(first['nextRetry']) - datetime.fromisoformat(first['time'])).total_seconds() == 60
        subprocess.run(['systemctl', 'start', 'hera-mail-backup.service'], check=True)
        assert len(post('backup_history')['history']) == 1
        print('PASS outage, history isolation, no early retry', flush=True)
        server = start()
        # Simulate a write that reached S3 before its acknowledgement was lost.
        job = json.loads(state.read_text())['pending']['manual']['job']
        saved = subprocess.check_output(['/opt/hera/mailbox-backup.py', 'backup', box,
                                         '--offsite', '--job', job], text=True).strip()
        deadline = time.monotonic() + 155
        while time.monotonic() < deadline:
            rows = post('backup_history')['history']
            if len(rows) > 1:
                break
            time.sleep(3)
        assert len(rows) == 2 and rows[0]['attempt'] == 2 and rows[0]['snapshot'] == saved, rows
        latest = post('mail_status')['backups'][0]
        assert not any(k in latest for k in ('error', 'pendingError', 'nextRetry'))
        assert [s['id'] for s in post('snapshots', offsite=True)['snapshots']] == [saved]
        print('PASS timer recovery, single snapshot and cleared alert', flush=True)
        time.sleep(35)  # Allow the dashboard to observe the recovered state.
    finally:
        config.unlink(missing_ok=True)
        state.unlink(missing_ok=True)
        server.terminate()
        server.wait()
        for cookie in (admin, owner, other):
            api('POST', 'logout', {}, cookie, 204)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        test(Path(tmp))
