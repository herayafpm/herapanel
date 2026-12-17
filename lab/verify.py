"""Inspect the live kernel state and check synthetic volume permissions."""
import json
from http.client import HTTPConnection
from web import address
import os
import pwd
import subprocess
import time
from pathlib import Path

def output(*args):
    return subprocess.check_output(args, text=True).strip()


def as_user(name, uid):
    return ['runuser', '-u', name, '--', 'env', f'XDG_RUNTIME_DIR=/run/user/{uid}',
            f'DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{uid}/bus']


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def request(host, path, expected):
    conn = HTTPConnection(address, timeout=15)
    try:
        conn.request('GET', path, headers={'Host': host})
        response = conn.getresponse()
        require(response.status == expected, f'{host}{path}: HTTP {response.status}')
        return response.read()
    finally:
        conn.close()


def verify(sites):
    time.sleep(2)
    request('unknown.hera.test', '/', 404)
    networks = {os.readlink('/proc/1/ns/net')}
    for site in sites:
        name = site['linux_user']
        host = site['site'] + '.hera.test'
        request(host, '/index.php', 404)
        probe = '/'
        if (Path(site['volume']) / 'www').is_dir():
            probe = '/__hera'
            page = request(host + ':18787', '/', 200)
            title = 'HeraLaravel' if site['site'] == 'laravel' else 'Hera ' + site['site'].upper()
            require(title.encode() in page, host + ' application')
            request(host, '/wp-includes/blocks/site-title/style.min.css',
                    404 if site['site'] == 'laravel' else 200)
            request(host, '/.env', 404)
            request(host, '/wp-config.php', 404)
        result = json.loads(request(host, probe, 200))
        cache = result['opcache']
        require(cache['enabled'] and not cache['full'], host + ' OPcache')
        if probe == '/__hera':
            require(cache['scripts'] > 0, host + ' no cached scripts')
        require(result['denied'] == 2 * (len(sites) - 1), host + ' database isolation')
        require(result['site'] == site['site'] and result['runtime'] == site['backend']
                and result['sapi'] == 'fpm-fcgi', host + ' routing')
        require((Path(site['volume']) / 'own').read_text() == site['site'], host + ' volume')
        uid = pwd.getpwnam(name).pw_uid
        unit = f'hera-{name}.service'
        if site['backend'] == 'systemd':
            pid = output('systemctl', 'show', unit, '-p', 'MainPID', '--value')
            group = f'hera_{name}.slice'
        else:
            user = as_user(name, uid)
            pid = output(*user, 'podman', 'inspect', '--format', '{{.State.Pid}}', name)
            group = f'user.slice/user-{uid}.slice'
            require(output(*user, 'podman', 'info', '--format', '{{.Host.Security.Rootless}}') == 'true', name)
        proc = Path('/proc') / pid
        if site['backend'] != 'systemd':
            mapping = [list(map(int, line.split())) for line in (proc / 'uid_map').read_text().splitlines()]
            require([uid, uid, 1] in mapping and all(row[1] != 0 for row in mapping), name + ' uid map')
        require(proc.stat().st_uid == uid, name + ' uid')
        require(b'php-fpm' in (proc / 'cmdline').read_bytes(), name + ' probe failed')
        status = dict(line.split(':', 1) for line in (proc / 'status').read_text().splitlines())
        for field, expected in [('CapEff', 0), ('NoNewPrivs', 1), ('Seccomp', 2)]:
            require(int(status[field], 16) == expected, name + ' ' + field)
        net = os.readlink(proc / 'ns/net')
        require(net not in networks, name + ' shared network')
        networks.add(net)
        devices = (proc / 'net/dev').read_text().splitlines()[2:]
        require(all(line.strip().startswith('lo:') for line in devices), name + ' network')
        path = (proc / 'cgroup').read_text().strip()
        require((path + '/').startswith('0::/' + group + '/'), path)
        cg = Path('/sys/fs/cgroup') / group
        limits = site['limits']
        quota, period = map(int, (cg / 'cpu.max').read_text().split())
        require(quota * 100 == period * int(limits['CPUQuota'][:-1]), name + ' cpu')
        require(int((cg / 'memory.max').read_text()) == int(limits['MemoryMax'][:-1]) * 1048576, name + ' ram')
        require(int((cg / 'pids.max').read_text()) == limits['TasksMax'], name + ' tasks')
        for target in sites:
            own = target == site
            for flag, file in [('-r', target['volume'] + '/own'), ('-w', target['volume']), ('-w', target['socket'])]:
                code = subprocess.run(['runuser', '-u', name, '--', '/usr/bin/test', flag, file]).returncode
                require(code == (0 if own else 1), f'{name} {flag} {file}')
        print('PASS', name, site['backend'], pid, limits)
