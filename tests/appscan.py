"""Read-only application scanner: detectors, bounded scanning, versions and safety."""
import os
from pathlib import Path
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
import appmanager
import appscan


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    appmanager.ROOT = root
    appscan.ROOT = root
    name = 'hp_panel_7'
    volume = root / name
    site = {'linux_user': name, 'volume': str(volume), 'domain': 'example.test'}
    volume.mkdir()

    def scan():
        return appscan.scan(site)

    result = scan()
    assert result['findings'][0]['id'] == 'empty' and result['entries'] == 0, result

    www = volume / 'www'
    write(www / 'wp-includes/version.php', "$wp_version = '6.8.1';\n")
    write(www / 'wp-config.php', 'SECRET')
    write(www / 'wp-content/themes/demo/style.css', 'body{}')
    result = scan()
    assert result['findings'][0] == {
        'id': 'wordpress', 'label': 'WordPress', 'category': 'framework', 'language': 'php',
        'version': '6.8.1', 'evidence': ['wp-includes/version.php', 'wp-config.php'],
    }, result
    assert result['entries'] == 3 and result['scanned'] >= 3, result

    shutil.rmtree(www)
    write(www / 'artisan', '#!/usr/bin/env php')
    write(www / 'bootstrap/app.php', '<?php')
    write(www / 'vendor/laravel/framework/src/Illuminate/Foundation/Application.php',
          "const VERSION = '11.31.0';\n")
    result = scan()
    assert result['findings'][0]['id'] == 'laravel' and result['findings'][0]['version'] == '11.31.0', result

    shutil.rmtree(www)
    write(www / 'composer.json', '{"require":{"laravel/framework":"^10.0"}}')
    write(www / 'artisan', '')
    write(www / 'bootstrap/app.php', '')
    result = scan()
    assert result['findings'][0]['id'] == 'laravel' and result['findings'][0]['version'] == '10.0', result

    shutil.rmtree(www)
    write(www / 'system/core/CodeIgniter.php', "define('CI_VERSION', '3.1.13');")
    result = scan()
    assert result['findings'][0]['id'] == 'codeigniter' and result['findings'][0]['version'] == '3.1.13', result

    shutil.rmtree(www)
    write(www / 'vendor/yiisoft/yii2/Yii.php', '<?php')
    write(www / 'vendor/yiisoft/yii2/BaseYii.php', "const VERSION = '2.0.51';")
    result = scan()
    assert result['findings'][0]['id'] == 'yii' and result['findings'][0]['version'] == '2.0.51', result

    shutil.rmtree(www)
    write(www / 'index.php', '<?php echo "hi";')
    write(www / 'lib/app.php', '<?php')
    result = scan()
    assert result['findings'] == [{
        'id': 'php', 'label': 'PHP kustom', 'category': 'application', 'language': 'php',
        'version': None, 'evidence': ['index.php', 'lib/app.php'],
    }], result

    shutil.rmtree(www)
    write(www / 'index.html', '<h1>hi</h1>')
    result = scan()
    assert result['findings'][0]['id'] == 'html' and result['findings'][0]['language'] == 'html', result

    # Symlinks and unsafe names are never followed or returned.
    shutil.rmtree(www)
    outside = root / 'outside.php'
    outside.write_text("<?php echo 'outside';")
    write(www / 'ok.php', '<?php')
    (www / 'link.php').symlink_to(outside)
    (www / 'link-dir').symlink_to(root)
    write(www / 'space name.php', '<?php')
    result = scan()
    evidence = result['findings'][0]['evidence']
    assert 'ok.php' in evidence and 'link.php' not in evidence and 'link-dir' not in evidence, result
    assert result['skipped'] >= 2, result
    for bad in ['../x', 'hp_panel_0', None]:
        try:
            appscan.scan(dict(site, linux_user=bad))
        except ValueError:
            pass
        else:
            raise AssertionError(f'accepted site name {bad!r}')
    try:
        appscan.scan(dict(site, volume='/etc'))
    except ValueError:
        pass
    else:
        raise AssertionError('accepted invalid volume')
print('appscan OK')
