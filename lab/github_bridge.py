"""Bounded local GitHub mirror bridge. Tokens are transient and never stored in SQLite."""
import base64
import ctypes
import json
import os
from pathlib import Path
import pwd
import re
import socketserver
import sqlite3
import stat
import subprocess
import tempfile
import threading

import dbconnect
import obs
import siteops

PARENT = Path('/var/lib/hera-git')
SOCKET = Path('/run/hera-agent/github.sock')
NAME = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.][A-Za-z0-9_.-]{0,99}')
TOKEN = re.compile(r'[A-Za-z0-9_]{10,512}')
SESSION = re.compile(r'[a-f0-9]{64}')


def valid_repo(name):
    return isinstance(name, str) and NAME.fullmatch(name) is not None and '..' not in name.split('/', 1)[1]


def authorized(dbpath, query, descriptor, site_id, session):
    if type(site_id) is not int or not 0 < site_id < 10**12 or not isinstance(session, str) or not SESSION.fullmatch(session):
        raise ValueError('invalid request')
    with dbconnect.connect(dbpath) as db:
        db.row_factory = sqlite3.Row
        row = db.execute(query + """ WHERE d.site=? AND d.state='ready'
            AND EXISTS(SELECT 1 FROM sessions se JOIN actors a ON a.id=se.user_id
                       WHERE se.digest=? AND se.expires>unixepoch()
                         AND (a.role='admin' OR EXISTS(SELECT 1 FROM sites owned
                              WHERE owned.id=d.site AND owned.owner=a.id)))
            AND NOT EXISTS(SELECT 1 FROM operations o WHERE o.site=d.site
                           AND o.state IN ('queued','running'))""", (site_id, session)).fetchone()
    if not row or row['stopped']:
        raise ValueError('access denied')
    site = descriptor(row)
    siteops.check_volume(site)
    return site


def no_replace(source, destination):
    """Linux renameat2 prevents replacing an existing mirror, including an empty directory."""
    libc = ctypes.CDLL(None, use_errno=True)
    rename = libc.renameat2
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(source), -100, os.fsencode(destination), 1) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def git(name, token, *args):
    """Use process environment for a temporary header; never put tokens in args or Git config."""
    authorization = base64.b64encode(('x-access-token:' + token).encode()).decode()
    env = {
        'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'HOME': str(PARENT),
        'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_TERMINAL_PROMPT': '0',
        'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'http.https://github.com/.extraheader',
        'GIT_CONFIG_VALUE_0': 'Authorization: Basic ' + authorization,
    }
    command = ['runuser', '-u', 'hera-git', '--', 'prlimit', '--fsize=268435456', '--',
               'git', '-c', 'protocol.allow=never', '-c', 'protocol.https.allow=always',
               '-c', 'http.followRedirects=false', *map(str, args)]
    return subprocess.run(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=120, check=True).stdout


def connect(dbpath, query, descriptor, data):
    site_id, session, repo, access = (data.get(k) for k in ('site', 'session', 'repo', 'token'))
    if not valid_repo(repo) or not isinstance(access, str) or not TOKEN.fullmatch(access):
        raise ValueError('invalid request')
    site = authorized(dbpath, query, descriptor, site_id, session)
    user = pwd.getpwnam('hera-git')
    if PARENT.is_symlink() or not PARENT.is_dir() or PARENT.stat().st_uid != user.pw_uid:
        raise ValueError('invalid Git storage')
    target = PARENT / site['linux_user']
    url = 'https://github.com/' + repo + '.git'
    with siteops.git_lock(site['linux_user']):
        existing = target.exists() or target.is_symlink()
        if existing:
            info = target.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != user.pw_uid:
                raise ValueError('invalid mirror')
            origin = git(site['linux_user'], access, '--git-dir=' + str(target), 'remote', 'get-url', 'origin').decode().strip()
            if origin != url:
                raise ValueError('different mirror already exists')
        with tempfile.TemporaryDirectory(prefix='.github-', dir=PARENT) as temporary:
            os.chown(temporary, user.pw_uid, user.pw_gid)
            os.chmod(temporary, 0o700)
            mirror = Path(temporary) / 'mirror'
            git(site['linux_user'], access, 'clone', '--bare', '--', url, mirror)
            # The session, site and volume may have changed while Git was running.
            if authorized(dbpath, query, descriptor, site_id, session) != site:
                raise ValueError('site changed')
            if existing:
                current = target.lstat()
                if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
                    raise ValueError('mirror changed')
                # Fetch only from the freshly cloned local mirror; Git commits all refs atomically.
                git(site['linux_user'], access, '-c', 'protocol.file.allow=always', '--git-dir=' + str(target),
                    'fetch', '--atomic', '--no-tags', '--', mirror, '+refs/heads/*:refs/heads/*')
            else:
                no_replace(mirror, target)


def start(dbpath, query, descriptor):
    slots = threading.BoundedSemaphore(2)
    locks = {}
    lock_guard = threading.Lock()

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            if not slots.acquire(blocking=False):
                self.wfile.write(b'busy\n')
                return
            try:
                self.request.settimeout(15)
                raw = self.rfile.readline(8193)
                if len(raw) > 8192 or not raw.endswith(b'\n'):
                    raise ValueError('invalid request')
                data = json.loads(raw)
                if not isinstance(data, dict) or set(data) != {'site', 'session', 'repo', 'token'}:
                    raise ValueError('invalid request')
                site_id = data['site']
                if type(site_id) is not int or not 0 < site_id < 10**12:
                    raise ValueError('invalid site')
                with lock_guard:
                    lock = locks.setdefault(site_id, threading.Lock())
                with lock:
                    connect(dbpath, query, descriptor, data)
                self.wfile.write(b'ok\n')
            except Exception as exc:
                # Never log requests or subprocess errors: they can contain credentials.
                obs.event('error', 'github_bridge.failed', error=type(exc).__name__)
                self.wfile.write(b'error\n')
            finally:
                slots.release()

    class Server(socketserver.ThreadingUnixStreamServer):
        daemon_threads = True

    SOCKET.unlink(missing_ok=True)
    server = Server(str(SOCKET), Handler)
    os.chown(SOCKET, 0, pwd.getpwnam('hera-panel').pw_gid)
    SOCKET.chmod(0o660)
    threading.Thread(target=server.serve_forever, daemon=True).start()
