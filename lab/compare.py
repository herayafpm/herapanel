"""Compare two fixed-profile runs using aggregate metrics from summarize.py."""
import csv
import json
from pathlib import Path
import sys

from summarize import rows


def read(folder):
    for r in rows(folder):
        if r['trial'] != 'all':
            continue
        mode, phase = r['mode'], r['phase']
        data = json.loads((Path(folder) / (mode + '.json')).read_text())
        if not data.get('fixed') or abs(r['duration_s'] - 45) > 0.5:
            raise ValueError(f'Unexpected profile in {folder}/{mode}')
        if r['sent'] + r['skipped'] != (225 if phase == 'normal' else 450):
            raise ValueError('Incomplete workload')
        yield (mode, phase), r


def compare(before, after):
    old = dict(read(before))
    for key, result in read(after):
        for field in ('sent', 'skipped', 'errors', 'host_p95_mib', 'host_max_mib',
                      'lab_cpu_pct', 'wpa_cpu_pct', 'wpa_throttles', 'wpa_p95_ms',
                      'wpb_p95_ms', 'laravel_p95_ms', 'drain_max_s', 'swap', 'oom'):
            a, b = old[key][field], result[field]
            yield (*key, field, a, b, round(b-a, 2), round(100*(b-a)/a, 2) if a else '')


if __name__ == '__main__':
    writer = csv.writer(sys.stdout)
    writer.writerow(['mode', 'phase', 'metric', 'before', 'after', 'change', 'change_pct'])
    writer.writerows(compare(*sys.argv[1:]))
