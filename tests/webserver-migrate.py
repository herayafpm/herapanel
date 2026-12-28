"""Web server migration control flow with temporary state/web-server files and mocked system commands."""
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

LAB = Path(__file__).parent.parent / 'lab'
tmp = Path(tempfile.mkdtemp())
os.environ['HERA_MODULES_STATE'] = str(tmp / 'modules.json')
os.environ['HERA_WEB_SERVER_FILE'] = str(tmp / 'web_server')
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
import webserver  # noqa: E402

spec = importlib.util.spec_from_file_location('webserver_migrate', LAB / 'webserver-migrate.py')
mig = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mig)

CHECKPOINT = 'c' * 64


class Done:
    returncode = 0
    stdout = 'loaded\n'
    stderr = ''


def fresh():
    tmp.joinpath('web_server').write_text('nginx\n')
    tmp.joinpath('modules.json').write_text(json.dumps({
        'profile': 'standard',
        'modules': {'core': {'enabled': True}, 'webserver': {'enabled': True}},
        'history': [],
    }))


def run_main(argv, check, available=True, calls=None):
    calls = calls if calls is not None else []
    fresh()
    with mock.patch.object(mig.os, 'geteuid', return_value=0), \
         mock.patch.object(mig, 'target_available', side_effect=lambda target: available), \
         mock.patch.object(mig, 'ready_hosts', return_value=['one.test']), \
         mock.patch.object(mig.modules, 'create_checkpoint', side_effect=lambda out=print: calls.append('checkpoint') or CHECKPOINT), \
         mock.patch.object(mig, 'check_sites', side_effect=check), \
         mock.patch.object(mig.subprocess, 'run', side_effect=lambda *a, **k: Done()):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = mig.main(argv)
    return rc, out.getvalue(), err.getvalue(), calls


# Target already active is a no-op.
fresh()
with mock.patch.object(mig.os, 'geteuid', return_value=0):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert mig.main(['--to', 'nginx']) == 0
assert '"web_server": "nginx"' in out.getvalue()
assert tmp.joinpath('web_server').read_text().strip() == 'nginx'

# Missing target binary is refused before any checkpoint or state change.
rc, _, err, calls = run_main(['--to', 'openlitespeed'], [], available=False)
assert rc == 2 and 'Target belum terpasang' in err and 'checkpoint' not in calls
assert json.loads(tmp.joinpath('modules.json').read_text())['modules'].keys() == {'core', 'webserver'}
assert tmp.joinpath('web_server').read_text().strip() == 'nginx'

# Successful migration updates registry and /etc/hera/web_server (temporary files).
checks = []


def ok(hosts, timeout=90):
    checks.append((hosts, timeout))
    return True


rc, out, err, calls = run_main(['--to', 'openlitespeed'], ok)
assert rc == 0 and 'checkpoint' in calls, (rc, out, err)
result = json.loads(out.strip().splitlines()[-1])
assert result == {'ok': True, 'from': 'nginx', 'to': 'openlitespeed', 'checkpoint': CHECKPOINT,
                  'sites': ['one.test'], 'verified': True}, result
state = json.loads(tmp.joinpath('modules.json').read_text())
assert state['web_server'] == 'openlitespeed'
assert state['modules']['openlitespeed']['enabled'] is True
assert state['modules']['webserver']['enabled'] is False
assert tmp.joinpath('web_server').read_text().strip() == 'openlitespeed'
assert checks == [(['one.test'], 90)], checks

# Failed target verification rolls back registry and web server choice, then verifies the old frontend.
check_results = iter([False, True])
check_calls = []


def fail_then_recover(hosts, timeout=90):
    check_calls.append((hosts, timeout))
    return next(check_results)


rc, out, err, calls = run_main(['--to', 'openlitespeed'], fail_then_recover)
assert rc == 1 and 'rollback' in err.lower() and 'sites_ok=True' in err, (rc, out, err)
state = json.loads(tmp.joinpath('modules.json').read_text())
assert 'openlitespeed' not in state['modules'] and state['modules'].keys() == {'core', 'webserver'}
assert state['modules']['webserver']['enabled'] is True
assert tmp.joinpath('web_server').read_text().strip() == 'nginx'
assert len(check_calls) == 2, check_calls
print('webserver migrate OK')
