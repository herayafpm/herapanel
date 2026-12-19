"""After a boot, bring back ready sites whose runtime did not come back.

The agent starts in parallel with the site units, so the check waits until systemd says startup is over
(a unit still "activating" is not drift). A site that is ready in the panel but has no mounted volume, no
running service or no PHP socket is queued again and goes through the normal reconcile, with its
install retry limits. Stopped, paused, suspended, deleting and restoring sites are never touched.
"""
import subprocess
from pathlib import Path

SETTLED = ('running', 'degraded')


def run_ok(*argv):
    try:
        return subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def system_state():
    try:
        done = subprocess.run(['systemctl', 'is-system-running'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ''
    return done.stdout.decode(errors='replace').strip()


def settled():
    return system_state() in SETTLED


def drift(site, user_prefix):
    """Why a ready site is not really running, or None. user_prefix(name) is the argv prefix to act as the site user."""
    name = site['linux_user']
    if not Path(site['volume']).is_mount():
        return 'volume tidak terpasang'
    unit = f'hera-{name}.service'
    if site['backend'] == 'systemd':
        if not run_ok('systemctl', 'is-active', '--quiet', unit):
            return 'layanan tidak aktif'
    elif not run_ok(*user_prefix(name), 'systemctl', '--user', 'is-active', '--quiet', unit):
        return 'kontainer tidak aktif'
    if not Path(site['socket']).exists():
        return 'soket PHP tidak ada'
    return None


def recover(db, query, descriptor, check, maintenance):
    """Queue ready sites that fail check(site). Returns [(site id, reason)]."""
    queued = []
    for row in db.execute(query + " WHERE d.state='ready'").fetchall():
        if row['stopped']:
            continue
        site = descriptor(row)
        if maintenance(site['linux_user']):
            continue
        try:
            reason = check(site)
        except Exception as error:
            reason = 'pemeriksaan gagal (' + type(error).__name__ + ')'
        if reason and db.execute("UPDATE deployments SET state='queued',message=? WHERE site=? AND generation=? AND state='ready'",
                                 (f'Dipulihkan setelah boot: {reason}.', row['site'], row['generation'])).rowcount:
            queued.append((row['site'], reason))
    return queued
