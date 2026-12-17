"""WSL lab benchmark. Run as root from repo root with a trusted hera binary."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json, pwd, subprocess, sys, time
from verify import request

clock = time.monotonic
sites = ['wpa','wpb','laravel']
users = ['hp_aksara_wpa','hp_selaras_wpb','hp_aksara_laravel']
groups = Path('/sys/fs/cgroup')
titles = [b'Hera WPA', b'Hera WPB', b'HeraLaravel']


def hit(i):
    start = clock()
    try:
        page = request(sites[i]+'.hera.test:18787','/',200)
        status = 'ok' if titles[i] in page else 'wrong-page'
    except Exception as exc:
        status = str(exc)
    return [sites[i], round(1000*(clock()-start),2), status]


def numbers(path):
    return {x.split()[0].rstrip(':'):int(x.split()[1]) for x in Path(path).read_text().splitlines()}


def sample(paths):
    m = numbers('/proc/meminfo')
    vm = numbers('/proc/vmstat')
    pressure = Path('/proc/pressure/memory').read_text().splitlines()[0]
    data = dict(t=clock(),host=(m['MemTotal']-m['MemAvailable'])/1024,
                avail=m['MemAvailable']/1024,swap=vm['pswpin']+vm['pswpout'],
                oom=vm['oom_kill'],psi=int(pressure.split('total=')[1]),cg={})
    for name, path in paths.items():
        cpu = numbers(path/'cpu.stat')
        mem = numbers(path/'memory.stat')
        data['cg'][name] = [int((path/'memory.current').read_text())/1048576,
                            cpu['usage_usec'],cpu.get('nr_throttled',0),
                            mem['anon']/1048576,mem['file']/1048576]
    return data


def phase(paths, seconds, spike, fixed, tick=None):
    # Each second leaves the two control streams at identical offsets.
    schedule = [(0,0),(.2,2),(.4,1),(.6,2 if fixed else 0),(.8,2)]
    if spike:
        schedule = sorted(schedule + [(x/10,0) for x in (1,3,5,7,9)])
    jobs, samples, pending = [], [], []
    skipped = dict.fromkeys(sites,0)
    reason = ''
    with ThreadPoolExecutor(24) as pool:
        start = clock()
        for n in range(seconds):
            samples.append(sample(paths))
            if samples[-1]['avail'] < 512 or samples[-1]['oom'] > samples[0]['oom']:
                raise RuntimeError('Memory safety stop')
            if tick:
                tick(n, samples[-1])
            for offset,i in schedule:
                time.sleep(max(0,start+n+offset-clock()))
                if any(f.done() and f.result()[2]!='ok' for _,f in pending):
                    reason = 'http'
                    break
                pending = [(j,f) for j,f in pending if not f.done()]
                if sum(j==i for j,f in pending)>=8:
                    if fixed:
                        skipped[sites[i]] += 1
                        continue
                    reason = 'backlog-'+sites[i]
                    break
                jobs.append((i,pool.submit(hit,i)))
                pending.append(jobs[-1])
            if reason:
                break
        if not reason:
            time.sleep(max(0,start+seconds-clock()))
        samples.append(sample(paths))
        end = clock()
    return dict(skipped=skipped,seconds=end-start,stop=reason,drain=clock()-end,
                responses=[f.result() for _,f in jobs],samples=samples)


def measure(mode, folder, fixed):
    paths = {'db':groups/'system.slice/hera-db.service','nginx':groups/'system.slice/hera-nginx.service'}
    for site,user in zip(sites,users):
        native = groups/f'hera_{user}.slice'
        paths[site] = native if mode=='native' or (mode=='hybrid' and site!='wpa') else groups/f'user.slice/user-{pwd.getpwnam(user).pw_uid}.slice'
    time.sleep(18)
    result = dict(fixed=fixed,mode=mode,idle=sample(paths),rounds=[])
    with ThreadPoolExecutor(3) as pool:
        result['first'] = list(pool.map(hit,range(3)))
    for n in range(3):
        row = {}
        for label,seconds in [('normal',15),('spike',10)]:
            row[label] = phase(paths,15 if fixed else seconds,label=='spike',fixed)
            r = row[label]
            print(mode,n,label,len(r['responses']),r['stop'],flush=True)
            if any(x[2]!='ok' for x in r['responses']):
                raise RuntimeError('HTTP failure')
        result['rounds'].append(row)
        (folder/(mode+'.json')).write_text(json.dumps(result))
        time.sleep(2)
    result['opcache'] = {}
    for site in sites:
        cache = json.loads(request(site+'.hera.test','/__hera',200))['opcache']
        if not cache['enabled'] or cache['full'] or not cache['hits']:
            raise RuntimeError('OPcache check failed for ' + site)
        result['opcache'][site] = cache
    (folder/(mode+'.json')).write_text(json.dumps(result))


if __name__ == '__main__':
    folder = Path(sys.argv[2])
    folder.mkdir(parents=True,exist_ok=False)
    fixed = '--fixed' in sys.argv
    mode = ''
    try:
        for mode in ('native','container','hybrid'):
            subprocess.run([sys.executable,'-B','lab/isolation.py',sys.argv[1],mode],check=True)
            measure(mode,folder,fixed)
    finally:
        if mode!='hybrid':
            subprocess.run([sys.executable,'-B','lab/isolation.py',sys.argv[1],'hybrid'],check=True)
