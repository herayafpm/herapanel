"""Bounded, site-scoped name searches on disposable files."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import sitefiles

with tempfile.TemporaryDirectory() as temp:
    os.chdir(temp)
    Path('www/sub').mkdir(parents=True)
    Path('www/sub/Report.TXT').write_text('data')
    Path('www/sub/Café.TXT').write_text('data')
    Path('www/.private').mkdir()
    Path('www/.private/report.txt').write_text('data')
    Path('www/.env').write_text('secret')
    Path('www/link').symlink_to('sub', target_is_directory=True)
    Path('.hera-trash').mkdir()
    Path('.hera-trash/report-secret.txt').write_text('secret')
    search = lambda **kwargs: sitefiles.files('file_search', {'path': '', 'query': 'report', **kwargs})
    result = search()
    assert {x['path'] for x in result['entries']} == {'www/sub/Report.TXT', 'www/.private/report.txt'}
    assert result['skipped'] >= 2 and not result['truncated']
    assert [x['path'] for x in search(hidden=False)['entries']] == ['www/sub/Report.TXT']
    assert [x['path'] for x in search(path='www/sub')['entries']] == ['www/sub/Report.TXT']
    assert search(path='www/sub', query='sub')['entries'] == []
    assert search(query='.env')['entries'] == []
    assert [x['path'] for x in search(query='CAFÉ')['entries']] == ['www/sub/Café.TXT']
    assert any(x['folder'] and x['path'] == 'www/sub' for x in search(query='sub')['entries'])
    for args in ({'path': '../outside', 'query': 'x'}, {'path': 'www/link', 'query': 'x'},
                 {'path': '.hera-trash', 'query': 'x'}, {'path': '', 'query': ''},
                 {'path': '', 'query': 'a/b'}, {'path': '', 'query': 'x', 'hidden': 1}):
        try:
            sitefiles.files('file_search', args)
        except (ValueError, OSError):
            continue
        raise AssertionError(f'invalid search accepted: {args!r}')
    deep = Path('levels')
    for _ in range(14):
        deep = deep / 'd'
    deep.mkdir(parents=True)
    (deep / 'needle-visible').touch()  # Sixteen components from the search root.
    (deep / 'd').mkdir()
    (deep / 'd' / 'needle-hidden').touch()
    depth_result = search(query='needle')
    assert [Path(row['path']).name for row in depth_result['entries']] == ['needle-visible']
    assert depth_result['skipped'] > 0
    with patch.object(sitefiles, 'SEARCH_RESULT_LIMIT', 1):
        assert search()['truncated'] and len(search()['entries']) == 1
    with patch.object(sitefiles, 'SEARCH_ENTRY_LIMIT', 1):
        assert search()['truncated'] and search()['scanned'] <= 1
    with patch.object(sitefiles, 'SEARCH_SECONDS', 0):
        assert search()['truncated']
    with patch.object(sitefiles, 'SEARCH_DEPTH_LIMIT', 0):
        assert search()['skipped'] > 0
print('sitefiles search OK')
