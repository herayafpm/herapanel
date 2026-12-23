"""Inspect only the generated site schema using a fake MariaDB client."""
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import siteops

site = {'linux_user': 'hp_panel_12', 'database': 'hp_panel_12', 'dbsock': '/tmp/example.sock'}
with patch.object(siteops.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, b'1\t1\t4096\n436166C3A9\ttable\t4096\n', b'')) as run:
    assert siteops.inspect_database(site) == {'present': True, 'tables': 1, 'bytes': 4096, 'items': [{'name': 'Café', 'kind': 'table', 'bytes': 4096}], 'truncated': False}
    command = run.call_args.args[0]
    assert '--socket=/tmp/example.sock' in command
    assert b"TABLE_SCHEMA='hp_panel_12'" in run.call_args.kwargs['input']
    assert run.call_args.kwargs['timeout'] == 10
for altered in (dict(site, database='hp_panel_13'), dict(site, linux_user="hp_panel_12' OR 1=1")):
    try:
        siteops.inspect_database(altered)
    except ValueError:
        continue
    raise AssertionError('unexpected database identity accepted')
for output in (b'not-a-result', b'2\t0\t0', b'1\t-1\t0', b'0\t1\t0', b'1\t1\t0\nGG\ttable\t0',
               b'1\t1\t0\n41\tbad\t0', b'1\t1\t0\nFF\ttable\t0', b'1\t0\t0\n' + b'x' * 131073):
    with patch.object(siteops.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, output, b'')):
        try:
            siteops.inspect_database(site)
        except ValueError:
            continue
        raise AssertionError('invalid MariaDB response accepted')
rows = b'1\t101\t0\n' + b''.join(f'{i:02X}\ttable\t0\n'.encode() for i in range(1, 102))
with patch.object(siteops.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, rows, b'')):
    capped = siteops.inspect_database(site)
    assert len(capped['items']) == 100 and capped['truncated']
with patch.object(siteops.subprocess, 'run', side_effect=subprocess.TimeoutExpired('mariadb', 10)):
    try:
        siteops.inspect_database(site)
    except ValueError as error:
        assert 'MariaDB' in str(error)
    else:
        raise AssertionError('timeout accepted')
print('siteops database inspect OK')
