"""Agent volume creation tolerates an empty leftover directory from a restored ID but keeps non-empty data."""
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

LAB = Path(__file__).parent.parent / 'lab'
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
import agent  # noqa: E402


class Done:
    stdout = b''


def fake_run(*argv, **kwargs):
    if argv and argv[0] == 'truncate':
        target = Path(argv[-1])
        target.touch()
        os.truncate(target, 1024 ** 3)
    return Done()


tmp = Path(tempfile.mkdtemp())
agent.state = tmp / 'state'
agent.state.mkdir()
agent.units = tmp / 'units'
agent.units.mkdir()
site = {'linux_user': 'hp_panel_99', 'volume': str(tmp / 'sites' / 'hp_panel_99')}
volume = Path(site['volume'])
volume.parent.mkdir()
volume.mkdir()
with mock.patch.object(agent, 'run', fake_run), \
     mock.patch.object(agent, 'output', lambda *a: 'srv-hera-sites-hp_panel_99.mount'), \
     mock.patch.object(agent, 'linux', mock.Mock(write=lambda *a: None)):
    try:
        agent.volume(site, 1, os.getuid(), os.getgid())
    except RuntimeError as error:
        assert 'Mount failed' in str(error), error
    assert (agent.state / 'hp_panel_99.ext4').exists()
    assert volume.is_dir()

# A non-empty leftover directory is never removed.
tmp2 = Path(tempfile.mkdtemp())
agent.state = tmp2 / 'state'
agent.state.mkdir()
agent.units = tmp2 / 'units'
agent.units.mkdir()
site2 = {'linux_user': 'hp_panel_98', 'volume': str(tmp2 / 'sites' / 'hp_panel_98')}
v2 = Path(site2['volume'])
v2.mkdir(parents=True)
(v2 / 'keep.txt').write_text('data')
try:
    agent.volume(site2, 1, os.getuid(), os.getgid())
    raise AssertionError('non-empty leftover accepted')
except ValueError as error:
    assert 'Existing volume' in str(error)
assert (v2 / 'keep.txt').exists()

# stop() tolerates an interrupted purge that already removed the unit/account, but still raises for a live unit.
import subprocess
agent.state = tmp2 / 'state2'
agent.state.mkdir()
agent.units = tmp2 / 'units2'
agent.units.mkdir()
(agent.state / 'hp_panel_97.json').write_text('{}')


def missing_unit(*args, **kwargs):
    raise subprocess.CalledProcessError(1, args)


with mock.patch.object(agent, 'run', missing_unit):
    agent.stop({'linux_user': 'hp_panel_97', 'backend': 'systemd'})
    (agent.units / 'hera-hp_panel_97.service').write_text('[Unit]\n')
    try:
        agent.stop({'linux_user': 'hp_panel_97', 'backend': 'systemd'})
        raise AssertionError('live unit failure swallowed')
    except subprocess.CalledProcessError:
        pass
(agent.state / 'hp_panel_96.json').write_text('{}')
with mock.patch.object(agent, 'linux') as fake_linux:
    fake_linux.account.side_effect = KeyError('missing')
    agent.stop({'linux_user': 'hp_panel_96', 'backend': 'podman-rootless'})
print('agent volume OK')
