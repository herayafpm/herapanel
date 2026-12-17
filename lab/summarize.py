"""Aggregate the samples from bench.py. Output CSV to stdout."""
import csv
import json
import math
from pathlib import Path
import sys


def p95(values):
    return sorted(values)[math.ceil(.95 * len(values)) - 1] if values else None


def stats(phases):
    samples = [s for p in phases for s in p['samples']]
    responses = [r for p in phases for r in p['responses']]
    endpoints = [(p['samples'][0], p['samples'][-1]) for p in phases]
    duration = sum(b['t'] - a['t'] for a,b in endpoints)
    result = dict(duration_s=duration, sent=len(responses),
                  errors=sum(r[2]!='ok' for r in responses),
                  skipped=sum(sum(p.get('skipped',{}).values()) for p in phases),
                  capped=sum(bool(p['stop']) for p in phases),
                  drain_max_s=max(p['drain'] for p in phases))
    for k in ('oom','swap','psi'):
        result[k] = sum(b[k] - a[k] for a,b in endpoints)
    for key, values in [('host',[s['host'] for s in samples]),
                        ('lab',[sum(c[0] for c in s['cg'].values()) for s in samples])]:
        result[key+'_p95_mib'] = p95(values)
        result[key+'_max_mib'] = max(values)
    if len(samples[0]['cg']['wpa']) >= 5:
        for i,label in ((3,'anon'),(4,'file')):
            result[label+'_p95_mib'] = p95([sum(c[i] for c in s['cg'].values()) for s in samples])
    result['lab_cpu_pct'] = 0
    for site in ('wpa','wpb','laravel','nginx','db'):
        delta = sum(b['cg'][site][1]-a['cg'][site][1] for a,b in endpoints)
        cpu = delta / duration / 10000
        result['lab_cpu_pct'] += cpu
        result[site+'_cpu_pct'] = cpu
        result[site+'_throttles'] = sum(b['cg'][site][2]-a['cg'][site][2] for a,b in endpoints)
        result[site+'_p95_mib'] = p95([s['cg'][site][0] for s in samples])
        if site in ('nginx','db'):
            continue
        times = [r[1] for r in responses if r[0]==site and r[2]=='ok']
        result[site+'_n'] = len(times)
        result[site+'_p95_ms'] = p95(times)
    return {k:round(v,2) if isinstance(v,float) else v for k,v in result.items()}


def rows(folder):
    for mode in ('native','container','hybrid'):
        data = json.loads((Path(folder)/(mode+'.json')).read_text())
        assert len(data['rounds']) == 3
        base = dict(mode=mode,idle_host_mib=round(data['idle']['host'],2),
                    idle_lab_mib=round(sum(c[0] for c in data['idle']['cg'].values()),2))
        for site,elapsed,status in data['first']:
            assert status=='ok'
            base[site+'_first_ms'] = elapsed
        for label in ('normal','spike'):
            phases = [r[label] for r in data['rounds']]
            for n,phase in enumerate(phases,1):
                yield dict(**base,phase=label,trial=n,**stats([phase]))
            yield dict(**base,phase=label,trial='all',**stats(phases))


if __name__ == '__main__':
    records = list(rows(sys.argv[1]))
    writer = csv.DictWriter(sys.stdout,fieldnames=records[0].keys())
    writer.writeheader()
    writer.writerows(records)
