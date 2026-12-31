"""Permanent site removal on a fake filesystem and a recording command runner. No root, no services."""
import os
import re
import sys
import tempfile
import types
from pathlib import Path

LAB = Path(__file__).parent.parent / 'lab'
sys.path.insert(0, str(LAB))
sys.dont_write_bytecode = True
import sitepurge as purge  # noqa: E402
import siteops  # noqa: E402
import siterestore  # noqa: E402

tmp = Path(tempfile.mkdtemp())
purge.ROOT, purge.BASE, purge.UNITS = tmp / 'state', tmp / 'base', tmp / 'units'
purge.CONTAINER_UNITS, purge.TMPFILES, purge.RUN, purge.SITES = tmp / 'containers', tmp / 'tmpfiles', tmp / 'run', tmp / 'srv'
purge.ETC = tmp / 'etc-hera'
purge.LETSENCRYPT = tmp / 'letsencrypt'
purge.GIT = tmp / 'git'
siteops.ROOT = siterestore.ROOT = purge.ROOT
for folder in (purge.ROOT, purge.BASE / 'php', purge.UNITS, purge.TMPFILES, purge.RUN, purge.SITES, purge.ETC, purge.GIT):
    folder.mkdir(parents=True)

commands, sql, backups, users, mount = [], [], [], {}, {'on': True}
fail = set()


def run(*argv, check=True):
    commands.append(argv)
    if argv[0] in fail:
        raise RuntimeError('boom ' + argv[0])
    if argv[0] == 'userdel':
        users.pop(argv[-1])


def backup(site, copy_external=True):
    backups.append((site['linux_user'], copy_external))
    if 'backup' in fail:
        raise RuntimeError('restic failed')
    return {'snapshot': 'a' * 64}


def getpwnam(name):
    if name not in users:
        raise KeyError(name)
    return types.SimpleNamespace(pw_uid=users[name][0], pw_dir=users[name][1])


purge.run = run
purge.pwd = types.SimpleNamespace(getpwnam=getpwnam)
purge.mounted = lambda path: mount['on'] and Path(path) == purge.SITES / 'hp_panel_7'
siteops.backup = backup
sockets = []


def record_sql(query, sock=None):
    sql.append(query)
    sockets.append(sock)


siterestore.sql = record_sql
purge.dbusers.drop_all = lambda name, sock: 0
siterestore.mount_unit = lambda site: 'srv-hera-sites-' + site['linux_user'] + '.mount'
purge.sftpauth.cleanup_site = lambda name: None
siterestore.maintenance = lambda name: False


def make(site_id, installed=True):
    name = f'hp_panel_{site_id}'
    site = dict(linux_user=name, volume=str(purge.SITES / name))
    users[name] = (5000 + site_id, str(purge.BASE / 'homes' / name))
    (purge.SITES / name).mkdir(exist_ok=True)
    for suffix in ('json', 'ext4', 'v1', 'v1.image', 'release', 'schedule') if installed else ():
        (purge.ROOT / f'{name}.{suffix}').write_text('x')
    for path in (purge.UNITS / f'hera-{name}.service', purge.UNITS / f'hera_{name}.slice',
                 purge.UNITS / f'srv-hera-sites-{name}.mount', purge.TMPFILES / f'hera-{name}.conf',
                 purge.CONTAINER_UNITS / str(5000 + site_id) / f'hera-{name}.container',
                 purge.UNITS / f'user-{5000 + site_id}.slice.d' / 'hera.conf',
                 purge.RUN / name / 'php.sock', purge.BASE / 'php' / name / 'app' / 'index.php',
                 purge.ETC / f'{name}.redirects', purge.ETC / 'tls' / name / 'fullchain.pem',
                 purge.ETC / 'tls' / name / 'privkey.pem',
                 purge.LETSENCRYPT / 'live' / name / 'fullchain.pem',
                 purge.LETSENCRYPT / 'archive' / name / 'fullchain1.pem',
                 purge.LETSENCRYPT / 'renewal' / f'{name}.conf',
                 purge.GIT / name / 'config'):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('x')
    return site


def reset():
    commands.clear(); sql.clear(); backups.clear(); fail.clear(); mount['on'] = True


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def remaining(site):
    name = site['linux_user']
    found = [p for p in purge.ROOT.glob(name + '.*')]
    for root in (purge.UNITS, purge.TMPFILES, purge.RUN, purge.BASE / 'php', purge.CONTAINER_UNITS, purge.ETC, purge.LETSENCRYPT, purge.GIT):
        found += [p for p in root.rglob('*') if re.search(re.escape(name) + r'(?![0-9])', str(p)) and p.is_file()]
    return found


def unmount(*_):
    mount['on'] = False


# A neighbour whose name only shares a prefix must survive, and a symlink inside the tree must not be followed.
other = make(70)
outside = tmp / 'precious'
outside.mkdir()
(outside / 'keep').write_text('x')
site = make(7)
os.symlink(outside, purge.BASE / 'php' / 'hp_panel_7' / 'escape')
stopped = []
sys_run = run


def run_with_unmount(*argv, check=True):
    sys_run(*argv, check=check)
    if argv[:2] == ('systemctl', 'disable') and argv[-1].endswith('.mount'):
        mount['on'] = False


purge.run = run_with_unmount
snapshot = purge.purge(site, stopped.append)
check(snapshot == 'a' * 64 and backups == [('hp_panel_7', True)], 'one final backup, copied outside when configured')
check(stopped == [site], 'site stopped first')
check(not remaining(site), f'everything of the site is gone: {remaining(site)}')
check(not (purge.SITES / 'hp_panel_7').exists(), 'volume directory removed')
check((outside / 'keep').exists(), 'symlinks inside the tree are not followed')
check(len(remaining(other)) >= 12 and (purge.ROOT / 'hp_panel_70.json').exists(), 'a site with a similar name is untouched')
check('hp_panel_7' not in users and ('userdel', '-r', 'hp_panel_7') in commands, 'account and home removed')
check(any('DROP DATABASE IF EXISTS `hp_panel_7`' in q and "DROP USER IF EXISTS 'hp_panel_7'@'localhost'" in q for q in sql), 'database and user dropped')
check(not (purge.ROOT / 'hp_panel_7.purge').exists(), 'journal cleaned up')

# Interrupted at the last step: resume does not back up again and finishes.
reset(); mount['on'] = True
site = make(7)
purge.run = run_with_unmount
fail.add('userdel')
try:
    purge.purge(site, lambda s: None)
    raise SystemExit('expected failure')
except purge.PurgeError as error:
    check(error.step == 'account', error.step)
check(backups == [('hp_panel_7', True)] and (purge.ROOT / 'hp_panel_7.purge').read_text() == 'a' * 64, 'backup journaled before anything was removed')
fail.clear(); backups.clear(); commands.clear()
check(purge.purge(site, lambda s: None) == 'a' * 64 and not backups, 'resume reuses the journaled snapshot and does not back up again')
check(not remaining(site) and 'hp_panel_7' not in users, 'resume completes the removal')

# Without a final backup nothing is destroyed.
reset(); mount['on'] = True
site = make(7)
fail.add('backup')
try:
    purge.purge(site, lambda s: None)
    raise SystemExit('expected failure')
except purge.PurgeError as error:
    check(error.step == 'backup akhir', error.step)
check(len(remaining(site)) >= 12 and not sql and 'hp_panel_7' in users and not (purge.ROOT / 'hp_panel_7.purge').exists(),
      'failed backup leaves every file, the database and the account alone')

# A volume that will not unmount is never removed; a volume directory with files is never emptied.
reset(); mount['on'] = True
purge.run = run
try:
    purge.purge(site, lambda s: None)
    raise SystemExit('expected failure')
except purge.PurgeError as error:
    check(error.step == 'volume', error.step)
check((purge.ROOT / 'hp_panel_7.ext4').exists() and not sql, 'image and database kept while still mounted')
mount['on'] = False
(purge.SITES / 'hp_panel_7' / 'stray').write_text('x')
try:
    purge.purge(site, lambda s: None)
    raise SystemExit('expected failure')
except purge.PurgeError as error:
    check(error.step == 'volume', error.step)
check((purge.SITES / 'hp_panel_7' / 'stray').exists() and (purge.ROOT / 'hp_panel_7.ext4').exists(), 'rmdir only, never recursive')

# Sites that never finished installing have nothing to back up.
reset()
(purge.SITES / 'hp_panel_7' / 'stray').unlink()
for path in purge.ROOT.glob('hp_panel_7.*'):
    path.unlink()
(purge.ROOT / 'hp_panel_7.building').write_text('x')
site = make(7, installed=False)
purge.run = run_with_unmount
mount['on'] = True
check(purge.purge(site, lambda s: None) is None and not backups and not remaining(site), 'uninstalled site is cleaned without a backup')

# Identity and restore guards.
for bad in (dict(site, linux_user='hp_panel_0'), dict(site, linux_user='root'), dict(site, volume='/srv/hera/sites/other'),
            dict(site, linux_user='hp_panel_7; rm')):
    try:
        purge.purge(bad, lambda s: None)
        raise SystemExit('accepted ' + str(bad))
    except ValueError:
        pass
site = make(7)
siterestore.maintenance = lambda name: True
try:
    purge.purge(site, lambda s: None)
    raise SystemExit('purged during a restore')
except purge.PurgeError as error:
    check(error.step == 'restore sedang berjalan', error.step)
users['hp_panel_9'] = (5009, '/home/somebody')
siterestore.maintenance = lambda name: False
check(len(remaining(site)) >= 12, 'nothing removed during a restore')
print('site purge OK')
