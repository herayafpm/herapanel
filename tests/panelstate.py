"""Unit checks for panel state manifest validation, ownership remapping and snapshot selection."""
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import panelstate

real_lstat = os.lstat


def expect_value_error(call, text):
    try:
        call()
    except ValueError as exc:
        assert text.lower() in str(exc).lower(), str(exc)
    else:
        raise AssertionError('expected ValueError')


def fake_stat(uid, gid):
    def lstat(path):
        info = real_lstat(path)
        return SimpleNamespace(st_mode=info.st_mode, st_uid=uid, st_gid=gid)
    return lstat


with tempfile.TemporaryDirectory(prefix='hera-panelstate-test-') as tmp:
    root = Path(tmp)
    # Path allowlist and manifest validation.
    assert panelstate.validate_paths(['/etc/hera', '/var/lib/hera-agent', '/etc/letsencrypt']) == [
        '/etc/hera', '/var/lib/hera-agent', '/etc/letsencrypt']
    for bad in ([], ['/etc/passwd'], ['/var/lib/hera-agent/../../etc/shadow'], ['/etc/hera', '/etc/hera']):
        expect_value_error(lambda bad=bad: panelstate.validate_paths(bad), 'jalur')
    manifest = panelstate.validate_manifest({
        'format': 1, 'created': '2026-01-01T00:00:00+00:00', 'hostname': 'src',
        'paths': ['/var/lib/hera-panel', '/etc/hera'],
        'users': {'0': 'root', '1001': 'hp_panel_5'},
        'groups': {'0': 'root', '1001': 'hp_panel_5'},
    })
    assert manifest['paths'] == ['/var/lib/hera-panel', '/etc/hera']
    expect_value_error(lambda: panelstate.validate_manifest({'format': 2}), 'Format')
    expect_value_error(lambda: panelstate.validate_manifest({
        'format': 1, 'created': 'x', 'hostname': 'x', 'paths': ['/etc/passwd'], 'users': {}, 'groups': {}}),
        'tidak diizinkan')
    expect_value_error(lambda: panelstate.validate_manifest({
        'format': 1, 'created': 'x', 'hostname': 'x', 'paths': ['/etc/hera'],
        'users': {'abc': 'root'}, 'groups': {}}), 'Peta')

    # Snapshot selection: latest, unique prefix, ambiguity and missing snapshots.
    rows = [
        {'id': 'a' * 64, 'time': '2026-01-01T00:00:00Z'},
        {'id': 'b' * 64, 'time': '2026-01-02T00:00:00Z'},
        {'id': 'b' * 63 + 'c', 'time': '2026-01-03T00:00:00Z'},
    ]
    with patch.object(panelstate, 'snapshot_list', return_value=rows):
        assert panelstate.select_snapshot('/unused', 'latest') == 'b' * 63 + 'c'
        assert panelstate.select_snapshot('/unused', 'a' * 8) == 'a' * 64
        assert panelstate.select_snapshot('/unused', 'a' * 64) == 'a' * 64
        expect_value_error(lambda: panelstate.select_snapshot('/unused', 'b' * 8), 'ambigu')
        expect_value_error(lambda: panelstate.select_snapshot('/unused', 'c' * 8), 'tidak ditemukan')
    with patch.object(panelstate, 'snapshot_list', return_value=[]):
        expect_value_error(lambda: panelstate.select_snapshot('/unused', 'latest'), 'Belum ada')

    # Name-based ownership remap works for directories, nested files, symlinks and a file root.
    tree = root / 'state'
    (tree / 'nested').mkdir(parents=True)
    (tree / 'nested' / 'data.txt').write_text('data')
    (tree / 'link').symlink_to('nested/data.txt')
    single = root / 'single.conf'
    single.write_text('x')
    users = {'0': 'root', '1001': 'src'}
    groups = {'0': 'root', '1001': 'src'}
    target_uids = {'root': 0, 'src': 5000}
    target_gids = {'root': 0, 'src': 5001}
    calls = []

    def fake_chown(path, uid, gid):
        calls.append((Path(path), uid, gid))

    with patch.object(panelstate.os, 'lstat', side_effect=fake_stat(1001, 1001)):
        panelstate.remap_tree(tree, users, groups, target_uids.__getitem__, target_gids.__getitem__, fake_chown)
    mapped = {path.relative_to(tree).as_posix(): (uid, gid) for path, uid, gid in calls}
    assert mapped == {
        '.': (5000, 5001), 'nested': (5000, 5001),
        'nested/data.txt': (5000, 5001), 'link': (5000, 5001),
    }, mapped

    calls.clear()
    with patch.object(panelstate.os, 'lstat', side_effect=fake_stat(0, 0)):
        panelstate.remap_tree(tree, users, groups, target_uids.__getitem__, target_gids.__getitem__, fake_chown)
    assert calls == []

    calls.clear()
    with patch.object(panelstate.os, 'lstat', side_effect=fake_stat(1001, 1001)):
        panelstate.remap_tree(single, users, groups, target_uids.__getitem__, target_gids.__getitem__, fake_chown)
    assert calls == [(single, 5000, 5001)], calls

    # Missing target account is a clear error instead of silently keeping the old numeric UID.
    calls.clear()
    with patch.object(panelstate.os, 'lstat', side_effect=fake_stat(1001, 1001)):
        expect_value_error(lambda: panelstate.remap_tree(
            tree, users, groups, target_uids.__getitem__,
            lambda name: (_ for _ in ()).throw(KeyError(name)), fake_chown), 'Akun sistem')
    assert calls == [], 'nothing may be partly chowned when the target group is missing'

    # Ephemeral runtime markers are dropped so the target agent rebuilds PHP roots for its profile.
    stage = root / 'stage'
    agent = stage / 'var/lib/hera-agent'
    agent.mkdir(parents=True)
    for name in ('hp_panel_5.v1', 'hp_panel_5.v1.image', 'phpmyadmin.ready',
                 'hp_panel_5.json', 'hp_panel_5.cron', 'modules.json', 'modules.lock'):
        (agent / name).write_text('x')
    (stage / 'var/lib/hera-panel').mkdir(parents=True)
    panelstate.drop_ephemeral(stage)
    assert sorted(path.name for path in agent.iterdir()) == [
        'hp_panel_5.cron', 'hp_panel_5.json', 'modules.json', 'modules.lock']

    # Mounted ext4 remap skips lost+found and chowns the root and all other entries.
    volume = root / 'volume'
    (volume / 'lost+found').mkdir(parents=True)
    (volume / 'lost+found' / 'kept').write_text('fs')
    (volume / 'www').mkdir()
    (volume / 'www' / 'index.php').write_text('ok')
    (volume / 'www' / 'link').symlink_to('index.php')
    calls.clear()
    panelstate.remap_mount_tree(volume, 6000, 6001, fake_chown)
    mapped = {path.relative_to(volume).as_posix(): (uid, gid) for path, uid, gid in calls}
    assert not any(part.startswith('lost+found') for part in mapped), mapped
    assert mapped['.'] == (6000, 6001) and mapped['www'] == (6000, 6001)
    assert mapped['www/index.php'] == (6000, 6001) and mapped['www/link'] == (6000, 6001)

print('panelstate OK')
