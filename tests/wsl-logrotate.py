"""Exercise the generated logrotate policy while a writer keeps the log file open, as OpenLiteSpeed does.

Uses the real `logrotate` binary and the policy written by `sitelogs.prepare()` (copytruncate, compress,
delaycompress, rotate 4) in an isolated directory; does not touch the real `/var/log/hera-sites` logs.
"""
from pathlib import Path
import gzip
import grp
import os
import pwd
import secrets
import shutil
import subprocess
import sys
import time

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / 'lab'))
import sitelogs

LOGROTATE = Path('/usr/sbin/logrotate')
WRITER = """import os, sys, time
fd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
line = b'127.0.0.1 - - [27/Dec/2026:02:00:00 +0000] "GET /logrotate HTTP/1.1" 200 100\\n'
while True:
    os.write(fd, line)
    time.sleep(0.01)
"""


def main():
    assert LOGROTATE.is_file(), 'logrotate binary is not installed'
    service = (BASE / 'deploy/hera-logrotate.service').read_text()
    timer = (BASE / 'deploy/hera-logrotate.timer').read_text()
    assert 'ExecStart=/usr/sbin/logrotate -s /var/lib/hera-logrotate.state /etc/logrotate.d/hera-sites' in service, service
    assert 'ConditionPathExists=/etc/logrotate.d/hera-sites' in service, service
    assert 'OnUnitActiveSec=15min' in timer and 'Unit=hera-logrotate.service' in timer, timer
    assert 'WantedBy=timers.target' in timer, timer
    account = pwd.getpwnam('hera-nginx')
    group = grp.getgrgid(account.pw_gid)
    assert sitelogs.prepare() is True, 'sitelogs.prepare() failed'
    policy = Path('/etc/logrotate.d/hera-sites').read_text()
    for line in ('size 5M', 'rotate 4', 'missingok', 'notifempty', 'compress', 'delaycompress',
                 'copytruncate', 'su hera-nginx hera-nginx'):
        assert line in policy, (line, policy)

    base = Path('/var/log') / ('hera-logrotate-' + secrets.token_hex(4))
    logs = base / 'logs'
    state = base / 'state'
    config = base / 'policy'
    writer = None
    try:
        logs.mkdir(parents=True, mode=0o750)
        os.chown(base, 0, group.gr_gid)
        base.chmod(0o750)
        os.chown(logs, account.pw_uid, group.gr_gid)
        logs.chmod(0o750)
        rotated = policy.replace('/var/log/hera-sites', str(logs)).replace('size 5M', 'size 2k')
        config.write_text(rotated)
        config.chmod(0o644)
        check = subprocess.run([str(LOGROTATE), '-d', str(config)], capture_output=True, text=True, timeout=30)
        assert check.returncode == 0, check.stderr

        log = logs / 'hp_panel_3.access.log'
        writer = subprocess.Popen(['runuser', '-u', 'hera-nginx', '--', 'python3', '-u', '-c', WRITER, str(log)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        deadline = time.time() + 10
        while time.time() < deadline:
            if log.exists() and log.stat().st_size >= 2048:
                break
            assert writer.poll() is None, writer.stderr.read().decode()
            time.sleep(0.05)
        else:
            raise AssertionError('writer did not fill the log up to size threshold')

        def rotate(force=False):
            argv = [str(LOGROTATE), '-s', str(state)] + (['-f'] if force else []) + [str(config)]
            result = subprocess.run(argv, capture_output=True, text=True, timeout=30)
            assert result.returncode == 0, (argv, result.stdout, result.stderr)
            assert result.stderr.strip() == '', (argv, result.stderr)

        def wait_written():
            deadline = time.time() + 3
            while time.time() < deadline:
                if log.exists() and log.stat().st_size > 0:
                    return
                assert writer.poll() is None, writer.stderr.read().decode()
                time.sleep(0.02)
            raise AssertionError('writer did not write after rotation')

        rotate()  # size-based rotation while the writer holds the file descriptor open
        assert (logs / 'hp_panel_3.access.log.1').is_file(), 'first rotation did not create .1'
        assert not (logs / 'hp_panel_3.access.log.2.gz').exists(), 'delaycompress should leave .1 uncompressed'
        wait_written()
        before = log.stat().st_size
        deadline = time.time() + 5
        while time.time() < deadline and log.stat().st_size <= before:
            time.sleep(0.05)
        assert 0 < log.stat().st_size < 65536, f'copytruncate left an oversized current log: {log.stat().st_size}'
        data = log.read_bytes()
        assert b'\x00' not in data and data.endswith(b'\n'), 'current log is sparse or truncated mid-line after copytruncate'

        for _ in range(4):
            wait_written()
            rotate(force=True)
        expected = {'hp_panel_3.access.log.1', 'hp_panel_3.access.log.2.gz',
                    'hp_panel_3.access.log.3.gz', 'hp_panel_3.access.log.4.gz'}
        present = {p.name for p in logs.iterdir() if p.name.startswith('hp_panel_3.access.log.')}
        assert present == expected, (present, expected)
        assert not (logs / 'hp_panel_3.access.log.4').exists(), '.4 should be compressed'
        for suffix in ('.2.gz', '.3.gz', '.4.gz'):
            with gzip.open(logs / ('hp_panel_3.access.log' + suffix), 'rt', encoding='utf-8') as handle:
                lines = [line for line in handle if line.strip()]
            assert lines and all('"GET /logrotate HTTP/1.1" 200 100' in line for line in lines), suffix
        assert writer.poll() is None, 'writer exited during rotations'
        print('PASS logrotate policy: copytruncate, delaycompress, compression and rotate 4 with open writer')
    finally:
        if writer is not None:
            writer.terminate()
            try:
                writer.wait(timeout=5)
            except subprocess.TimeoutExpired:
                writer.kill()
        shutil.rmtree(base, ignore_errors=True)


if __name__ == '__main__':
    main()
