"""Cross-host restore must remap volume ownership to the target site account, not carry source UIDs."""
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import siterestore

TARGET = (4242, 4343)
COMMIT = 'a' * 40 + '-' + 'a' * 10


def main():
    with tempfile.TemporaryDirectory(prefix='hera-owner-test-') as tmp:
        root = Path(tmp)
        source = root / 'snapshot'
        release = source / '.hera-releases' / COMMIT
        release.mkdir(parents=True)
        (release / 'index.php').write_text('<?php echo "ok";\n')
        (release / 'nested').mkdir()
        (release / 'nested' / 'data.txt').write_text('payload')
        (release / 'link').symlink_to('nested/data.txt')
        lost = source / 'lost+found'
        lost.mkdir()
        (lost / 'kept').write_text('filesystem metadata')
        work = root / 'work'
        work.mkdir()

        def cmd(*argv, timeout=300, **kwargs):
            if argv[0] == 'cp':
                assert argv[-2] == str(source) + '/.'
                shutil.copytree(source, Path(argv[-1]), symlinks=True, dirs_exist_ok=True)
            return b''

        lchown, chown = [], []

        def fake_lchown(path, uid, gid):
            lchown.append((Path(path), uid, gid))

        def fake_chown(path, uid, gid):
            chown.append((Path(path), uid, gid))

        # root on a real host; patched here so the regression test runs without privileges.
        with patch.object(siterestore, 'cmd', cmd), \
             patch.object(siterestore.os, 'lchown', fake_lchown), \
             patch.object(siterestore.os, 'chown', fake_chown), \
             patch.object(siterestore.pwd, 'getpwnam',
                          lambda name: SimpleNamespace(pw_uid=TARGET[0], pw_gid=TARGET[1])):
            siterestore.stage_volume(work, {'linux_user': 'hp_panel_9'},
                                     {'release': COMMIT}, source, 64 * 1024**2)

        mount = work / 'mount'
        def targets(calls):
            return {path.relative_to(mount).as_posix(): (uid, gid) for path, uid, gid in calls}

        entries = targets(lchown)
        expected = {
            '.hera-releases', '.hera-releases/' + COMMIT,
            '.hera-releases/' + COMMIT + '/index.php',
            '.hera-releases/' + COMMIT + '/nested',
            '.hera-releases/' + COMMIT + '/nested/data.txt',
            '.hera-releases/' + COMMIT + '/link',
        }
        assert expected <= set(entries), sorted(expected - set(entries))
        for entry in expected:
            assert entries[entry] == TARGET, (entry, entries[entry])
        assert not any(part.startswith('lost+found') for part in entries), entries
        assert [(path, uid, gid) for path, uid, gid in chown if path == mount] == [(mount, *TARGET)]
        # The symlink itself is chowned without touching the file it points to.
        assert (mount / '.hera-releases' / COMMIT / 'link').is_symlink()

        # Direct helper coverage: a second call must skip lost+found and never follow symlinks.
        calls = []
        siterestore.remap_owners(mount, 6000, 6001,
                                 chown=lambda path, uid, gid: calls.append((Path(path), uid, gid)))
        relative = {path.relative_to(mount).as_posix() for path, _, _ in calls}
        assert not any(part.startswith('lost+found') for part in relative)
        assert 'lost+found/kept' not in relative
        assert any(uid == 6000 and gid == 6001 for _, uid, gid in calls)

        # Journal and temporary database option files are root-only (0600), even over a loose temp file.
        secret = work / 'client.ini'
        secret.with_suffix('.tmp').write_text('old')
        secret.with_suffix('.tmp').chmod(0o644)
        siterestore.store(secret, '[client]\npassword=temp\n')
        assert secret.read_text() == '[client]\npassword=temp\n'
        assert secret.stat().st_mode & 0o777 == 0o600, oct(secret.stat().st_mode)
        assert not secret.with_suffix('.tmp').exists()
        print('restore owner remap OK')


if __name__ == '__main__':
    main()
