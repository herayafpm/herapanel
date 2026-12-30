"""Validate and store per-site cron jobs without touching the host crontab."""
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import cron


def rejected(value):
    try:
        cron.validate(value)
    except ValueError:
        return
    raise AssertionError(f'accepted invalid jobs: {value!r}')


good = [
    {'schedule': '*/15 * * * *', 'command': 'php /data/www/artisan schedule:run', 'enabled': True},
    {'schedule': ' 0  3\t1,15 * 1-5 ', 'command': '  echo ok  ', 'enabled': False},
    {'schedule': '@daily', 'command': 'tar -cf /tmp/backup.tar /data', 'enabled': True},
]
normalized = cron.validate(good)
assert normalized[0] == good[0]
assert normalized[1] == {'schedule': '0 3 1,15 * 1-5', 'command': 'echo ok', 'enabled': False}
assert normalized[2] == good[2]
for bad in [
    None, {}, 'jobs',
    [{'schedule': '* * * * *', 'command': 'id'}],
    [{'schedule': '* * * * *', 'command': 'id', 'enabled': 1}],
    [{'schedule': '* * * * *', 'command': 'id', 'enabled': True, 'extra': 1}],
    [{'schedule': '* * * *', 'command': 'id', 'enabled': True}],
    [{'schedule': '* * * * * *', 'command': 'id', 'enabled': True}],
    [{'schedule': '60 * * * *', 'command': 'id', 'enabled': True}],
    [{'schedule': '* 24 * * *', 'command': 'id', 'enabled': True}],
    [{'schedule': '* * 0 * *', 'command': 'id', 'enabled': True}],
    [{'schedule': '* * * 13 *', 'command': 'id', 'enabled': True}],
    [{'schedule': '* * * * 8', 'command': 'id', 'enabled': True}],
    [{'schedule': '*/0 * * * *', 'command': 'id', 'enabled': True}],
    [{'schedule': '*/61 * * * *', 'command': 'id', 'enabled': True}],
    [{'schedule': '5-1 * * * *', 'command': 'id', 'enabled': True}],
    [{'schedule': '1,,2 * * * *', 'command': 'id', 'enabled': True}],
    [{'schedule': '* * * * *\nMAILTO=x', 'command': 'id', 'enabled': True}],
    [{'schedule': '@reboot', 'command': 'id', 'enabled': True}],
    [{'schedule': '@daily', 'command': 'echo 50% > /tmp/x', 'enabled': True}],
    [{'schedule': '@daily', 'command': 'echo ok\necho second', 'enabled': True}],
    [{'schedule': '@daily', 'command': '', 'enabled': True}],
    [{'schedule': '@daily', 'command': 'x' * 501, 'enabled': True}],
    [{'schedule': '@daily', 'command': 'id', 'enabled': True}] * (cron.MAX_JOBS + 1),
]:
    rejected(bad)

# Disabled jobs stay stored but never reach cron; only enabled jobs render, with a fixed header.
rendered = cron.render(good)
assert rendered.startswith(cron.HEADER)
assert rendered.count('\n') == cron.HEADER.count('\n') + 2
assert '*/15 * * * * php /data/www/artisan schedule:run\n' in rendered
assert 'echo ok' not in rendered and 'tar -cf' in rendered
assert cron.render([{**good[0], 'enabled': False}]) == ''

with tempfile.TemporaryDirectory() as temp:
    cron.STATE = Path(temp)
    cron.OWNER = os.geteuid()
    calls = []

    def executor(args, **options):
        calls.append((args, options.get('input')))
        return type('Result', (), {'returncode': 0})()

    name = 'hp_panel_7'
    assert cron.load(name) == []
    saved = cron.save(name, good, executor)
    assert saved == normalized and cron.load(name) == normalized
    path = cron.state_path(name)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and path.stat().st_uid == os.geteuid()
    assert calls[-1][0] == ['crontab', '-u', name, '-'] and calls[-1][1] == rendered.encode()
    assert cron.save(name, [], executor) == []
    assert cron.load(name) == [] and not path.exists()
    assert calls[-1][0] == ['crontab', '-u', name, '-r']

    # A crontab failure restores the stored list and the previous crontab.
    def broken(args, **options):
        raise OSError('crontab missing')

    try:
        cron.save(name, good, broken)
    except ValueError as error:
        assert 'cron' in str(error)
    else:
        raise AssertionError('missing crontab was accepted')
    assert cron.load(name) == []

    path.write_text(json.dumps([{**good[0], 'schedule': 'bad'}]))
    try:
        cron.load(name)
    except ValueError:
        pass
    else:
        raise AssertionError('invalid stored cron was accepted')
    path.chmod(0o644)
    path.write_text(json.dumps(good))
    try:
        cron.load(name)
    except ValueError:
        pass
    else:
        raise AssertionError('world-readable cron state was accepted')

print('cron OK')
