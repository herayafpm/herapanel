"""Read managed application versions and restore core files from the staged release."""
import os
import re
import stat
import subprocess
from pathlib import Path

ROOT = Path('/srv/hera/sites')
RELEASES = Path('/opt/hera/releases')
ERROR_INFO = 'Permintaan informasi aplikasi tidak valid.'
ERROR_REPAIR = 'Permintaan perbaikan aplikasi tidak valid.'
NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')
WORDPRESS_VERSION = re.compile(r"\$wp_version\s*=\s*'([0-9A-Za-z._-]{1,32})'")
LARAVEL_VERSION = re.compile(r"const\s+VERSION\s*=\s*'([0-9A-Za-z._-]{1,32})'")
MANAGED = {
    'WordPress': dict(
        folder='wordpress',
        marker='wp-config.php',
        expected=('index.php', 'wp-settings.php', 'wp-admin', 'wp-includes', 'wp-includes/version.php'),
        version='wp-includes/version.php',
        pattern=WORDPRESS_VERSION,
        preserve=frozenset(('wp-config.php', 'wp-content')),
    ),
    'Laravel': dict(
        folder='laravel',
        marker='.env',
        expected=('artisan', 'public/index.php', 'vendor/autoload.php', 'bootstrap/app.php'),
        version='vendor/laravel/framework/src/Illuminate/Foundation/Application.php',
        pattern=LARAVEL_VERSION,
        preserve=frozenset(('.env', 'storage')),
    ),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def site_volume(site):
    name = site.get('linux_user') if isinstance(site, dict) else None
    volume = site.get('volume') if isinstance(site, dict) else None
    require(isinstance(name, str) and NAME.fullmatch(name) is not None and volume == str(ROOT / name),
            'Identitas situs tidak valid.')
    path = Path(volume)
    require(path.is_dir() and not path.is_symlink() and path.resolve() == path, 'Volume situs tidak ditemukan.')
    www = path / 'www'
    require(not www.is_symlink() and www.is_dir(), 'Folder aplikasi situs tidak ditemukan.')
    return name, www


def read_small(path, pattern, limit=65536):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            return None
        with os.fdopen(fd, 'r', encoding='utf-8', errors='replace') as source:
            text = source.read(limit + 1)
        if len(text) > limit:
            return None
        match = pattern.search(text)
        return match[1] if match else None
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def exists_real(path):
    return path.exists() and not path.is_symlink()


def info(site):
    app = site.get('app') if isinstance(site, dict) else None
    if app not in MANAGED:
        return dict(app=app, managed=False, installed=False, version=None, release_version=None,
                    update_available=False, missing=[])
    spec = MANAGED[app]
    name = site.get('linux_user')
    require(isinstance(name, str) and NAME.fullmatch(name) is not None, 'Identitas situs tidak valid.')
    volume = Path(site['volume'])
    require(site['volume'] == str(ROOT / name) and volume.is_dir() and not volume.is_symlink()
            and volume.resolve() == volume, 'Volume situs tidak ditemukan.')
    www = volume / 'www'
    installed = exists_real(www) and exists_real(www / spec['marker'])
    version = read_small(www / spec['version'], spec['pattern']) if exists_real(www / spec['version']) else None
    missing = [item for item in spec['expected'] if not exists_real(www / item)]
    release = RELEASES / spec['folder']
    release_version = read_small(release / spec['version'], spec['pattern']) if exists_real(release / spec['version']) else None
    return dict(app=app, managed=True, installed=installed, version=version, release_version=release_version,
                update_available=bool(version and release_version and version != release_version),
                missing=missing if installed else [])


def _copy_entry(source, target, user):
    if os.geteuid() == 0:
        subprocess.run(['runuser', '-u', user, '--', 'cp', '-R', str(source), str(target)],
                       check=True, capture_output=True, timeout=300)
    else:
        subprocess.run(['cp', '-R', str(source), str(target)], check=True, capture_output=True, timeout=300)


def repair(site, backup):
    app = site.get('app') if isinstance(site, dict) else None
    require(app in MANAGED, 'Aplikasi ini tidak memiliki rilis inti terkelola.')
    require(not site.get('staging'), 'Perbaikan aplikasi belum didukung pada situs staging.')
    name, www = site_volume(site)
    spec = MANAGED[app]
    require(exists_real(www / spec['marker']), 'Aplikasi belum terpasang di situs ini.')
    release = RELEASES / spec['folder']
    require(release.is_dir() and not release.is_symlink(), 'Rilis aplikasi bertahap tidak tersedia.')
    entries = sorted(release.iterdir(), key=lambda item: item.name)
    require(entries, 'Rilis aplikasi bertahap kosong.')
    snapshot = backup(site)['snapshot']
    require(isinstance(snapshot, str) and re.fullmatch(r'[0-9a-f]{64}', snapshot) is not None,
            'Backup sebelum perbaikan tidak valid.')
    copied = 0
    try:
        for entry in entries:
            if entry.name in spec['preserve'] or entry.is_symlink():
                continue
            require(entry.is_dir() or entry.is_file(), 'Rilis aplikasi memuat berkas tidak didukung.')
            _copy_entry(entry, www, name)
            copied += 1
    except (OSError, subprocess.SubprocessError):
        raise ValueError('Perbaikan berkas inti gagal. Snapshot sebelum perbaikan tetap tersimpan.') from None
    result = info(site)
    require(result['installed'], 'Aplikasi tidak ditemukan setelah perbaikan.')
    return dict(info=result, snapshot=snapshot, copied=copied)
