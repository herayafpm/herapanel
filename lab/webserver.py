"""Which public web server this installation uses. The choice is made once, when HeraPanel is installed, and kept
in /etc/hera/web_server. Changing it on a running server needs its own migration plan, so nothing here switches it."""
import os
from pathlib import Path

CHOICES = ('nginx', 'openlitespeed')
FILE = Path(os.environ.get('HERA_WEB_SERVER_FILE', '/etc/hera/web_server'))
# Sites are reached by the agent and the monitor on loopback. With OpenLiteSpeed the probes use their own listener,
# which has no staging login, so no secret has to be sent in a header.
PUBLIC_PORT = 18788
PROBE_PORT = 18789


def name():
    try:
        value = FILE.read_text(encoding='ascii').strip()
    except OSError:
        return 'nginx'
    return value if value in CHOICES else 'nginx'


def probe_port():
    return PROBE_PORT if name() == 'openlitespeed' else PUBLIC_PORT


def probe_needs_secret():
    """Nginx lets the probe past the staging login with a secret header; OpenLiteSpeed uses another listener."""
    return name() == 'nginx'


def write(choice):
    """Called by the installer (root). Atomic; never follows a link."""
    if choice not in CHOICES:
        raise ValueError('Unknown web server')
    FILE.parent.mkdir(parents=True, exist_ok=True)
    temp = FILE.with_name(FILE.name + '.new')
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, 'w') as out:
        out.write(choice + '\n')
        out.flush()
        os.fsync(out.fileno())
    os.replace(temp, FILE)
