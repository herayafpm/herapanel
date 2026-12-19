"""Install fresh lab applications from the staged releases, as each site UID."""
import base64
import pwd
import secrets
import subprocess
import sys
from pathlib import Path
from database import endpoint
from isolation import names

cache = Path('/var/cache/hera-apps')


def install(name, app=None, domain=None, sock=endpoint):
    user = pwd.getpwnam(name)
    site = name.split('_')[-1]
    url = f'http://{site}.hera.test:18787'
    if domain:
        url = f'http://{domain}:18788'
    volume = Path('/srv/hera/sites') / name
    if volume.resolve() != volume or volume.stat().st_uid != user.pw_uid:
        raise ValueError(name)
    dest = volume / 'www'
    if dest.exists():
        raise FileExistsError(dest)
    laravel = app == 'Laravel' if app else site == 'laravel'
    src = cache / ('build/laravel' if laravel else 'wordpress')
    if laravel and not (src / 'vendor/autoload.php').exists():
        raise ValueError('Composer installation incomplete')
    # Copy without inheriting ownership from the staged release.
    if domain:
        src = Path('/opt/hera/releases') / ('laravel' if laravel else 'wordpress')
    subprocess.run(['runuser','-u',name,'--','cp', '-r', src, dest], check=True)
    def execute(*args, **opts):
        subprocess.run(['runuser', '-u', name, '--', *args], cwd=dest, check=True, **opts)
    def config(filename, text):
        execute('sh', '-c', 'umask 077; cat > "$1"', 'write', filename, input=text, text=True)
    if laravel:
        config('.env', f"""APP_NAME=HeraLaravel
APP_ENV=production
APP_DEBUG=false
APP_KEY=base64:{base64.b64encode(secrets.token_bytes(32)).decode()}
APP_URL={url}
DB_CONNECTION=mysql
DB_DATABASE={name}
DB_USERNAME={name}
DB_SOCKET=/run/db/mariadb.sock
SESSION_DRIVER=database
CACHE_STORE=database
QUEUE_CONNECTION=sync
""")
        config('routes/web.php', """<?php
use Illuminate\\Support\\Facades\\Route;
use Illuminate\\Support\\Facades\\DB;
Route::get('/', function () {
    abort_unless(DB::table('users')->count() >= 0, 500);
    return view('welcome');
});
""")
    else:
        keys = 'AUTH_KEY SECURE_AUTH_KEY LOGGED_IN_KEY NONCE_KEY AUTH_SALT SECURE_AUTH_SALT LOGGED_IN_SALT NONCE_SALT'
        salts = '\n'.join(f"define('{key}', '{secrets.token_hex(40)}');" for key in keys.split())
        config('wp-config.php', f"""<?php
define('DB_NAME', '{name}');
define('DB_USER', '{name}');
define('DB_PASSWORD', '');
define('DB_HOST', PHP_SAPI === 'cli' ? 'localhost:{sock}' : 'localhost:/run/db/mariadb.sock');
define('DB_CHARSET', 'utf8mb4');
$heraUrl = '{url}';
if (!empty($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off') {{
    $heraUrl = 'https://' . parse_url($heraUrl, PHP_URL_HOST);
    if (str_ends_with($_SERVER['HTTP_HOST'] ?? '', ':18443')) $heraUrl .= ':18443';
}}
define('WP_HOME', $heraUrl);
define('WP_SITEURL', $heraUrl);
define('DISABLE_WP_CRON', true);
define('WP_HTTP_BLOCK_EXTERNAL', true);
define('DISALLOW_FILE_MODS', true);
{salts}
$table_prefix = 'wp_';
require __DIR__ . '/wp-settings.php';
""")
    grant = name.replace('_', r'\_')
    def sql(action, direction):
        subprocess.run(['mariadb', '--no-defaults', '-S', sock, '-e',
                        f"{action} CREATE, ALTER, INDEX, DROP ON `{grant}`.* {direction} '{name}'@'localhost'"], check=True)
    sql('GRANT', 'TO')
    try:
        if laravel:
            execute('env', 'DB_SOCKET=' + sock, 'php', 'artisan', 'migrate', '--force')
        else:
            execute('php', input="""<?php
define('WP_INSTALLING', true);
$_SERVER['HTTP_HOST'] = 'localhost';
$_SERVER['SERVER_PROTOCOL'] = 'HTTP/1.1';
require 'wp-load.php';
require_once ABSPATH . 'wp-admin/includes/upgrade.php';
add_filter('pre_wp_mail', '__return_true');
wp_install('Hera ' . strtoupper(substr(DB_NAME,-3)), 'labadmin', 'test@example.test',
    false, '', bin2hex(random_bytes(32)));
if (!get_option('blogname')) exit(1);
""", text=True)
    finally:
        sql('REVOKE', 'FROM')


if __name__ == '__main__':
    for name in sys.argv[1:]:
        if name not in names:
            raise ValueError(name)
        install(name)
