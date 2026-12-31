"""Permanent removal of a deleted site: runtime, volume, database and Linux account.

Runs as root. Every path is built from the site's integer id and never from stored text, nothing follows a
symlink, and every step is safe to run again. A journal records that the final backup is done, so an
interrupted purge continues where it stopped instead of backing up a half-removed site, and nothing is
destroyed without that backup. Customer backups (/var/backups/hera/<name>) and the external repository
settings are kept on purpose.
"""
import os
import pwd
import re
import shutil
import subprocess
import traceback
from pathlib import Path

import aliases
import cfdns
import dbextra
import dbusers
import dirprotect
import fsquota
import ipblock
import public_site
import sftpauth
import sitelogs
import siteops
import siterestore
from isolation import base as BASE, units as UNITS
from siteops import ROOT
from web import account_lock

SITES = Path('/srv/hera/sites')
CONTAINER_UNITS = Path('/etc/containers/systemd/users')
TMPFILES = Path('/etc/tmpfiles.d')
RUN = Path('/run/hera')
ETC = Path('/etc/hera')
LETSENCRYPT = Path('/etc/letsencrypt')
GIT = Path('/var/lib/hera-git')
NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')


class PurgeError(Exception):
    def __init__(self, step):
        super().__init__(step)
        self.step = step


def run(*argv, check=True):
    return subprocess.run(argv, check=check, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)


def mounted(path):
    return Path(path).is_mount()


def unlink(path):
    Path(path).unlink(missing_ok=True)


def remove_tree(path):
    path = Path(path)
    if path.is_symlink():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def final_backup(site):
    name = site['linux_user']
    if not (ROOT / (name + '.json')).exists():
        return None     # never fully installed, so there is no customer data yet
    if not mounted(site['volume']):
        raise RuntimeError('Volume tidak terpasang, backup akhir tidak mungkin.')
    return siteops.backup(site, copy_external=True)['snapshot']


def runtime(site):
    name = site['linux_user']
    unit = f'hera-{name}.service'
    run('systemctl', 'disable', '--now', unit, check=False)
    unlink(UNITS / unit)
    unlink(UNITS / f'hera_{name}.slice')
    try:
        uid = pwd.getpwnam(name).pw_uid
    except KeyError:
        return
    run('loginctl', 'terminate-user', name, check=False)
    run('loginctl', 'disable-linger', name, check=False)
    unlink(CONTAINER_UNITS / str(uid) / f'hera-{name}.container')
    unlink(UNITS / f'user-{uid}.slice.d' / 'hera.conf')
    try:
        (UNITS / f'user-{uid}.slice.d').rmdir()
    except OSError:
        pass


def volume(site):
    name = site['linux_user']
    sftpauth.cleanup_site(name)
    unit = siterestore.mount_unit(site)
    run('systemctl', 'disable', '--now', unit, check=False)
    unlink(UNITS / unit)
    path = Path(site['volume'])
    if mounted(path):
        raise RuntimeError('Volume masih terpasang.')
    try:
        path.rmdir()    # never recursive: anything left here is not ours to delete
    except FileNotFoundError:
        pass


def state_files(site):
    name = site['linux_user']
    for path in sorted(ROOT.glob(name + '.*')):
        if path.name in (name + '.purge', name + '.databases.json'):
            continue
        if path.is_dir() and not path.is_symlink():
            raise RuntimeError('Sisa pekerjaan lain ditemukan: ' + path.name)
        path.unlink()


def database(site):
    name = site['linux_user']
    sock = site.get('dbsock', siterestore.endpoint)
    drop = f"DROP DATABASE IF EXISTS `{name}`; DROP USER IF EXISTS '{name}'@'localhost';"
    siterestore.sql(drop, sock)
    dbusers.drop_all(name, sock)
    dbextra.drop_all(name, sock)
    # An old copy that an admin has not discarded yet sits in the shared instance (dedicated ones are removed whole).
    if site.get('dbleft'):
        siterestore.sql(drop, site['dbleft'])
        dbusers.drop_all(name, site['dbleft'])
        dbextra.drop_all(name, site['dbleft'])
    dbextra.path_for(name).unlink(missing_ok=True)


def dns(site):
    """Delete the DNS records this panel created, then every DNS credential of the site. Nothing else in the zone is
    touched. A Cloudflare outage must not keep a token on disk, so the credentials go either way and the records
    left behind are reported in the journal."""
    name = site['linux_user']
    try:
        removed = cfdns.cleanup(site, public_site.profile)
        if removed:
            print(f'dns cleanup site={name} records_removed={removed}')
    except Exception:
        traceback.print_exc()
        print(f'dns cleanup FAILED site={name}: records tagged hera:{name} may remain in Cloudflare')
    for suffix in ('json', 'ini', 'key'):
        unlink(cfdns.CONFIG / f'{name}.{suffix}')


def filesystem(site):
    name = site['linux_user']
    remove_tree(BASE / 'php' / name)
    unlink(TMPFILES / f'hera-{name}.conf')
    remove_tree(RUN / name)
    remove_tree(ETC / 'tls' / name)
    remove_tree(LETSENCRYPT / 'live' / name)
    remove_tree(LETSENCRYPT / 'archive' / name)
    unlink(LETSENCRYPT / 'renewal' / (name + '.conf'))
    unlink(ETC / f'{name}.redirects')
    remove_tree(GIT / name)
    dirprotect.remove(name)
    ipblock.remove(name)
    aliases.remove(name)
    sitelogs.remove(name)


def account(site):
    name = site['linux_user']
    try:
        user = pwd.getpwnam(name)
    except KeyError:
        return
    if user.pw_uid < 1000 or user.pw_dir != str(BASE / 'homes' / name):
        raise RuntimeError('Akun Linux tidak sesuai dengan situs.')
    try:
        fsquota.clear_user(name)
    except Exception:
        traceback.print_exc()
    run('pkill', '-KILL', '-u', name, check=False)
    run('crontab', '-u', name, '-r', check=False)
    with account_lock:
        run('userdel', '-r', name)


STEPS = (('runtime', runtime), ('volume', volume), ('state', state_files), ('dns', dns), ('database', database),
         ('filesystem', filesystem), ('account', account))


def purge(site, stop):
    """Remove everything the site owns on this host and return the final snapshot id (None if never installed)."""
    name = site['linux_user']
    if not NAME.fullmatch(name) or site['volume'] != str(SITES / name):
        raise ValueError('Unexpected site identity')
    if siterestore.maintenance(name):
        raise PurgeError('restore sedang berjalan')
    journal = ROOT / (name + '.purge')
    done = journal.exists()
    step = 'berhenti'
    try:
        stop(site)
        if done:
            snapshot = journal.read_text().strip() or None
        else:
            step = 'backup akhir'
            snapshot = final_backup(site)
            siterestore.store(journal, snapshot or '')
        for step, action in STEPS:
            action(site)
        step = 'daemon-reload'
        run('systemctl', 'daemon-reload')
    except Exception as error:
        raise PurgeError(step) from error
    unlink(journal)
    siterestore.sync_dir(ROOT)
    return snapshot
