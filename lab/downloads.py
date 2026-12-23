"""Local streaming bridge between the panel and the unprivileged volume worker."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import pwd
import socketserver
import sqlite3
import subprocess
import sys
import threading

import dbconnect
import obs
from siteops import ROOT, check_volume, require


@contextmanager
def volume_lock(name, *, exclusive=False):
    with (ROOT / (name + '.lock')).open('ab') as lock:
        fcntl.flock(lock, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        yield


def start(dbpath, query, descriptor, maintenance):
    slots = threading.BoundedSemaphore(4)

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            if not slots.acquire(blocking=False):
                self.wfile.write(b'busy\n')
                return
            try:
                self.request.settimeout(30)
                data = json.loads(self.rfile.readline(8192))
                with dbconnect.connect(dbpath) as db:
                    db.row_factory = sqlite3.Row
                    row = db.execute(query + """ WHERE d.site=? AND d.state='ready'
                        AND EXISTS(SELECT 1 FROM sessions se JOIN actors a ON a.id=se.user_id
                                   WHERE se.digest=? AND se.expires>unixepoch() AND a.role='admin')
                        AND NOT EXISTS(SELECT 1 FROM operations o WHERE o.site=d.site
                            AND o.kind='restore_full' AND o.state IN ('queued','running'))""",
                        (data['site'], data['session'])).fetchone()
                require(row and not row['stopped'], 'Akses ditolak.')
                site = descriptor(row)
                name = site['linux_user']
                with volume_lock(name):
                    require(not maintenance(name), 'Pemulihan aktif.')
                    check_volume(site)
                    self.request.setblocking(True)
                    with subprocess.Popen(
                        [sys.executable, '-IB', Path(__file__).with_name('sitefiles.py'), name, 'download'],
                        stdin=subprocess.PIPE, stdout=self.request, stderr=subprocess.DEVNULL,
                    ) as worker:
                        try:
                            worker.communicate(json.dumps({'path': data['path']}).encode(), timeout=3600)
                        except subprocess.TimeoutExpired:
                            worker.kill()
            except Exception as exc:
                # Do not log request fields or paths: only the failure class is safe.
                obs.event('error', 'download.failed', error=type(exc).__name__)
            finally:
                slots.release()

    class Server(socketserver.ThreadingUnixStreamServer):
        daemon_threads = True

    path = Path('/run/hera-agent/download.sock')
    path.unlink(missing_ok=True)
    server = Server(str(path), Handler)
    os.chown(path, 0, pwd.getpwnam('hera-panel').pw_gid)
    path.chmod(0o660)
    threading.Thread(target=server.serve_forever, daemon=True).start()
