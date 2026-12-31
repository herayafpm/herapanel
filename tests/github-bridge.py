"""GitHub bridge checks with a temporary database and fake Git; no network or root required."""
import base64
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

LAB = Path(__file__).resolve().parents[1] / 'lab'
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
import agent
import github_bridge as bridge
import siteops

with tempfile.TemporaryDirectory(prefix='hera-github-test-') as directory:
    root = Path(directory)
    dbpath = root / 'hera.db'
    db = sqlite3.connect(dbpath)
    db.executescript((LAB.parent / 'src/schema.sql').read_text())
    db.executescript("""
        INSERT INTO users(id,name,role,digest) VALUES(1,'admin','admin','-'),(2,'customer','customer','-'),(4,'other','customer','-');
        INSERT INTO plans(id,manager,name,slots,disk) VALUES(1,1,'test',10,100);
        INSERT INTO subscriptions(uid,plan) VALUES(2,1),(4,1);
        INSERT INTO sites(id,domain,owner,mode) VALUES(1,'one.test',2,'Native'),(2,'two.test',2,'Native'),(3,'other.test',4,'Native');
        INSERT INTO deployments(site,cpu,ram,disk,tasks,state) VALUES(1,50,256,1,64,'ready'),(2,50,256,1,64,'ready'),(3,50,256,1,64,'ready');
    """)
    session = 'a' * 64
    owner_session = 'b' * 64
    db.execute("INSERT INTO sessions VALUES(?,1,unixepoch()+600)", (session,))
    db.execute("INSERT INTO sessions VALUES(?,2,unixepoch()+600)", (owner_session,))
    db.commit()
    bridge.PARENT = root / 'git'
    bridge.PARENT.mkdir()
    siteops.ROOT = root / 'state'
    siteops.ROOT.mkdir()
    sample = {'site': 1, 'session': session, 'repo': 'owner/example', 'token': 'ghu_dummy_token_123'}

    for bad in ('owner', 'owner/repo/other', 'owner/../etc', 'owner/repo?x', '-owner/repo'):
        assert not bridge.valid_repo(bad), bad
    assert bridge.valid_repo('owner/example-repo')

    # The token goes into the environment, never Git arguments or persisted config.
    calls = []
    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(stdout=b'')
    with patch.object(bridge.subprocess, 'run', side_effect=fake_run):
        bridge.git('hp_panel_1', sample['token'], 'clone', '--bare', '--', 'https://github.com/owner/example.git', '/tmp/test')
    command, kwargs = calls[0]
    assert sample['token'] not in ' '.join(command)
    value = kwargs['env']['GIT_CONFIG_VALUE_0']
    assert base64.b64decode(value.removeprefix('Authorization: Basic ')).decode() == 'x-access-token:' + sample['token']
    assert kwargs['stderr'] == subprocess.DEVNULL and kwargs['env']['GIT_CONFIG_GLOBAL'] == '/dev/null'

    fake_user = SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
    origins = {}
    def fake_git(name, token, *args):
        assert token == sample['token']
        if args[0] == 'clone':
            mirror = Path(args[-1]); mirror.mkdir(); (mirror / 'HEAD').write_text('ref: refs/heads/main\n')
            origins[name] = args[-2]
            return b''
        if args[-3:] == ('remote', 'get-url', 'origin'):
            return (origins[name] + '\n').encode()
        assert 'fetch' in args and '--atomic' in args
        return b''

    with patch.object(bridge.pwd, 'getpwnam', return_value=fake_user), \
         patch.object(bridge.siteops, 'check_volume'), patch.object(bridge, 'git', side_effect=fake_git):
        bridge.connect(str(dbpath), agent.query, agent.descriptor, sample)
        assert (bridge.PARENT / 'hp_panel_1' / 'HEAD').is_file()
        bridge.connect(str(dbpath), agent.query, agent.descriptor, sample)  # atomic refresh of same origin
        # The account owner may connect a mirror for their own site, but not for another account.
        bridge.connect(str(dbpath), agent.query, agent.descriptor, dict(sample, session=owner_session))
        try:
            bridge.connect(str(dbpath), agent.query, agent.descriptor, dict(sample, session=owner_session, site=3))
        except ValueError:
            pass
        else:
            raise AssertionError('an owner must not connect a mirror for another account')
        try:
            bridge.connect(str(dbpath), agent.query, agent.descriptor, dict(sample, repo='owner/other'))
        except ValueError:
            pass
        else:
            raise AssertionError('an existing mirror cannot be switched silently')
        assert (bridge.PARENT / 'hp_panel_1' / 'HEAD').is_file()

        # Revocation while cloning must not install the new mirror.
        def revoked(name, token, *args):
            result = fake_git(name, token, *args)
            db.execute('DELETE FROM sessions WHERE digest=?', (session,)); db.commit()
            return result
        with patch.object(bridge, 'git', side_effect=revoked):
            try:
                bridge.connect(str(dbpath), agent.query, agent.descriptor, dict(sample, site=2))
            except ValueError:
                pass
            else:
                raise AssertionError('revoked session must not install a mirror')
        assert not (bridge.PARENT / 'hp_panel_2').exists()

    # Exercise real local Git clone and atomic refresh, with no GitHub access or credentials.
    db.execute("INSERT INTO sessions VALUES(?,1,unixepoch()+600)", (session,)); db.commit()
    source = root / 'source'
    subprocess.run(['git', 'init', '-q', '-b', 'main', str(source)], check=True)
    def commit(value):
        (source / 'index.php').write_text(value)
        subprocess.run(['git', '-C', str(source), 'add', 'index.php'], check=True)
        subprocess.run(['git', '-C', str(source), '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                        'commit', '-qm', 'fixture'], check=True)
        return subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip()
    first = commit('first')
    def local_git(name, token, *args):
        if args[0] == 'clone':
            target = str(args[-1])
            subprocess.run(['git', 'clone', '--bare', '--quiet', str(source), target], check=True)
            subprocess.run(['git', '--git-dir=' + target, 'remote', 'set-url', 'origin', args[-2]], check=True)
            return b''
        return subprocess.check_output(['git', *map(str, args)], stderr=subprocess.DEVNULL)
    def head():
        return subprocess.check_output(['git', '--git-dir=' + str(bridge.PARENT / 'hp_panel_2'),
                                        'rev-parse', 'refs/heads/main'], text=True).strip()
    with patch.object(bridge.pwd, 'getpwnam', return_value=fake_user), \
         patch.object(bridge.siteops, 'check_volume'), patch.object(bridge, 'git', side_effect=local_git):
        bridge.connect(str(dbpath), agent.query, agent.descriptor, dict(sample, site=2))
        assert head() == first
        second = commit('second')
        bridge.connect(str(dbpath), agent.query, agent.descriptor, dict(sample, site=2))
        assert head() == second
        third = commit('third')
        def revoked_refresh(name, token, *args):
            result = local_git(name, token, *args)
            if args[0] == 'clone':
                db.execute('DELETE FROM sessions WHERE digest=?', (session,)); db.commit()
            return result
        with patch.object(bridge, 'git', side_effect=revoked_refresh):
            try:
                bridge.connect(str(dbpath), agent.query, agent.descriptor, dict(sample, site=2))
            except ValueError:
                pass
            else:
                raise AssertionError('revoked session must not update a mirror')
        assert head() == second and head() != third

    db.close()
print('github bridge OK')
