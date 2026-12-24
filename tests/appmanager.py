"""Application inventory and core-file repair from staged releases."""
import shutil
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import appmanager


def rejected(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise AssertionError(f'accepted invalid arguments: {args!r}')


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    sites, releases = root / 'sites', root / 'releases'
    appmanager.ROOT = sites
    appmanager.RELEASES = releases
    volume = sites / 'hp_panel_7'
    www = volume / 'www'
    wp_site = {'linux_user': 'hp_panel_7', 'volume': str(volume), 'app': 'WordPress'}
    wp_release = releases / 'wordpress'
    write(wp_release / 'index.php', 'new-index')
    write(wp_release / 'wp-settings.php', 'new-settings')
    write(wp_release / 'wp-admin/admin.php', 'new-admin')
    write(wp_release / 'wp-includes/version.php', "$wp_version = '7.2';\n")
    write(wp_release / 'wp-content/themes/release/style.css', 'release-theme')
    write(wp_release / 'wp-config-sample.php', 'sample')
    write(www / 'wp-config.php', 'custom-config')
    write(www / 'wp-content/themes/site/style.css', 'site-theme')
    write(www / 'wp-settings.php', 'broken-settings')
    write(www / 'wp-includes/version.php', "$wp_version = '7.1';\n")
    info = appmanager.info(wp_site)
    assert info == {'app': 'WordPress', 'managed': True, 'installed': True, 'version': '7.1',
                    'release_version': '7.2', 'update_available': True, 'missing': ['index.php', 'wp-admin']}, info

    copies = []

    def copy_entry(source, target, user):
        copies.append((source.name, user))
        destination = target / source.name
        if source.is_dir():
            shutil.copytree(source, destination, dirs_exist_ok=True)
        else:
            shutil.copy2(source, destination)

    appmanager._copy_entry = copy_entry
    backups = []
    def backup(site):
        backups.append(site['linux_user'])
        return {'snapshot': 'a' * 64}
    repaired = appmanager.repair(wp_site, backup)
    assert backups == ['hp_panel_7'] and repaired['snapshot'] == 'a' * 64
    assert repaired['info']['version'] == '7.2' and repaired['info']['release_version'] == '7.2'
    assert not repaired['info']['update_available'] and repaired['info']['missing'] == []
    assert (www / 'wp-config.php').read_text() == 'custom-config'
    assert (www / 'wp-content/themes/site/style.css').read_text() == 'site-theme'
    assert not (www / 'wp-content/themes/release/style.css').exists()
    assert (www / 'wp-settings.php').read_text() == 'new-settings'
    assert (www / 'wp-admin/admin.php').read_text() == 'new-admin'
    assert 'wp-config.php' not in [name for name, _ in copies] and 'wp-content' not in [name for name, _ in copies]
    assert all(user == 'hp_panel_7' for _, user in copies)
    # A backup failure or invalid snapshot must leave files untouched.
    (www / 'wp-settings.php').write_text('broken-again')
    rejected(appmanager.repair, wp_site, lambda site: (_ for _ in ()).throw(ValueError('backup down')))
    rejected(appmanager.repair, wp_site, lambda site: {'snapshot': 'short'})
    assert (www / 'wp-settings.php').read_text() == 'broken-again'

    laravel_site = {'linux_user': 'hp_panel_8', 'volume': str(sites / 'hp_panel_8'), 'app': 'Laravel'}
    laravel_www = sites / 'hp_panel_8' / 'www'
    laravel_release = releases / 'laravel'
    write(laravel_release / 'artisan', 'new-artisan')
    write(laravel_release / 'public/index.php', 'laravel-entry')
    write(laravel_release / 'bootstrap/app.php', 'bootstrap')
    write(laravel_release / 'vendor/autoload.php', 'autoload')
    write(laravel_release / 'vendor/laravel/framework/src/Illuminate/Foundation/Application.php', "const VERSION = '12.77.0';\n")
    write(laravel_release / '.env', 'release-env')
    write(laravel_release / 'storage/logs/release.log', 'release-log')
    write(laravel_www / '.env', 'site-env')
    write(laravel_www / 'storage/logs/site.log', 'site-log')
    write(laravel_www / 'artisan', 'broken-artisan')
    write(laravel_www / 'vendor/laravel/framework/src/Illuminate/Foundation/Application.php', "const VERSION = '12.0.0';\n")
    laravel = appmanager.repair(laravel_site, backup)
    assert laravel['info']['version'] == '12.77.0' and not laravel['info']['update_available']
    assert (laravel_www / '.env').read_text() == 'site-env'
    assert (laravel_www / 'storage/logs/site.log').read_text() == 'site-log'
    assert not (laravel_www / 'storage/logs/release.log').exists()
    assert (laravel_www / 'artisan').read_text() == 'new-artisan'

    php_site = {'linux_user': 'hp_panel_9', 'volume': str(sites / 'hp_panel_9'), 'app': 'PHP'}
    assert appmanager.info(php_site)['managed'] is False
    rejected(appmanager.repair, php_site, backup)
    rejected(appmanager.repair, dict(laravel_site, staging=True), backup)
    rejected(appmanager.info, dict(laravel_site, volume='/etc'))
    rejected(appmanager.repair, dict(laravel_site, volume='/etc'), backup)
    # A missing marker means the application is not installed; corrupt marker or release still error safely.
    (laravel_www / '.env').unlink()
    assert appmanager.info(laravel_site)['installed'] is False
    rejected(appmanager.repair, laravel_site, backup)
    (laravel_www / '.env').write_text('site-env')
    write(laravel_www / 'public/index.php', 'old')
    shutil.rmtree(releases / 'laravel')
    assert appmanager.info(laravel_site)['release_version'] is None
    rejected(appmanager.repair, laravel_site, backup)
print('appmanager OK')
