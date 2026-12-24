"""Root-only monthly bandwidth history built from bounded access-log scans.

Each scan records the highest totals seen for a month, so later log rotation cannot shrink an existing bucket.
It is an estimate from retained logs, not a billing record.
"""
import json
import os
import re
import stat
import tempfile
from pathlib import Path

import sitelogs

ROOT = Path('/var/lib/hera-agent')
NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')
MONTH = re.compile(r'[0-9]{4}-(?:0[1-9]|1[0-2])')
OWNER = 0
MAX_MONTHS = 18
MAX_JSON = 65536
FIELDS = ('requests', 'bytes', 'errors')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_name(name):
    require(isinstance(name, str) and NAME.fullmatch(name) is not None, 'Identitas situs tidak valid.')
    return name


def path_for(name):
    return ROOT / (check_name(name) + '.bandwidth.json')


def validate(months, limit=MAX_MONTHS):
    require(isinstance(months, dict) and len(months) <= limit, 'Data riwayat bandwidth tidak valid.')
    out = {}
    for month, values in months.items():
        require(isinstance(month, str) and MONTH.fullmatch(month) is not None, 'Data riwayat bandwidth tidak valid.')
        require(isinstance(values, dict) and set(values) == set(FIELDS), 'Data riwayat bandwidth tidak valid.')
        clean = {}
        for field in FIELDS:
            value = values[field]
            require(type(value) is int and 0 <= value <= 2**53 - 1, 'Data riwayat bandwidth tidak valid.')
            clean[field] = value
        out[month] = clean
    return out


def load(name):
    path = path_for(name)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return {}
    except OSError:
        raise ValueError('Berkas riwayat bandwidth tidak aman.') from None
    try:
        with os.fdopen(fd, 'r', encoding='utf-8') as source:
            info = os.fstat(source.fileno())
            require(info.st_mode & 0o170000 == 0o100000 and info.st_uid == OWNER and not info.st_mode & 0o077,
                    'Berkas riwayat bandwidth tidak aman.')
            raw = source.read(MAX_JSON + 1)
        require(len(raw) <= MAX_JSON, 'Berkas riwayat bandwidth terlalu besar.')
        value = json.loads(raw)
        require(isinstance(value, dict) and set(value) == {'months'}, 'Berkas riwayat bandwidth tidak valid.')
        return validate(value['months'])
    except (ValueError, json.JSONDecodeError, UnicodeError):
        raise ValueError('Berkas riwayat bandwidth tidak valid.') from None


def write(name, months):
    path = path_for(name)
    months = validate(months, MAX_MONTHS * 4)
    if len(months) > MAX_MONTHS:
        months = {month: months[month] for month in sorted(months)[-MAX_MONTHS:]}
    if not months:
        path.unlink(missing_ok=True)
        return {}
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=ROOT)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump({'months': months}, out, sort_keys=True)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
    return months


def history(name, limit=MAX_MONTHS):
    months = load(name)
    return [dict(month=month, **months[month]) for month in sorted(months)[-limit:]]


def record(name):
    """Merge a fresh access-log monthly scan into the stored history and return chronological buckets."""
    check_name(name)
    scanned, _ = sitelogs.monthly(name)
    stored = load(name)
    for month, values in scanned.items():
        if MONTH.fullmatch(month) is None:
            continue
        previous = stored.get(month, {field: 0 for field in FIELDS})
        stored[month] = {field: max(previous[field], values[field]) for field in FIELDS}
    write(name, stored)
    return history(name)
