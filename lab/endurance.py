"""Run from the repo root in the dedicated Ubuntu lab."""
import argparse
import csv
import gzip
import json
import pwd
import select
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import bench
import jobs
from summarize import stats, p95

modes = ('native', 'container', 'hybrid')


def save(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, indent=2))
    temp.replace(path)


class Worker:
    def __init__(self, site):
        self.proc = subprocess.Popen(jobs.command(site, 'steady'), stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, bufsize=0)
        self.pool = ThreadPoolExecutor(1)
        self.future = None
        try:
            self.expect(b'READY', 35)
        except Exception:
            self.close()
            raise

    def expect(self, message, timeout):
        if not select.select([self.proc.stdout], [], [], timeout)[0]:
            raise TimeoutError('Worker did not respond')
        if self.proc.stdout.readline().strip() != message:
            raise RuntimeError('Unexpected worker response')

    def job(self):
        start = time.monotonic()
        self.proc.stdin.write(b'job\n')
        self.expect(b'DONE', 12)
        return round(1000*(time.monotonic()-start), 2)

    def flush(self, times):
        if self.future:
            times.append(self.future.result(timeout=14))
            self.future = None

    def close(self):
        self.pool.shutdown()
        self.proc.stdin.close()
        if self.proc.wait(timeout=30):
            raise RuntimeError('Worker exited with errors')


def paths_for(sites):
    paths = {key: bench.groups/f'system.slice/hera-{key}.service' for key in ('nginx','db')}
    for site in sites:
        name = site['linux_user']
        uid = pwd.getpwnam(name).pw_uid
        path = f'hera_{name}.slice' if site['backend']=='systemd' else f'user.slice/user-{uid}.slice'
        paths[site['site']] = bench.groups/path
    return paths


def report(folder):
    rows = []
    for file in sorted(folder.glob('*.json.gz')):
        with gzip.open(file,'rt') as f:
            run = json.load(f)
        for phase in ('normal','spike'):
            sample = run[phase]
            row = dict(mode=run['mode'],trial=run['trial'],worker=run['worker'],phase=phase,
                       jobs=len(sample['jobs']),job_p95_ms=p95(sample['jobs']),**stats([sample]))
            for ram in (2,4,8):
                used = row['host_p95_mib'] if phase=='normal' else row['host_max_mib']
                row[f'free_{ram}g_mib'] = round(ram*1024-used,2)
                row[f'margin_{ram}g_mib'] = round(ram*768-used,2)
            rows.append(row)
    with (folder/'summary.tmp').open('w') as out:
        writer = csv.DictWriter(out,fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    (folder/'summary.tmp').replace(folder/'summary.csv')


def comparison(folder):
    files = sorted(folder.glob('*.json.gz'))
    lines = ['# Benchmark WSL • ' + folder.name, '',
             f'Profil selesai **{len(files)}**. Lihat [status](status.json) dan [CSV per putaran](summary.csv).',
             '', '## Hasil gabungan',
             '', 'RAM host dalam MiB, CPU rata-rata dalam persen satu inti. Latensi p95 dalam ms. Kolom HTTP berisi jumlah respons sukses dan slot yang dilewati.', '',
             '| Mode | Worker | Putaran | Beban | RAM p95 | Puncak | CPU | WP A | WP B | Laravel | Job selesai | HTTP sukses / dilewati | OOM | Swap halaman |',
             '|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    capacity = ['', '## Simulasi anggaran RAM dengan worker', '',
                'Sisa nominal setelah mengurangi RAM p95 normal terburuk antarputaran. Cadangan minimum berturut-turut 512, 1.024 dan 2.048 MiB. Angka ini hanya proyeksi dari host WSL yang sama. Email dan backup belum diuji.', '',
                '| Mode | 2 GiB | 4 GiB | 8 GiB |', '|---|---:|---:|---:|']
    for mode in modes:
        for enabled in (True,False):
            runs = []
            for path in files:
                if path.name.startswith(mode+'-') and path.name.endswith('-on.json.gz' if enabled else '-off.json.gz'):
                    with gzip.open(path,'rt') as src:
                        runs.append(json.load(src))
            if not runs:
                continue
            if enabled:
                worst = max(stats([r['normal']])['host_p95_mib'] for r in runs)
                capacity.append('| ' + mode + ' | ' + ' | '.join(f'{g*1024-worst:.0f} MiB' for g in (2,4,8)) + ' |')
            for label in ('normal','spike'):
                phases = [r[label] for r in runs]
                x = stats(phases)
                values = [mode,'aktif' if enabled else 'mati',len(runs),label]
                values += [round(x[k],1) for k in ('host_p95_mib','host_max_mib','lab_cpu_pct','wpa_p95_ms','wpb_p95_ms','laravel_p95_ms')]
                values += [sum(len(p['jobs']) for p in phases),str(x['sent']-x['errors'])+' / '+str(x['skipped']),x['oom'],x['swap']]
                lines.append('| '+' | '.join(map(str,values))+' |')
    tmp = folder/'report.tmp'
    tmp.write_text('\n'.join(lines+capacity)+'\n')
    tmp.replace(folder/'report.md')


def measure(args, mode, sites, trial, enabled):
    folder = args.folder
    paths = paths_for(sites)
    stem = f'{mode}-{trial}-{"on" if enabled else "off"}'
    row = dict(mode=mode,trial=trial,worker=enabled)
    worker = Worker(next(s for s in sites if s['site']=='laravel')) if enabled else None
    try:
        for label, duration in [('normal', 1800), ('spike', 300)]:
            times = []
            def tick(n, sample):
                if worker and n % 5 == 0:
                    worker.flush(times)
                    worker.future = worker.pool.submit(worker.job)
                if n % 10 == 0:
                    status(folder, stem, label, n, duration, len(times), round(sample['host']))
            if args.quick:
                duration = 15
            r = bench.phase(paths,duration,label=='spike',True,tick)
            if worker:
                worker.flush(times)
            r['jobs'] = times
            row[label] = r
            if r['stop'] or any(x[2]!='ok' for x in r['responses']):
                raise RuntimeError(stem+' HTTP failure')
            print(stem,label,len(r['responses']),len(times),flush=True)
    finally:
        if worker:
            worker.close()
    temp = folder/(stem+'.tmp')
    with gzip.open(temp,'wt') as out:
        json.dump(row,out)
    temp.replace(folder/(stem+'.json.gz'))
    report(folder)
    comparison(folder)


def status(folder, mode, phase, elapsed=0, duration=0, jobs=0, ram=None):
    save(folder/'status.json',dict(time=time.strftime('%F %T %Z'),mode=mode,phase=phase,
                                   elapsed_s=elapsed,duration_s=duration,jobs=jobs,host_mib=ram))


def main(args):
    folder = args.folder
    if args.resume:
        profile = json.loads((folder/'profile.json').read_text())
        if profile['quick'] != args.quick:
            raise ValueError('Profile mismatch')
    else:
        folder.mkdir(parents=True,exist_ok=False)
        save(folder/'profile.json', dict(quick=args.quick,normal=15 if args.quick else 1800,
         spike=15 if args.quick else 300,worker_interval=5,ram_mib=bench.numbers('/proc/meminfo')['MemTotal']/1024,
         start=time.strftime('%F %T %Z')))
    comparison(folder)
    matrix = json.loads(subprocess.check_output([args.hera,'matrix','examples/lab.json']))
    def deploy(mode):
        status(folder,mode,'deploy')
        subprocess.run([sys.executable,'-B','lab/isolation.py',args.hera,mode],check=True,timeout=300)
    try:
        for mode in modes:
            if args.resume and len(list(folder.glob(mode+'-*.json.gz'))) == (1 if args.quick else 6):
                continue
            deploy(mode)
            sites = matrix[mode]['sites']
            paths = paths_for(sites)
            idle = 2 if args.quick else 900
            for n in range(0,idle,10):
                status(folder,mode,'idle',n,idle)
                time.sleep(min(10,idle-n))
            save(folder/(mode+'-idle.json'),bench.sample(paths))
            for trial in range(1,2 if args.quick else 4):
                for enabled in (trial%2==1,trial%2==0):
                    if args.quick and not enabled:
                        continue
                    suffix = 'on' if enabled else 'off'
                    if args.resume and (folder/f'{mode}-{trial}-{suffix}.json.gz').exists():
                        continue
                    measure(args,mode,sites,trial,enabled)
        subprocess.run([sys.executable,'-B','lab/isolation.py',args.hera,'hybrid','--verify'], check=True)
        status(folder,'hybrid','complete')
    except BaseException as exc:
        try:
            deploy('hybrid')
        finally:
            status(folder,'hybrid','failed: '+str(exc)[:160])
        raise


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('hera')
    parser.add_argument('folder',type=Path)
    parser.add_argument('--resume',action='store_true')
    parser.add_argument('--quick',action='store_true')
    main(parser.parse_args())
