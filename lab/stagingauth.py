"""HTTP Basic protection for staging sites. The panel stores a generated password until this module has
turned it into an htpasswd file for Nginx; then the plain text is removed from the database.

Probes by the agent and the monitor must not need that password, so they send `X-Hera-Probe` with a
secret only root can read. Nginx accepts it in place of the login and never passes it on to the app."""
import grp
import os
import secrets
import subprocess
from pathlib import Path

ROOT = Path('/var/lib/hera-agent')
FRONTEND = 'hera-nginx'
USER = 'staging'


def htpasswd(name):
    return ROOT/(name+'.htpasswd')


def frontend_gid():
    return grp.getgrnam(FRONTEND).gr_gid


def write_private(path, data, mode=0o640):
    """Atomic write that never follows a link and is readable by the Nginx workers only."""
    temp = path.with_name(path.name+'.new')
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, mode)
    try:
        with os.fdopen(fd, 'w') as file:
            file.write(data)
            os.fchown(file.fileno(), 0, frontend_gid())
            os.fchmod(file.fileno(), mode)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    os.replace(temp, path)


def probe_key():
    path = ROOT/'probe.key'
    if not path.exists():
        write_private(path, secrets.token_hex(16)+'\n', 0o640)
    return path.read_text().strip()


def hash_password(password):
    """SHA-512 crypt through openssl; the password goes in on stdin, never on a command line."""
    out = subprocess.run(['openssl', 'passwd', '-6', '-stdin'], input=password+'\n', check=True,
                         capture_output=True, text=True, timeout=10).stdout.strip()
    if not out.startswith('$6$') or ':' in out or '\n' in out:
        raise ValueError('Unexpected hash')
    return out


def sync(db):
    """Write htpasswd files for passwords the panel has just set. True if anything changed."""
    changed = False
    for row in db.execute("SELECT site,password FROM stagings WHERE password IS NOT NULL").fetchall():
        secret = row['password']
        if len(secret) != 32 or any(c not in '0123456789abcdef' for c in secret):
            db.execute("UPDATE stagings SET password=NULL WHERE site=? AND password=?", (row['site'], secret))
            continue    # not something the panel generates, so it is never used
        write_private(htpasswd(f"hp_panel_{row['site']}"), f"{USER}:{hash_password(secret)}\n")
        # Only clear what was hashed: a rotation during the hashing keeps its new password for the next round.
        db.execute("UPDATE stagings SET password=NULL WHERE site=? AND password=?", (row['site'], secret))
        changed = True
    return changed


def remove(name):
    """Called when a site is purged."""
    htpasswd(name).unlink(missing_ok=True)
