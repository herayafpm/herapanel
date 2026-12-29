"""Unit checks for panel state manifest validation, ownership remapping and snapshot selection."""
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import panelstate
import sftpauth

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
    assert panelstate.validate_paths(['/etc/powerdns', '/var/lib/powerdns']) == [
        '/etc/powerdns', '/var/lib/powerdns']
    assert '/etc/powerdns' in panelstate.STATE_PATHS and '/var/lib/powerdns' in panelstate.STATE_PATHS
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

    # Dedicated MariaDB state path is allowed in manifests and its account is prepared on restore.
    assert panelstate.validate_paths(['/var/lib/hera-lab-db-4']) == ['/var/lib/hera-lab-db-4']
    for bad in (['/var/lib/hera-lab-db-4/extra'], ['/var/lib/hera-lab-db-4/../etc'], ['/var/lib/hera-lab-db-']):
        expect_value_error(lambda bad=bad: panelstate.validate_paths(bad), 'jalur')
    dedicated_stage = root / 'dedicated-stage'
    (dedicated_stage / 'var/lib/hera-lab-db-4').mkdir(parents=True)
    prepared = []
    with patch.object(panelstate, 'ensure_dedicated_account',
                      side_effect=lambda owner, data: prepared.append((owner, data))):
        images, dedicated = panelstate.prepare_accounts(
            dedicated_stage, {'paths': ['/var/lib/hera-lab-db-4']})
    assert images == [] and dedicated == ['/var/lib/hera-lab-db-4']
    assert prepared == [('4', Path('/var/lib/hera-lab-db-4'))], prepared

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

    # Mail passwd-file content carries numeric ids that must follow the target accounts, not only file ownership.
    mail_stage = root / 'mail-stage'
    mail_conf = mail_stage / 'etc/hera-mail'
    mail_conf.mkdir(parents=True)
    mail_users = mail_conf / 'users'
    mail_users.write_text('alice@example.test:{SHA512-CRYPT}$6$hash:992:982::/var/lib/hera-mail/mail/example.test/alice::\n')
    mail_users.chmod(0o640)
    mail_manifest = {'users': {'992': 'hera-mail'}, 'groups': {'982': 'dovecot'}}
    fake_account = SimpleNamespace(pw_uid=987)
    fake_group = SimpleNamespace(gr_gid=981)
    with patch.object(panelstate.pwd, 'getpwnam', return_value=fake_account), \
         patch.object(panelstate.grp, 'getgrnam', return_value=fake_group):
        panelstate.remap_mail_users(mail_stage, mail_manifest)
    assert mail_users.read_text() == (
        'alice@example.test:{SHA512-CRYPT}$6$hash:987:981::/var/lib/hera-mail/mail/example.test/alice::\n')
    assert oct(mail_users.stat().st_mode & 0o777) == '0o640'
    mail_users.write_text('alice@example.test:{SHA512-CRYPT}$6$hash:992:982::/home::\n')
    with patch.object(panelstate.pwd, 'getpwnam', side_effect=KeyError('hera-mail')):
        expect_value_error(lambda: panelstate.remap_mail_users(mail_stage, mail_manifest), 'hera-mail')
    panelstate.remap_mail_users(root / 'no-mail-stage', mail_manifest)

    # A mapped numeric id that happens to collide with another source account's id must not be remapped again
    # when the walk reaches a nested directory after its parent entry.
    deep = root / 'deep'
    nested = deep / 'mysql' / 'nested'
    nested.mkdir(parents=True)
    marker = nested / 'table.frm'
    marker.write_text('x')
    owners = {str(item): (994, 984) for item in (deep, deep / 'mysql', nested, marker)}
    remapped_once = []

    def tracked_stat(path):
        info = real_lstat(path)
        uid, gid = owners[str(path)]
        return SimpleNamespace(st_mode=info.st_mode, st_uid=uid, st_gid=gid)

    def tracked_chown(path, uid, gid):
        remapped_once.append(str(path))
        owners[str(path)] = (uid, gid)

    collision_users = {'994': 'hera-db', '992': 'hera-mail'}
    collision_groups = {'984': 'hera-db', '983': 'hera-phpmyadmin'}
    name_uids = {'hera-db': 992, 'hera-mail': 987}
    name_gids = {'hera-db': 983, 'hera-phpmyadmin': 982}
    with patch.object(panelstate.os, 'lstat', side_effect=tracked_stat):
        panelstate.remap_tree(deep, collision_users, collision_groups,
                              name_uids.__getitem__, name_gids.__getitem__, tracked_chown)
    assert sorted(remapped_once) == sorted(owners), remapped_once
    assert all(owners[str(item)] == (992, 983) for item in (deep, deep / 'mysql', nested, marker)), owners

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

    # Restoring a snapshot from another web server keeps the target's installation choice and module registry.
    web_stage = root / 'web-stage'
    (web_stage / 'etc/hera').mkdir(parents=True)
    (web_stage / 'var/lib/hera-agent').mkdir(parents=True)
    (web_stage / 'var/lib/hera-agent/modules.json').write_text(json.dumps({
        'profile': 'standard',
        'modules': {'webserver': {'enabled': True, 'version': '1', 'time': 10},
                    'mail': {'enabled': True, 'version': '1', 'time': 11}},
        'history': [],
    }))
    assert panelstate.read_web_server(web_stage) is None
    assert panelstate.snapshot_web_server(web_stage) == 'nginx'
    target_state = {'modules': {'openlitespeed': {'enabled': True, 'version': '1', 'time': 20},
                                'mail': {'enabled': True, 'version': '1', 'time': 21}}}
    assert panelstate.preserve_target_web_server(web_stage, 'openlitespeed', target_state) == 'nginx'
    assert panelstate.read_web_server(web_stage) == 'openlitespeed'
    state = panelstate.read_agent_state(web_stage)
    assert 'webserver' not in state['modules'] and 'mail' in state['modules'], state
    assert state['modules']['openlitespeed'] == {'enabled': True, 'version': '1', 'time': 20}, state
    assert state['web_server'] == 'openlitespeed' and state['history'] == [], state
    assert panelstate.snapshot_web_server(web_stage) == 'openlitespeed'
    # Switching the staged snapshot back to Nginx works the other way and recreates a missing target entry.
    assert panelstate.preserve_target_web_server(web_stage, 'nginx', {'modules': {}}) == 'openlitespeed'
    state = panelstate.read_agent_state(web_stage)
    assert 'openlitespeed' not in state['modules'] and state['modules']['webserver']['enabled'], state
    assert panelstate.read_web_server(web_stage) == 'nginx' and state['web_server'] == 'nginx'
    expect_value_error(lambda: panelstate.preserve_target_web_server(web_stage, 'apache', target_state),
                       'web server')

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

    # Only one backup/restore may hold the state lock at a time.
    with patch.object(panelstate, 'LOCK_PATH', str(root / 'state.lock')):
        with panelstate.state_lock():
            blocked = False
            try:
                with panelstate.state_lock():
                    pass
            except ValueError as exc:
                blocked = 'sedang berjalan' in str(exc)
            assert blocked
        with panelstate.state_lock():
            pass

    # Retention forgets only snapshots older than keep and never the protected new snapshot.
    ids = [f'{index:064x}' for index in range(4)]
    rows = [{'id': ids[index], 'time': f'2026-01-0{index + 1}T00:00:00Z'} for index in range(4)]
    calls = []
    def fake_restic(_repo, *args, **_kwargs):
        calls.append(args)
        return b''
    with patch.object(panelstate, 'snapshot_list', side_effect=lambda _repo: [dict(row) for row in rows]), \
         patch.object(panelstate, 'restic', side_effect=fake_restic):
        assert panelstate.prune_snapshots('/repo', 0, ids[0]) == [] and calls == []
        removed = panelstate.prune_snapshots('/repo', 2, ids[2])
        assert removed == ids[:2], removed
        assert calls[-1] == ('forget', '--prune', *ids[:2])
        calls.clear()
        assert panelstate.prune_snapshots('/repo', 2, ids[1]) == [ids[0]]
        assert panelstate.prune_snapshots('/repo', 10, ids[0]) == []
        expect_value_error(lambda: panelstate.prune_snapshots('/repo', -1, ids[0]), 'Retensi')
        expect_value_error(lambda: panelstate.prune_snapshots('/repo', '2', ids[0]), 'Retensi')

# swap_state moves previous target state aside and rolls back completely on failure.
with tempfile.TemporaryDirectory(prefix='hera-panelstate-swap-') as temp:
    base = Path(temp)
    target = base / 'root'
    manifest_paths = ['/etc/hera', '/var/lib/hera-panel', '/root/hera-panel-login']

    def seed_target():
        (target / 'etc/hera').mkdir(parents=True, exist_ok=True)
        (target / 'etc/hera/old.txt').write_text('old')
        (target / 'var/lib/hera-panel').mkdir(parents=True, exist_ok=True)
        (target / 'var/lib/hera-panel/old.db').write_text('olddb')
        (target / 'root').mkdir(parents=True, exist_ok=True)
        (target / 'root/hera-panel-login').write_text('oldlogin')
        stale = target / 'var/lib/hera-lab/php/hp_panel_9'
        stale.mkdir(parents=True, exist_ok=True)
        (stale / 'stale.txt').write_text('stale')

    def prepare_stage(label):
        stage = base / label
        (stage / 'etc/hera').mkdir(parents=True)
        (stage / 'etc/hera/new.txt').write_text('new')
        (stage / 'var/lib/hera-panel').mkdir(parents=True)
        (stage / 'var/lib/hera-panel/new.db').write_text('newdb')
        (stage / 'root').mkdir(parents=True)
        (stage / 'root/hera-panel-login').write_text('newlogin')
        return stage

    seed_target()
    pre_rollback = base / 'pre-rollback'
    pre_rollback.mkdir()
    stage = prepare_stage('stage-rollback')
    original_move = panelstate.move_path
    injected = []

    def failing_move(src, dst):
        if not injected and Path(dst) == target / 'var/lib/hera-panel':
            injected.append(True)
            raise OSError('injected swap failure')
        return original_move(src, dst)

    with patch.object(panelstate, 'systemctl', return_value=SimpleNamespace(returncode=0)), \
         patch.object(panelstate, 'source_paths', return_value=list(manifest_paths)), \
         patch.object(panelstate, 'stale_extras', return_value=['/var/lib/hera-lab/php/hp_panel_9']), \
         patch.object(panelstate, 'move_path', side_effect=failing_move):
        try:
            panelstate.swap_state(stage, {'paths': manifest_paths}, pre_rollback, root=target)
        except OSError as exc:
            assert 'injected swap failure' in str(exc)
        else:
            raise AssertionError('swap failure was not propagated')
    assert injected
    assert (target / 'etc/hera/old.txt').read_text() == 'old'
    assert (target / 'var/lib/hera-panel/old.db').read_text() == 'olddb'
    assert (target / 'root/hera-panel-login').read_text() == 'oldlogin'
    assert (target / 'var/lib/hera-lab/php/hp_panel_9/stale.txt').read_text() == 'stale'
    assert not (target / 'etc/hera/new.txt').exists()
    assert not (target / 'var/lib/hera-panel/new.db').exists()

    pre_ok = base / 'pre-ok'
    pre_ok.mkdir()
    stage = prepare_stage('stage-ok')
    with patch.object(panelstate, 'systemctl', return_value=SimpleNamespace(returncode=0)), \
         patch.object(panelstate, 'source_paths', return_value=list(manifest_paths)), \
         patch.object(panelstate, 'stale_extras', return_value=['/var/lib/hera-lab/php/hp_panel_9']):
        panelstate.swap_state(stage, {'paths': manifest_paths}, pre_ok, root=target)
    assert (target / 'etc/hera/new.txt').read_text() == 'new'
    assert (target / 'var/lib/hera-panel/new.db').read_text() == 'newdb'
    assert (target / 'root/hera-panel-login').read_text() == 'newlogin'
    assert not (target / 'etc/hera/old.txt').exists()
    assert (pre_ok / 'state/etc/hera/old.txt').read_text() == 'old'
    assert (pre_ok / 'state/var/lib/hera-panel/old.db').read_text() == 'olddb'
    assert (pre_ok / 'state/root/hera-panel-login').read_text() == 'oldlogin'
    assert (pre_ok / 'extras/var/lib/hera-lab/php/hp_panel_9/stale.txt').read_text() == 'stale'
    assert not (target / 'var/lib/hera-lab/php/hp_panel_9').exists()

# rollback_swapped restores the previous state and extras after restored services fail to start.
with tempfile.TemporaryDirectory(prefix='hera-panelstate-postswap-') as temp:
    base = Path(temp)
    target = base / 'root'
    manifest_paths = ['/etc/hera', '/var/lib/hera-panel', '/root/hera-panel-login']
    (target / 'etc/hera').mkdir(parents=True)
    (target / 'etc/hera/old.txt').write_text('old')
    (target / 'var/lib/hera-panel').mkdir(parents=True)
    (target / 'var/lib/hera-panel/old.db').write_text('olddb')
    (target / 'root').mkdir()
    (target / 'root/hera-panel-login').write_text('oldlogin')
    stale = '/var/lib/hera-lab/php/hp_panel_9'
    (target / stale.lstrip('/')).mkdir(parents=True)
    (target / stale.lstrip('/') / 'stale.txt').write_text('stale')
    stage = base / 'stage-postswap'
    (stage / 'etc/hera').mkdir(parents=True)
    (stage / 'etc/hera/new.txt').write_text('new')
    (stage / 'var/lib/hera-panel').mkdir(parents=True)
    (stage / 'var/lib/hera-panel/new.db').write_text('newdb')
    (stage / 'root').mkdir()
    (stage / 'root/hera-panel-login').write_text('newlogin')
    pre = base / 'pre-postswap'
    pre.mkdir()
    with patch.object(panelstate, 'systemctl', return_value=SimpleNamespace(returncode=0)), \
         patch.object(panelstate, 'source_paths', return_value=list(manifest_paths)), \
         patch.object(panelstate, 'stale_extras', return_value=[stale]):
        panelstate.swap_state(stage, {'paths': manifest_paths}, pre, root=target)
    assert (target / 'etc/hera/new.txt').is_file()
    generated = '/var/lib/hera-lab/php/hp_panel_7'
    (target / generated.lstrip('/')).mkdir(parents=True)
    (target / generated.lstrip('/') / 'runtime.txt').write_text('generated')
    with patch.object(panelstate, 'systemctl', return_value=SimpleNamespace(returncode=0)), \
         patch.object(panelstate, 'source_paths', return_value=list(manifest_paths)), \
         patch.object(panelstate, 'stale_extras', return_value=[stale, generated]):
        panelstate.rollback_swapped({'paths': manifest_paths}, pre, list(manifest_paths), [stale], root=target)
    assert (target / 'etc/hera/old.txt').read_text() == 'old'
    assert (target / 'var/lib/hera-panel/old.db').read_text() == 'olddb'
    assert (target / 'root/hera-panel-login').read_text() == 'oldlogin'
    assert (target / stale.lstrip('/') / 'stale.txt').read_text() == 'stale'
    assert not (target / 'etc/hera/new.txt').exists()
    assert not (target / 'var/lib/hera-panel/new.db').exists()
    assert not (target / generated.lstrip('/')).exists()
    assert (pre / 'failed/state/etc/hera/new.txt').read_text() == 'new'
    assert (pre / 'failed/state/root/hera-panel-login').read_text() == 'newlogin'
    assert (pre / 'failed/extras/var/lib/hera-lab/php/hp_panel_7/runtime.txt').read_text() == 'generated'
    assert not (pre / 'state/etc/hera/old.txt').exists()
    assert not (pre / 'extras/var/lib/hera-lab/php/hp_panel_9/stale.txt').exists()

# Backup status keeps the last local success while failures and offsite failures make ok false.
with tempfile.TemporaryDirectory(prefix='hera-panelstate-status-') as temp:
    status_path = Path(temp) / 'panel-backup-status.json'
    writes = []
    def fake_write(path, value, mode=0o600, gid=0):
        writes.append((mode, gid))
        Path(path).write_text(json.dumps(value), encoding='utf-8')
    with patch.object(panelstate, 'STATUS_PATH', status_path), \
         patch.object(panelstate, 'write_json', side_effect=fake_write):
        assert panelstate.read_status() == {}
        first = panelstate.update_status(local_ok=True, snapshot='a' * 64, hostname='host', repo='/repo',
                                         offsite={'configured': False, 'ok': None, 'error': None})
        assert first['ok'] and first['last_success'] == first['last_attempt'] and first['snapshot'] == 'a' * 64
        failed = panelstate.update_status(local_ok=False, local_error='disk penuh', snapshot=first['snapshot'],
                                          hostname='host', repo='/repo')
        assert not failed['ok'] and failed['local_ok'] is False and 'disk penuh' in failed['error']
        assert failed['last_success'] == first['last_success'], 'local failure keeps previous success time'
        offsite_failed = panelstate.update_status(local_ok=True, snapshot='b' * 64, hostname='host', repo='/repo',
                                                  offsite={'configured': True, 'ok': False, 'error': 'offsite mati'})
        assert not offsite_failed['ok'] and offsite_failed['local_ok'] is True
        assert 'offsite mati' in offsite_failed['error']
        offsite_ok = panelstate.update_status(local_ok=True, snapshot='b' * 64, hostname='host', repo='/repo',
                                              offsite={'configured': True, 'ok': True, 'error': None})
        assert offsite_ok['ok'] and offsite_ok['error'] is None and offsite_ok['offsite']['last_success'] > 0
        assert panelstate.read_status()['snapshot'] == 'b' * 64
        assert writes and all(mode == 0o640 and gid == panelstate.status_gid() for mode, gid in writes), writes

# Offsite copy delegates to Restic copy and verifies the snapshot exists in the destination.
with tempfile.TemporaryDirectory(prefix='hera-panelstate-offsite-') as temp:
    only_repo = Path(temp) / 'only.repository'
    only_repo.write_text('/tmp/example')
    with patch.object(panelstate, 'OFFSITE_REPO', only_repo), \
         patch.object(panelstate, 'OFFSITE_PASSWORD', Path(temp) / 'missing.password'):
        expect_value_error(panelstate.offsite_files, 'tidak lengkap')
    with patch.object(panelstate, 'OFFSITE_REPO', Path(temp) / 'none.repository'), \
         patch.object(panelstate, 'OFFSITE_PASSWORD', Path(temp) / 'none.password'):
        assert panelstate.offsite_files() is None
    calls = []
    snap = 'c' * 64
    def fake_offsite(*args, **kwargs):
        calls.append((args, kwargs))
        if args[:2] == ('snapshots', '--json'):
            # restic copy keeps the local snapshot as `original` while assigning a destination ID.
            return SimpleNamespace(stdout=json.dumps([{'id': 'd' * 64, 'original': snap}]).encode(), returncode=0)
        return SimpleNamespace(stdout=b'', returncode=0)
    with patch.object(panelstate, 'check_repo_root', return_value=('/local/repo', '/local/key')), \
         patch.object(panelstate, 'offsite_cmd', side_effect=fake_offsite):
        result = panelstate.offsite_copy('/local', snap)
        assert result == {'configured': True, 'ok': True, 'snapshot': snap, 'error': None}
        copy = calls[0][0]
        assert copy[:2] == ('copy', '--from-repo') and copy[-1] == snap, copy
        assert ('from-password-file' in copy[3]) and copy[2] == '/local/repo'
    with patch.object(panelstate, 'check_repo_root', return_value=('/local/repo', '/local/key')), \
         patch.object(panelstate, 'offsite_cmd',
                      side_effect=lambda *a, **k: SimpleNamespace(stdout=b'[]' if a[:2] == ('snapshots', '--json') else b'', returncode=0)):
        expect_value_error(lambda: panelstate.offsite_copy('/local', snap), 'tidak ditemukan di repositori offsite')

# SFTP account reconciliation warns only for newly created password accounts and locks created/key-only accounts.
site = SimpleNamespace(pw_uid=1002, pw_gid=1002, pw_name='hp_panel_5')
accounts = {'hp_panel_5': site}
calls = []


def fake_getpwnam(name):
    if name in accounts:
        return accounts[name]
    raise KeyError(name)


def fake_run(argv, **kwargs):
    calls.append(argv)
    if argv[0] == 'useradd':
        accounts[argv[-1]] = SimpleNamespace(pw_uid=site.pw_uid, pw_gid=site.pw_gid, pw_name=argv[-1])
    return SimpleNamespace(returncode=0)


with patch.object(panelstate, 'pwd', SimpleNamespace(getpwnam=fake_getpwnam)), \
     patch.object(panelstate, 'run', side_effect=fake_run), \
     patch.object(sftpauth, 'load', return_value=['pwtest', 'keyonly']), \
     patch.object(sftpauth, 'load_keys', return_value={}), \
     patch.object(sftpauth, 'load_disabled', return_value=['keyonly']), \
     patch.object(sftpauth, 'username_for', side_effect=lambda name, suffix: f'hs_5_{suffix}'):
    warnings = panelstate.ensure_sftp_accounts('hp_panel_5')
assert warnings == ['Akun SFTP hs_5_pwtest memakai sandi; atur ulang sandi lewat panel setelah restore.'], warnings
assert any(argv[0] == 'useradd' and argv[-1] == 'hs_5_keyonly' for argv in calls), calls
assert [argv for argv in calls if argv[0] == 'usermod'].count(['usermod', '-L', 'hs_5_pwtest']) == 1, calls
assert [argv for argv in calls if argv[0] == 'usermod'].count(['usermod', '-L', 'hs_5_keyonly']) == 1, calls
# Existing password accounts are left alone, with no false warning and no extra usermod.
calls.clear()
with patch.object(panelstate, 'pwd', SimpleNamespace(getpwnam=fake_getpwnam)), \
     patch.object(panelstate, 'run', side_effect=fake_run), \
     patch.object(sftpauth, 'load', return_value=['pwtest']), \
     patch.object(sftpauth, 'load_keys', return_value={}), \
     patch.object(sftpauth, 'load_disabled', return_value=[]), \
     patch.object(sftpauth, 'username_for', side_effect=lambda name, suffix: f'hs_5_{suffix}'):
    warnings = panelstate.ensure_sftp_accounts('hp_panel_5')
assert warnings == [] and calls == [], (warnings, calls)
# An existing account with a different UID is reported instead of reused.
accounts['hs_5_pwtest'] = SimpleNamespace(pw_uid=9999, pw_gid=9999, pw_name='hs_5_pwtest')
with patch.object(panelstate, 'pwd', SimpleNamespace(getpwnam=fake_getpwnam)), \
     patch.object(panelstate, 'run', side_effect=fake_run), \
     patch.object(sftpauth, 'load', return_value=['pwtest']), \
     patch.object(sftpauth, 'load_keys', return_value={}), \
     patch.object(sftpauth, 'load_disabled', return_value=[]), \
     patch.object(sftpauth, 'username_for', side_effect=lambda name, suffix: f'hs_5_{suffix}'):
    warnings = panelstate.ensure_sftp_accounts('hp_panel_5')
assert any('UID tidak cocok' in warning for warning in warnings), warnings
assert calls == [], calls

# Offsite copy with retention prunes the destination repository and keeps the copied snapshot.
calls = []


def fake_offsite_retention(*args, **kwargs):
    calls.append(args)
    if args[:2] == ('snapshots', '--json'):
        return SimpleNamespace(stdout=json.dumps([{'id': 'd' * 64, 'original': snap}]).encode(), returncode=0)
    return SimpleNamespace(stdout=b'', returncode=0)


with patch.object(panelstate, 'check_repo_root', return_value=('/local/repo', '/local/key')), \
     patch.object(panelstate, 'offsite_cmd', side_effect=fake_offsite_retention):
    result = panelstate.offsite_copy('/local', snap, keep=2)
assert result == {'configured': True, 'ok': True, 'snapshot': snap, 'error': None}
assert calls[0][:2] == ('copy', '--from-repo')
assert ('forget', '--prune', '--tag', 'hera-panel-state', '--keep-last', '2') in calls, calls
expect_value_error(lambda: panelstate.offsite_copy('/local', snap, keep=-1), 'Retensi offsite')
expect_value_error(lambda: panelstate.offsite_copy('/local', snap, keep='2'), 'Retensi offsite')
counts = {'snapshots': 0}


def fake_offsite_removed(*args, **kwargs):
    if args[:2] == ('snapshots', '--json'):
        counts['snapshots'] += 1
        rows = [{'id': 'd' * 64, 'original': snap}] if counts['snapshots'] == 1 else []
        return SimpleNamespace(stdout=json.dumps(rows).encode(), returncode=0)
    return SimpleNamespace(stdout=b'', returncode=0)


with patch.object(panelstate, 'check_repo_root', return_value=('/local/repo', '/local/key')), \
     patch.object(panelstate, 'offsite_cmd', side_effect=fake_offsite_removed):
    expect_value_error(lambda: panelstate.offsite_copy('/local', snap, keep=1),
                       'tidak ditemukan di repositori offsite setelah retensi')

# Timer schedule drop-in formatting and validation.
assert panelstate.timer_dropin_text('3:05', 0) == (
    '[Timer]\nOnCalendar=\nOnCalendar=*-*-* 03:05:00 UTC\nRandomizedDelaySec=0m\n')
assert 'OnCalendar=*-*-* 23:59:00 UTC' in panelstate.timer_dropin_text('23:59', 60)
for bad_at in ('24:00', '3:5', '03:60', 'abc', ''):
    expect_value_error(lambda bad_at=bad_at: panelstate.timer_dropin_text(bad_at, 5), 'Waktu')
for bad_delay in (-1, 61, '5', True):
    expect_value_error(lambda bad_delay=bad_delay: panelstate.timer_dropin_text('02:30', bad_delay), 'Delay')

# Schedule and trigger CLI: drop-in rollback on systemctl failure and trigger status handling.
with tempfile.TemporaryDirectory(prefix='hera-panelstate-schedule-') as temp:
    dropin = Path(temp) / 'timer.d' / '10-schedule.conf'
    calls = []

    def fake_systemctl(*args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0)

    base_patches = [
        patch.object(panelstate, 'TIMER_DROPIN', dropin),
        patch.object(panelstate, 'TIMER_STAMP', Path(temp) / 'stamp'),
        patch.object(panelstate.os, 'geteuid', create=True, return_value=0),
        patch.object(panelstate.os, 'fchown', lambda *args: None),
        patch.object(panelstate, 'unit_active', return_value=True),
        patch.object(panelstate, 'run', return_value=SimpleNamespace(stdout=b'NextElapseUSecRealtime=next', returncode=0)),
    ]
    with base_patches[0], base_patches[1], base_patches[2], base_patches[3], base_patches[4], base_patches[5], \
         patch.object(panelstate, 'systemctl', side_effect=fake_systemctl):
        result = panelstate.cmd_schedule('03:15', 2)
        assert result['at'] == '03:15' and result['delay_minutes'] == 2 and result['active'] is True
        assert dropin.read_text() == panelstate.timer_dropin_text('03:15', 2)
        assert ('daemon-reload',) in calls and not any(call[:2] == ('restart', 'hera-state-backup.timer') for call in calls)
    original = dropin.read_text()

    def failing_reload(*args, **kwargs):
        if args == ('daemon-reload',):
            raise RuntimeError('boom reload')
        return SimpleNamespace(returncode=0)

    with base_patches[0], base_patches[1], base_patches[2], base_patches[3], base_patches[4], base_patches[5], \
         patch.object(panelstate, 'systemctl', side_effect=failing_reload):
        try:
            panelstate.cmd_schedule('04:20', 1)
        except RuntimeError as exc:
            assert 'boom reload' in str(exc)
        else:
            raise AssertionError('expected reload failure')
    assert dropin.read_text() == original, 'failed schedule change must restore previous drop-in'

    with base_patches[0], base_patches[1], base_patches[2], base_patches[3], base_patches[4], base_patches[5], \
         patch.object(panelstate, 'systemctl', side_effect=failing_reload):
        try:
            panelstate.cmd_schedule(reset=True)
        except RuntimeError:
            pass
        else:
            raise AssertionError('expected reset failure')
    assert dropin.read_text() == original, 'failed reset must restore previous drop-in'
    with base_patches[0], base_patches[1], base_patches[2], base_patches[3], base_patches[4], base_patches[5], \
         patch.object(panelstate, 'systemctl', side_effect=fake_systemctl):
        result = panelstate.cmd_schedule(reset=True)
        assert result['reset'] is True and not dropin.exists()
    ok_run = [SimpleNamespace(returncode=0, stdout=b'', stderr=b''),
              SimpleNamespace(returncode=0, stdout=b'Result=success\nExecMainStatus=0\n', stderr=b'')]
    with base_patches[2], patch.object(panelstate, 'run', side_effect=ok_run):
        panelstate.cmd_trigger()
    bad_run = [SimpleNamespace(returncode=1, stdout=b'', stderr=b'gagal'),
               SimpleNamespace(returncode=0, stdout=b'Result=exit-code\nExecMainStatus=1\n', stderr=b'')]
    with base_patches[2], patch.object(panelstate, 'run', side_effect=bad_run):
        try:
            panelstate.cmd_trigger()
        except ValueError as exc:
            assert 'Layanan backup state gagal dijalankan.' in str(exc)
        else:
            raise AssertionError('expected trigger failure')

# Pre-restore retention keeps the newest N folders, always protecting the current copy, and 0 keeps all.
with tempfile.TemporaryDirectory(prefix='hera-panelstate-pre-') as temp:
    repo = Path(temp)
    (repo / 'repo').mkdir()
    (repo / 'key').write_text('x')
    folders = [repo / f'pre-restore-2026010{index}T000000Z' for index in (1, 2, 3)]
    for folder in folders:
        folder.mkdir()
        (folder / 'marker').write_text(folder.name)
    unrelated = repo / 'pre-restore-notes.txt'
    unrelated.write_text('keep me')
    assert panelstate.prune_pre_restore(repo, 0, folders[-1]) == []
    assert all(folder.is_dir() for folder in folders)
    assert panelstate.prune_pre_restore(repo, 1, folders[-1]) == [folders[0].name, folders[1].name]
    assert folders[-1].is_dir() and (folders[-1] / 'marker').is_file() and unrelated.is_file()
    # A protected older copy is retained in addition to the newest keep count.
    middle = repo / 'pre-restore-20260104T000000Z'; middle.mkdir(); (middle / 'marker').write_text('mid')
    newest = repo / 'pre-restore-20260105T000000Z'; newest.mkdir(); (newest / 'marker').write_text('new')
    assert panelstate.prune_pre_restore(repo, 1, middle) == [folders[2].name]
    assert middle.is_dir() and newest.is_dir() and not folders[2].exists()
    # Raising retention does not recreate removed copies; invalid values are rejected.
    assert panelstate.prune_pre_restore(repo, 5, middle) == []
    assert panelstate.prune_pre_restore(repo, 1, middle) == []
    expect_value_error(lambda: panelstate.prune_pre_restore(repo, -1, None), 'Retensi')
    expect_value_error(lambda: panelstate.prune_pre_restore(repo, '2', None), 'Retensi')
    assert panelstate.prune_pre_restore(repo / 'missing', 1, None) == []

print('panelstate OK')
