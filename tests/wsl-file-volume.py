"""Optional WSL integration: two disposable ext4 volumes and the real chroot worker.

Run as root in a private mount namespace:
  unshare --mount --propagation private python3 -B tests/wsl-file-volume.py
Existing site volumes remain outside the private bind mount.
"""
import base64
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

if os.geteuid() != 0 or os.stat('/proc/self/ns/mnt').st_ino == os.stat('/proc/1/ns/mnt').st_ino:
    raise SystemExit('Run as root in a private mount namespace.')
for line in Path('/proc/self/mountinfo').read_text().splitlines():
    optional = line.split(' - ', 1)[0].split()[6:]
    if any(item.startswith('shared:') for item in optional):
        raise SystemExit('Mount propagation must be private throughout the namespace.')

worker = Path(__file__).resolve().parents[1] / 'lab' / 'sitefiles.py'
sites = Path('/srv/hera/sites')
if not sites.is_dir():
    raise SystemExit('The existing /srv/hera/sites mountpoint is required.')

runner = '''import pwd,runpy,sys
from types import SimpleNamespace
name, uid, path, kind = sys.argv[1:]
pwd.getpwnam = lambda unused: SimpleNamespace(pw_uid=int(uid), pw_gid=int(uid))
sys.argv = [path, name, kind]
runpy.run_path(path, run_name="__main__")
'''


def cmd(*args):
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL)


def op(name, uid, kind, **payload):
    result = subprocess.run([sys.executable, '-B', '-c', runner, name, str(uid), str(worker), kind],
                            input=json.dumps(payload), text=True, capture_output=True)
    if result.returncode:
        raise AssertionError(f'{name}/{kind} failed: {result.stderr}')
    return json.loads(result.stdout)


with tempfile.TemporaryDirectory(prefix='hera-volume-test-') as temp:
    root = Path(temp)
    staging = root / 'sites'
    staging.mkdir()
    fixtures = [('hp_panel_810001', 31001), ('hp_panel_810002', 31002)]
    for name, _ in fixtures:
        (staging / name).mkdir()
    mounted = []
    bound = False
    probe_dir = None
    try:
        cmd('mount', '--bind', str(staging), str(sites))
        bound = True
        for name, uid in fixtures:
            image = root / (name + '.ext4')
            with image.open('wb') as stream:
                stream.truncate(32 * 1024 * 1024)
            cmd('mkfs.ext4', '-q', '-F', str(image))
            volume = sites / name
            cmd('mount', '-o', 'loop,nodev,nosuid,noexec', str(image), str(volume))
            mounted.append(volume)
            os.chown(volume, uid, uid)
            volume.chmod(0o700)

        # Read filesystem counters as an unrelated unprivileged account, without
        # being able to open or list either site's private directory.
        (sites / 'hp_panel_810003').mkdir()
        (sites / 'hp_panel_810004').symlink_to(sites / fixtures[0][0])
        # The probe runs as an unrelated unprivileged UID, so the runner's home/workspace may be unreadable.
        # Copy the lab modules to a world-readable temporary directory instead of importing from the checkout.
        probe_dir = Path(tempfile.mkdtemp(prefix='hera-monitor-probe-'))
        probe_dir.chmod(0o755)
        for source in worker.parent.glob('*.py'):
            target = probe_dir / source.name
            shutil.copyfile(source, target)
            target.chmod(0o644)
        monitor_dir = probe_dir
        probe = '''import os,sys
sys.path.insert(0, sys.argv[1])
import monitor
host = monitor.Host()
stat = host.site_volume({'id': 810001})
assert stat.f_blocks > 0 and stat.f_files > 0
for value in (810003, 810004, -1, '../etc', True):
    try:
        host.site_volume({'id': value})
    except (OSError, ValueError):
        pass
    else:
        raise AssertionError('unmounted, symlink or invalid site accepted')
'''
        def unprivileged():
            os.setgroups([])
            os.setgid(31002)
            os.setuid(31002)
        subprocess.run([sys.executable, '-B', '-c', probe, str(monitor_dir)], check=True, preexec_fn=unprivileged)

        one, uid1 = fixtures[0]
        two, uid2 = fixtures[1]
        content = base64.b64encode(b'volume test').decode()
        assert 'version' in op(one, uid1, 'write', path='source.txt', content=content)
        assert op(one, uid1, 'read', path='source.txt')['content'] == content
        assert 'error' in op(two, uid2, 'read', path='source.txt')
        assert 'error' in op(one, uid1, 'read', path='../fixture_two/source.txt')
        assert 'error' not in op(one, uid1, 'file_copy', path='source.txt', target='copy.txt')
        assert 'error' not in op(one, uid1, 'file_move', path='copy.txt', target='moved.txt')
        assert 'error' not in op(one, uid1, 'file_chmod', path='moved.txt', mode='0644')
        entry = next(item for item in op(one, uid1, 'list', path='')['entries'] if item['name'] == 'moved.txt')
        assert entry['mode'] == 0o644 and isinstance(entry['modified'], int)
        assert 'error' not in op(one, uid1, 'mkdir', path='folder')
        assert 'version' in op(one, uid1, 'write', path='folder/nested.txt', content=content)
        assert 'version' in op(one, uid1, 'write', path='folder/Café.txt', content=content)
        assert 'error' not in op(one, uid1, 'file_copy', path='folder', target='folder-copy')
        assert 'error' not in op(one, uid1, 'file_move', path='folder-copy', target='folder-moved')
        assert op(one, uid1, 'read', path='folder-moved/nested.txt')['content'] == content
        found = op(one, uid1, 'file_search', path='', query='nested', hidden=True)
        assert {row['path'] for row in found['entries']} == {'folder/nested.txt', 'folder-moved/nested.txt'}
        assert len(op(one, uid1, 'file_search', path='', query='CAFÉ', hidden=True)['entries']) == 2
        assert not op(two, uid2, 'file_search', path='', query='nested', hidden=True)['entries']
        (sites / one / 'link').symlink_to('/etc/passwd')
        assert 'error' in op(one, uid1, 'read', path='link')
        os.link(sites / one / 'source.txt', sites / one / 'hardlink')
        assert 'error' in op(one, uid1, 'read', path='hardlink')
        (sites / one / 'hardlink').unlink()
        assert 'error' not in op(one, uid1, 'file_zip', path='moved.txt', target='archive.zip')
        assert 'error' not in op(one, uid1, 'file_unzip', path='archive.zip', target='extracted')
        assert op(one, uid1, 'read', path='extracted/moved.txt')['content'] == content
        legacy = io.BytesIO()
        with zipfile.ZipFile(legacy, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('cafe.txt', b'legacy encoding')
        raw = legacy.getvalue().replace(b'cafe.txt', b'caf\x82.txt')
        legacy_path = sites / one / 'legacy.zip'
        legacy_path.write_bytes(raw)
        os.chown(legacy_path, uid1, uid1)
        assert 'error' not in op(one, uid1, 'file_unzip', path='legacy.zip', target='legacy')
        assert op(one, uid1, 'read', path='legacy/café.txt')['content'] == base64.b64encode(b'legacy encoding').decode()
        assert 'error' not in op(one, uid1, 'file_trash', path='moved.txt')
        trashed = next(item for item in op(one, uid1, 'trash_list')['entries'] if item['path'] == 'moved.txt')
        assert 'error' in op(two, uid2, 'trash_restore', id=trashed['id'])
        assert 'error' not in op(one, uid1, 'trash_restore', id=trashed['id'])
        args = dict(path='upload.bin', upload='a' * 64, size=6)
        assert op(one, uid1, 'upload_start', **args)['offset'] == 0
        assert op(one, uid1, 'upload_chunk', **args, offset=0, content='YWJj')['offset'] == 3
        assert op(one, uid1, 'upload_start', **args)['offset'] == 3
        assert 'error' not in op(one, uid1, 'upload_cancel', **args)
        assert 'error' in op(one, uid1, 'read', path='upload.bin')
        assert op(one, uid1, 'upload_start', **args)['offset'] == 0
        assert op(one, uid1, 'upload_chunk', **args, offset=0, content='YWJjZGVm')['offset'] == 6
        assert 'error' not in op(one, uid1, 'upload_finish', **args)
        assert 'error' not in op(one, uid1, 'upload_cancel', **args)
        assert op(one, uid1, 'read', path='upload.bin')['content'] == 'YWJjZGVm'
        assert op(one, uid1, 'disk_usage', path='')['scanned'] >= 1
        print('PASS disposable ext4 volumes, chroot worker, file operations and cross-site isolation', flush=True)
    finally:
        if probe_dir is not None:
            shutil.rmtree(probe_dir, ignore_errors=True)
        for volume in reversed(mounted):
            cmd('umount', str(volume))
        if bound:
            cmd('umount', str(sites))
