"""Optional local integration: 21 snapshots in a disposable Restic repository."""
import os
from pathlib import Path
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import siteops

if not shutil.which('restic'):
    raise SystemExit('Restic is required for this optional integration test.')

with tempfile.TemporaryDirectory(prefix='hera-restic-test-') as temp:
    root = Path(temp)
    os.environ['RESTIC_CACHE_DIR'] = str(root / 'cache')
    siteops.BACKUPS = root / 'backups'
    source = root / 'source.txt'
    source.write_text('temporary test data')
    name = 'hp_panel_1'
    siteops.restic(name, 'snapshots', '--json', init=True)
    for minute in range(21):
        siteops.restic(name, 'backup', '--tag', name, '--time', f'2024-01-01 12:{minute:02d}:00', source)
    first = siteops.snapshot_page(name, 0)
    second = siteops.snapshot_page(name, 20)
    assert first['snapshot_total'] == second['snapshot_total'] == 21
    assert len(first['snapshots']) == 20 and len(second['snapshots']) == 1
    assert first['snapshots'][0]['time'] > first['snapshots'][-1]['time'] > second['snapshots'][0]['time']
    assert len({item['id'] for item in first['snapshots'] + second['snapshots']}) == 21
    # Retention keeps the newest snapshots and forgets older ones with prune.
    (siteops.BACKUPS / name / ('copied-' + second['snapshots'][0]['id'])).touch()
    removed = siteops.prune_local(name, 3)
    assert len(removed) == 18, len(removed)
    assert siteops.snapshot_page(name, 0)['snapshot_total'] == 3
    assert not (siteops.BACKUPS / name / ('copied-' + second['snapshots'][0]['id'])).exists()
print('siteops real restic OK')
