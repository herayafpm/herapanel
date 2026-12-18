#!/usr/bin/python3
"""Back up one pilot mailbox or import it into separate recovery folders."""
import argparse
from datetime import date, datetime
import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import subprocess
import tempfile

CONFIG = Path('/etc/hera-mail')
WORK = Path('/var/lib/hera-mail/backup-work')
BACKUPS = Path('/var/backups/hera-mail')


def repository(folder):
    return ('restic', '--no-cache', '-r', remote or folder / 'repo', '-p', folder / 'key')


remote = None
credentials = {}


def output(*args):
    return subprocess.run(args, stdout=subprocess.PIPE, check=True, timeout=600,
                          env=dict(os.environ, GOMAXPROCS='2', **(credentials if args[0] == 'restic' else {}))).stdout


def mailbox(address):
    if not re.fullmatch(r'[a-z0-9]+(?:[._-][a-z0-9]+)*@[a-z0-9.]+', address):
        raise SystemExit('Invalid mailbox')
    configured = {line.split(':', 1)[0] for line in (CONFIG / 'users').read_text().splitlines()}
    if address not in configured:
        raise SystemExit('Unknown mailbox')
    return ('doveadm', '-c', CONFIG / 'dovecot.conf'), BACKUPS / address


def backup(address, dove, folder, stage, account, day=None, job=None):
    if not (folder / 'key').exists() and not (folder / 'repo').exists():
        with (folder / 'key').open('x') as key:
            key.write(secrets.token_hex(32))
    restic = repository(folder)
    if not remote and not (folder / 'repo/config').exists():
        output(*restic, 'init')
    if job:
        if not remote or not re.fullmatch('[0-9a-f]{32}', job):
            raise SystemExit('Invalid S3 job')
        tag = 'job-' + job
        rows = json.loads(output(*restic, 'snapshots', '--json', '--tag', tag))
        for row in rows:
            if address in row['tags'] and tag in row['tags']:
                return row['id']
    source = stage / 'Maildir'
    source.mkdir(mode=0o700)
    os.chown(source, account.pw_uid, account.pw_gid)
    output(*dove, 'backup', '-u', address, 'maildir:' + str(source))
    tags = ['--tag', 'automatic', '--tag', 'day-' + day] if day else []
    if job:
        tags.extend(['--tag', tag])
    result = output(*restic, 'backup', '--json', '--tag', address, *tags, source)
    snapshot = json.loads(result.splitlines()[-1])['snapshot_id']
    saved, = json.loads(output(*restic, 'snapshots', '--json', snapshot))
    return saved['id']


def automatic(address, dove, folder, stage, account, day, keep):
    # Use full IDs: each temporary Maildir has a different path, so grouping
    # by Restic's default host/path would never expire old snapshots.
    restic = repository(folder)
    def history():
        if not remote and not (folder / 'repo/config').exists():
            return []
        rows = json.loads(output(*restic, 'snapshots', '--json', '--tag', address))
        return sorted((s for s in rows if address in s['tags'] and 'automatic' in s['tags']),
                      key=lambda s: datetime.fromisoformat(s['time']), reverse=True)

    rows = history()
    tag = 'day-' + day
    current = next((s['id'] for s in rows if tag in s['tags']), None)
    if not current:
        current = backup(address, dove, folder, stage, account, day)
        rows = history()
    if not rows or rows[0]['id'] != current or tag not in rows[0]['tags']:
        raise SystemExit('Cannot confirm latest automatic snapshot')
    expired = [s['id'] for s in rows[keep:]]
    if expired:
        output(*restic, 'forget', '--prune', *expired)
    print(current)


def restore(address, dove, folder, stage, snapshot):
    if not re.fullmatch(r'[0-9a-f]{64}', snapshot):
        raise SystemExit('Specify the full snapshot ID')
    restic = repository(folder)
    # Resolve against this repository before any object fetch by untrusted ID.
    rows = json.loads(output(*restic, 'snapshots', '--json', '--tag', address))
    saved = next((row for row in rows if row['id'] == snapshot), None)
    if not saved:
        raise SystemExit('Snapshot not found in this mailbox')
    path, = saved['paths']
    if saved['id'] != snapshot or address not in saved['tags'] or not re.fullmatch(str(WORK) + r'/stage-[a-z0-9_]+/Maildir', path):
        raise SystemExit('Snapshot does not belong to this mailbox')
    prefix = 'Restore-' + snapshot[:12]
    names = output(*dove, 'mailbox', 'list', '-u', address).decode().splitlines()
    if any(name == prefix or name.startswith(prefix + '/') for name in names):
        raise SystemExit('Recovery folder already exists')
    target = stage / 'extract'
    target.mkdir(mode=0o700)
    output(*restic, 'restore', snapshot, '--verify', '--target', target)
    source = target / path.lstrip('/')
    if not source.is_dir() or source.is_symlink():
        raise SystemExit('Verified Maildir is missing')
    source.rename(stage / 'Maildir')
    output(*dove, 'import', '-u', address, '-s', 'maildir:' + str(stage/'Maildir'), prefix, 'all')
    print(prefix)


def main():
    if os.geteuid() != 0:
        raise SystemExit('Run as root')
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    actions.add_parser('snapshots').add_argument('address')
    manual = actions.add_parser('backup')
    manual.add_argument('address')
    manual.add_argument('--job')
    auto = actions.add_parser('automatic')
    auto.add_argument('address')
    auto.add_argument('day', type=date.fromisoformat)
    auto.add_argument('keep', type=int, choices=range(1, 91))
    recovery = actions.add_parser('restore')
    recovery.add_argument('address')
    recovery.add_argument('snapshot')
    for action in actions.choices.values():
        action.add_argument('--offsite', action='store_true')
    args = parser.parse_args()
    address = args.address
    dove, folder = mailbox(address)
    os.umask(0o077)
    account = pwd.getpwnam('hera-mail')
    BACKUPS.mkdir(mode=0o700, exist_ok=True)
    folder.mkdir(mode=0o700, exist_ok=True)
    WORK.mkdir(mode=0o710, exist_ok=True)
    os.chown(WORK, 0, account.pw_gid)
    WORK.chmod(0o710)
    with (folder / 'lock').open('ab') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        global remote
        if args.offsite:
            domain = address.split('@')[1]
            config = json.loads((CONFIG / ('offsite-' + domain + '.json')).read_text())
            if not config['enabled']:
                raise SystemExit('S3 disabled')
            folder = folder / 'offsite'
            folder.mkdir(mode=0o700, exist_ok=True)
            credentials.update(AWS_ACCESS_KEY_ID=config['access'], AWS_SECRET_ACCESS_KEY=config['secret'],
                               AWS_DEFAULT_REGION=config['region'])
            remote = f"s3:{config['endpoint']}/{config['bucket']}/hera-mail/{domain}/{address}"
            if args.action in ('backup', 'automatic'):
                if not (folder / 'key').exists():
                    with (folder / 'key').open('x') as key:
                        key.write(secrets.token_hex(32))
                try:
                    output(*repository(folder), 'cat', 'config')
                except subprocess.CalledProcessError:
                    # Restic refuses init over an existing repository.
                    output(*repository(folder), 'init')
        if args.action == 'snapshots':
            items = []
            if remote or (folder / 'repo/config').exists():
                saved = json.loads(output(*repository(folder),
                                          'snapshots', '--json', '--tag', address))
                items = [dict(id=s['id'], time=s['time'], automatic='automatic' in s['tags']) for s in saved if address in s['tags']]
            print(json.dumps(sorted(items, key=lambda s: s['time'], reverse=True)[:100]))
            return
        with tempfile.TemporaryDirectory(prefix='stage-', dir=WORK) as tmp:
            stage = Path(tmp)
            os.chown(stage, 0, account.pw_gid)
            stage.chmod(0o710)
            if args.action == 'backup':
                print(backup(address, dove, folder, stage, account, job=args.job))
            elif args.action == 'automatic':
                automatic(address, dove, folder, stage, account, args.day.isoformat(), args.keep)
            else:
                restore(address, dove, folder, stage, args.snapshot)


if __name__ == '__main__':
    main()
