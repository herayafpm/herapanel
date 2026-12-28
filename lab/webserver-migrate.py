#!/usr/bin/env python3
"""Migrate a running HeraPanel installation between Nginx and OpenLiteSpeed.

The target web server must already be installed on the host (Nginx package or OpenLiteSpeed in /usr/local/lsws).
Creates and verifies a panel state checkpoint first, then updates the module registry and /etc/hera/web_server,
restarts the agent to render and start the target frontend, and verifies ready sites over loopback. On failure it
restores the previous registry and web server choice and restarts the old frontend.
"""
import argparse
import base64
import http.client
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modules  # noqa: E402
import webserver  # noqa: E402

DB = Path(os.environ.get('HERA_DATA', '/var/lib/hera-panel/data')) / 'hera.db'


def target_available(target):
    if target == 'nginx':
        return Path('/usr/sbin/nginx').is_file() and Path('/etc/nginx/mime.types').is_file()
    return Path('/usr/local/lsws/bin/openlitespeed').is_file()


def ready_hosts():
    import sqlite3
    conn = sqlite3.connect('file:' + str(DB) + '?mode=ro', uri=True, timeout=10)
    try:
        rows = conn.execute("""SELECT s.domain FROM sites s JOIN deployments d ON d.site=s.id
            WHERE d.state='ready'
              AND NOT EXISTS(SELECT 1 FROM stagings st WHERE st.site=s.id)
              AND NOT EXISTS(SELECT 1 FROM paused p WHERE p.site=s.id)
              AND NOT EXISTS(SELECT 1 FROM deletions dl WHERE dl.site=s.id)
            ORDER BY s.id""").fetchall()
    finally:
        conn.close()
    return [row[0] for row in rows]


def check_sites(hosts, timeout=90):
    deadline = time.time() + timeout
    while time.time() < deadline:
        ok = True
        for host in hosts:
            conn = http.client.HTTPConnection('127.0.0.1', 18788, timeout=5)
            try:
                conn.request('GET', '/', headers={'Host': host})
                response = conn.getresponse()
                response.read()
                if response.status != 200:
                    ok = False
            except OSError:
                ok = False
            finally:
                conn.close()
        if ok:
            return True
        time.sleep(1)
    return False


def main(argv=None):
    parser = argparse.ArgumentParser(description='Migrasi web server HeraPanel pada instalasi berjalan')
    parser.add_argument('--to', choices=sorted(webserver.CHOICES), required=True)
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        print('Jalankan sebagai root.', file=sys.stderr)
        return 2
    target = args.to
    current = webserver.name()
    if target == current:
        print(json.dumps({'ok': True, 'message': 'Web server sudah ' + current + '.', 'web_server': current}))
        return 0
    if not target_available(target):
        print('Target belum terpasang: ' + ('paket Nginx /etc/nginx/mime.types' if target == 'nginx'
                                             else '/usr/local/lsws/bin/openlitespeed'), file=sys.stderr)
        return 2
    try:
        checkpoint = modules.create_checkpoint(out=lambda text: print(text, file=sys.stderr))
    except Exception as error:
        print('Migrasi dibatalkan: ' + str(error), file=sys.stderr)
        return 4
    hosts = ready_hosts()
    old_state = json.loads(json.dumps(modules.load_state()))
    state = modules.load_state()
    print('migrasi web server', current, '->', target, 'checkpoint', checkpoint, 'sites', len(hosts), flush=True)
    try:
        result = subprocess.run(['systemctl', 'show', 'hera-agent', '-p', 'LoadState', '--value'],
                                capture_output=True, text=True, timeout=10)
        if result.stdout.strip() not in ('loaded', ''):
            raise RuntimeError('layanan agen tidak tersedia')
        state['modules'].pop('nginx', None)
        modules.record(state, modules.WEB_SERVERS[target], True)
        old_mid = modules.WEB_SERVERS[current]
        if old_mid in state['modules']:
            state['modules'][old_mid]['enabled'] = False
        state['web_server'] = target
        # Stop the old frontend before changing the unit/config so systemd starts the target cleanly
        # instead of trying to reload the old web server process with the new unit's ExecReload.
        subprocess.run(['systemctl', 'stop', 'hera-sites.service'], check=False, timeout=120)
        modules.save_state(state)
        webserver.write(target)
        subprocess.run(['systemctl', 'restart', 'hera-agent'], check=True, timeout=180)
        if not check_sites(hosts):
            raise RuntimeError('situs tidak merespons setelah migrasi')
        subprocess.run(['systemctl', 'restart', 'hera-monitor'], check=False, timeout=60)
        # Restart panel only if needed? its view reads DB; no.
        print(json.dumps({'ok': True, 'from': current, 'to': target, 'checkpoint': checkpoint,
                          'sites': hosts, 'verified': True}))
        return 0
    except Exception as error:
        print('Migrasi gagal, mengembalikan ' + current + ': ' + str(error), file=sys.stderr)
        try:
            subprocess.run(['systemctl', 'stop', 'hera-sites.service'], check=False, timeout=120)
            modules.save_state(old_state)
            webserver.write(current)
            subprocess.run(['systemctl', 'restart', 'hera-agent'], check=False, timeout=180)
            restored = check_sites(hosts, timeout=60)
            print('rollback web server ' + current + ' sites_ok=' + str(restored), file=sys.stderr, flush=True)
        except Exception as rollback:
            print('Rollback gagal: ' + str(rollback), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
