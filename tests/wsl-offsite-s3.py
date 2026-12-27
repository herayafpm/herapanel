"""Exercise panel-state offsite backup through Restic's rclone backend against a local S3-compatible server.

This is a real Restic repository stored through `rclone serve s3` (not a real cloud account): it proves the
`rclone:` repository path, offsite init/copy/retention, and restore work with the existing panelstate helpers.
"""
from pathlib import Path
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / 'lab'))
import panelstate

WORK = Path('/var/lib/hera-lab/offsite-s3-' + secrets.token_hex(5))


def free_port():
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def wait_port(port, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=1):
                return
        except OSError:
            time.sleep(.1)
    raise RuntimeError('rclone serve s3 did not start')


def main():
    assert shutil.which('rclone') and shutil.which('restic'), 'rclone and restic are required'
    port = free_port()
    local_root = WORK / 'local'
    payload = WORK / 'payload'
    restored = WORK / 'restored'
    s3_root = WORK / 's3'
    password = WORK / 'offsite-password'
    repository = WORK / 'offsite-repository'
    rclone_config = WORK / 'rclone.conf'
    WORK.mkdir(mode=0o700, parents=True)
    s3_root.mkdir()
    payload.mkdir()
    (payload / 'state.txt').write_text('panel-state-ok\n')
    rclone_config.write_text(f'''[hera]
type = s3
provider = Other
env_auth = false
access_key_id = acc
secret_access_key = sec
endpoint = http://127.0.0.1:{port}
force_path_style = true
region = us-east-1
''')
    rclone_config.chmod(0o600)
    password.write_text('offsite-secret\n')
    password.chmod(0o600)
    repository.write_text('rclone:hera:repo\n')
    repository.chmod(0o600)
    os.environ['RCLONE_CONFIG'] = str(rclone_config)
    server = subprocess.Popen(
        ['rclone', 'serve', 's3', '--addr', f'127.0.0.1:{port}', '--auth-key', 'acc,sec', str(s3_root)],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    old_offsite = panelstate.OFFSITE_REPO, panelstate.OFFSITE_PASSWORD
    try:
        wait_port(port)
        panelstate.OFFSITE_REPO = repository
        panelstate.OFFSITE_PASSWORD = password
        panelstate.init_repo(local_root)
        panelstate.restic(local_root, 'backup', '--tag', panelstate.TAG, str(payload / 'state.txt'))
        first = json.loads(panelstate.restic(local_root, 'snapshots', '--json', '--tag', panelstate.TAG))[0]['id']
        (payload / 'state.txt').write_text('panel-state-updated\n')
        panelstate.restic(local_root, 'backup', '--tag', panelstate.TAG, str(payload / 'state.txt'))
        snapshots = json.loads(panelstate.restic(local_root, 'snapshots', '--json', '--tag', panelstate.TAG))
        second = snapshots[-1]['id']
        assert second != first

        panelstate.offsite_init()
        panelstate.offsite_init()  # idempotent when the remote repository already exists
        assert (s3_root / 'repo' / 'config').is_file(), 'Restic repository was not created in S3 storage'
        def offsite_ids():
            rows = json.loads(panelstate.offsite_cmd('snapshots', '--json', '--tag', panelstate.TAG).stdout)
            return rows

        result = panelstate.offsite_copy(local_root, first)
        assert result['ok'] and result['snapshot'] == first, result
        rows = offsite_ids()
        assert len(rows) == 1 and rows[0].get('original') == first, rows
        result = panelstate.offsite_copy(local_root, second, keep=1)
        assert result['ok'] and result['snapshot'] == second, result

        rows = offsite_ids()
        assert len(rows) == 1 and rows[0].get('original') == second, rows
        remote_id = rows[0]['id']
        try:
            panelstate.offsite_copy(local_root, first, keep=1)
        except ValueError as error:
            assert 'tidak ditemukan' in str(error), error
        else:
            raise AssertionError('copying an older snapshot with --keep 1 must fail verification after pruning')
        rows = offsite_ids()
        assert len(rows) == 1 and rows[0]['id'] == remote_id and rows[0].get('original') == second, rows

        restored.mkdir()
        panelstate.run(['restic', '--repository-file', str(repository), '-p', str(password),
                        'restore', remote_id, '--target', str(restored)], timeout=120, env=panelstate.restic_env())
        matches = list(restored.rglob('state.txt'))
        assert len(matches) == 1 and matches[0].read_text() == 'panel-state-updated\n', matches
        print('PASS offsite Restic rclone S3 backend: init, copy, keep retention, prune verification and restore')
    finally:
        panelstate.OFFSITE_REPO, panelstate.OFFSITE_PASSWORD = old_offsite
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
        shutil.rmtree(WORK, ignore_errors=True)


if __name__ == '__main__':
    main()
