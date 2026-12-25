"""Snapshot paging uses only a temporary repository and fake Restic output."""
import json
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import siteops

with tempfile.TemporaryDirectory() as temp:
    siteops.BACKUPS = Path(temp)
    name = 'hp_panel_1'
    assert siteops.snapshot_page(name, 0) == {'snapshots': [], 'snapshot_total': 0, 'snapshot_offset': 0}
    repo = siteops.BACKUPS / name / 'repo'
    repo.mkdir(parents=True)
    (repo / 'config').touch()
    rows = [dict(id=f'{i:064x}', time=f'2024-01-{i + 1:02d}T00:00:00Z') for i in range(25)]
    siteops.restic = lambda *args: json.dumps(rows[::-1]).encode()
    (siteops.BACKUPS / name / ('copied-' + rows[-1]['id'])).touch()
    first = siteops.snapshot_page(name, 0)
    assert first['snapshot_total'] == 25 and first['snapshot_offset'] == 0
    assert len(first['snapshots']) == 20 and first['snapshots'][0]['id'] == rows[-1]['id']
    assert first['snapshots'][0]['copied'] and not first['snapshots'][1]['copied']
    last = siteops.snapshot_page(name, 20)
    assert len(last['snapshots']) == 5 and last['snapshots'][-1]['id'] == rows[0]['id']
    assert siteops.snapshot_page(name, 40)['snapshot_offset'] == 20
    for invalid in (-20, 1, True, '20', 2**31):
        try:
            siteops.snapshot_page(name, invalid)
        except ValueError:
            continue
        raise AssertionError(f'accepted invalid offset {invalid!r}')

    # Retention forgets only snapshots older than keep, prunes them and removes copy markers.
    siteops.ROOT = Path(temp)
    assert siteops.schedule_info(name) == {'hours': 0, 'next': 0, 'keep': 0}
    siteops.save_schedule(name, {'hours': 24, 'next': 1, 'keep': 3})
    assert siteops.schedule_info(name) == {'hours': 24, 'next': 1, 'keep': 3}
    calls = []
    def fake_restic(repo_name, *args, **kwargs):
        calls.append(args)
        if args[:2] == ('snapshots', '--json'):
            return json.dumps(rows).encode()
        return b''
    siteops.restic = fake_restic
    for index in (0, 2, 4, 24):
        (siteops.BACKUPS / name / ('copied-' + rows[index]['id'])).touch()
    removed = siteops.prune_local(name, 2, protect=rows[-1]['id'])
    assert removed == [row['id'] for row in rows[:-2]], removed
    assert calls[-1][:2] == ('forget', '--prune') and list(calls[-1][2:]) == removed
    assert not (siteops.BACKUPS / name / ('copied-' + rows[0]['id'])).exists()
    assert (siteops.BACKUPS / name / ('copied-' + rows[-1]['id'])).exists()
    calls.clear()
    assert siteops.prune_local(name, 0) == [] and calls == []
    assert siteops.prune_local(name, 50) == []
    for invalid in (-1, 101, True, '2'):
        try:
            siteops.prune_local(name, invalid)
        except ValueError:
            continue
        raise AssertionError(f'accepted invalid retention {invalid!r}')
print('siteops snapshots OK')
