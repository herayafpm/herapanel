"""Per-site cron jobs rendered into the site account's own crontab.

The panel keeps the editable list root-only and writes only the enabled jobs to cron. Commands run as the
site's Linux account; they are not confined by the PHP runtime sandbox. Every field is checked before it reaches
cron so a saved job can never add extra crontab lines or environment settings.
"""
import json
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path

STATE = Path('/var/lib/hera-agent')
OWNER = 0
MAX_JOBS = 20
NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')
MACROS = ('@hourly', '@daily', '@weekly', '@monthly', '@yearly', '@annually', '@midnight')
FIELDS = ((0, 59, 'menit'), (0, 23, 'jam'), (1, 31, 'tanggal'), (1, 12, 'bulan'), (0, 7, 'hari'))
HEADER = '# Dikelola HeraPanel. Perubahan manual akan ditimpa.\nMAILTO=""\n'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def _field(value, low, high, label):
    require(isinstance(value, str) and 1 <= len(value) <= 64, f'Format {label} tidak valid.')
    for item in value.split(','):
        require(item != '', f'Format {label} tidak valid.')
        base, slash, step = item.partition('/')
        if slash:
            require(re.fullmatch(r'[0-9]{1,3}', step) is not None, f'Langkah {label} tidak valid.')
            step_value = int(step)
            require(1 <= step_value <= high, f'Langkah {label} tidak valid.')
        if base == '*':
            continue
        if '-' in base:
            start, dash, end = base.partition('-')
            require(dash and re.fullmatch(r'[0-9]{1,3}', start) is not None
                    and re.fullmatch(r'[0-9]{1,3}', end) is not None, f'Rentang {label} tidak valid.')
            first, last = int(start), int(end)
            require(low <= first <= last <= high, f'Rentang {label} di luar batas.')
        else:
            require(re.fullmatch(r'[0-9]{1,3}', base) is not None and low <= int(base) <= high,
                    f'Nilai {label} di luar batas.')


def validate_schedule(value):
    require(isinstance(value, str) and len(value) <= 100, 'Jadwal cron tidak valid.')
    schedule = value.strip()
    require(schedule != '' and all(ord(char) == 9 or (ord(char) >= 32 and ord(char) != 127) for char in schedule),
            'Jadwal cron tidak valid.')
    if schedule.startswith('@'):
        require(schedule in MACROS, 'Makro jadwal cron tidak didukung.')
        return schedule
    parts = schedule.split()
    require(len(parts) == 5 and all(part for part in parts), 'Jadwal cron harus berisi 5 kolom.')
    for part, (low, high, label) in zip(parts, FIELDS):
        _field(part, low, high, label)
    return ' '.join(parts)


def validate_command(value):
    require(isinstance(value, str) and 1 <= len(value) <= 500, 'Perintah cron maksimal 500 karakter.')
    command = value.strip()
    require(command != '' and all(32 <= ord(char) != 127 for char in command), 'Perintah cron tidak valid.')
    # An unescaped percent becomes standard input in cron and starts a second command line on some setups.
    require('%' not in command, 'Perintah cron tidak boleh memuat tanda %.')
    return command


def validate(jobs):
    require(isinstance(jobs, list) and len(jobs) <= MAX_JOBS,
            f'Maksimal {MAX_JOBS} pekerjaan cron per situs.')
    out = []
    for item in jobs:
        require(isinstance(item, dict) and set(item) == {'schedule', 'command', 'enabled'},
                'Format pekerjaan cron tidak valid.')
        require(type(item['enabled']) is bool, 'Status pekerjaan cron tidak valid.')
        out.append(dict(schedule=validate_schedule(item['schedule']),
                        command=validate_command(item['command']), enabled=item['enabled']))
    return out


def render(jobs):
    jobs = validate(jobs)
    lines = [job['schedule'] + ' ' + job['command'] for job in jobs if job['enabled']]
    return HEADER + ''.join(line + '\n' for line in lines) if lines else ''


def state_path(name):
    require(isinstance(name, str) and NAME.fullmatch(name), 'Identitas situs tidak valid.')
    return STATE / (name + '.cron')


def load(name):
    path = state_path(name)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return []
    try:
        with os.fdopen(fd, 'r', encoding='utf-8') as source:
            info = os.fstat(source.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_uid == OWNER and not info.st_mode & 0o077,
                    'Berkas cron tidak aman.')
            raw = source.read(65537)
        require(len(raw) <= 65536, 'Berkas cron terlalu besar.')
        return validate(json.loads(raw))
    except (ValueError, json.JSONDecodeError):
        raise ValueError('Berkas cron tidak valid.') from None


def write_state(name, jobs):
    path = state_path(name)
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not jobs:
        path.unlink(missing_ok=True)
    else:
        fd, temporary = tempfile.mkstemp(prefix=name + '.', suffix='.cron.tmp', dir=STATE)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as out:
                json.dump(jobs, out, ensure_ascii=False)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, path)
        except BaseException:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise


def write_crontab(name, jobs, executor=subprocess.run):
    text = render(jobs)
    try:
        if text:
            executor(['crontab', '-u', name, '-'], input=text.encode('utf-8'), check=True,
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        else:
            # Removing a crontab that does not exist is not an error for this operation.
            executor(['crontab', '-u', name, '-r'], check=False, stdout=subprocess.PIPE,
                     stderr=subprocess.PIPE, timeout=15)
    except OSError:
        raise ValueError('Layanan cron tidak tersedia di server.') from None
    except subprocess.SubprocessError:
        raise ValueError('cron menolak jadwal. Periksa kembali isian.') from None


def save(name, jobs, executor=subprocess.run):
    jobs = validate(jobs)
    previous = load(name)
    write_state(name, jobs)
    try:
        write_crontab(name, jobs, executor)
    except Exception:
        write_state(name, previous)
        try:
            write_crontab(name, previous, executor)
        except Exception:
            pass
        raise
    return jobs
