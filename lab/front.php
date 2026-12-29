<?php
/**
 * HeraPanel generic PHP front controller.
 *
 * Every request for a site reaches this helper through PHP-FPM. The helper maps
 * the request URI into the site's document root, serves existing static files,
 * executes existing PHP scripts, or falls back to the configured relative entry
 * script. It never leaves the site's mounted /data volume and never serves
 * source files or dotfiles (except /.well-known/).
 */

function __hera_front_error($code, $message)
{
    http_response_code($code);
    header('Content-Type: text/plain; charset=UTF-8');
    header('X-Content-Type-Options: nosniff');
    echo $message;
    exit;
}

function __hera_front_path($value)
{
    if (!is_string($value) || $value === '' || $value[0] !== '/' || strlen($value) > 300
        || strpos($value, "\0") !== false || strpos($value, '\\') !== false) {
        return null;
    }
    $segments = array();
    foreach (explode('/', ltrim($value, '/')) as $part) {
        if ($part === '') {
            continue;
        }
        if ($part === '.' || $part === '..'
            || !preg_match('/^[A-Za-z0-9._@+-]{1,180}$/', $part)) {
            return null;
        }
        $segments[] = $part;
    }
    return $segments;
}

function __hera_front_inside($real)
{
    return is_string($real) && str_starts_with($real, '/data/');
}

function __hera_front_allowed($real, $root)
{
    if (!__hera_front_inside($real)) {
        return false;
    }
    $bases = array($root);
    if ($root !== '/data/www') {
        $bases[] = '/data/www';
    }
    foreach ($bases as $base) {
        $base = rtrim($base, '/');
        if ($real === $base) {
            return true;
        }
        if (!str_starts_with($real, $base . '/')) {
            continue;
        }
        $relative = substr($real, strlen($base) + 1);
        foreach (explode('/', $relative) as $index => $part) {
            if ($part !== '' && $part[0] === '.' && !($index === 0 && $part === '.well-known')) {
                return false;
            }
        }
        return true;
    }
    return false;
}

function __hera_front_env($name)
{
    if (isset($_SERVER[$name]) && is_string($_SERVER[$name]) && $_SERVER[$name] !== '') {
        return $_SERVER[$name];
    }
    $value = getenv($name);
    return is_string($value) && $value !== '' ? $value : null;
}

function __hera_front_mime($path)
{
    $map = array(
        'css' => 'text/css; charset=UTF-8',
        'js' => 'text/javascript; charset=UTF-8',
        'mjs' => 'text/javascript; charset=UTF-8',
        'json' => 'application/json; charset=UTF-8',
        'map' => 'application/json; charset=UTF-8',
        'html' => 'text/html; charset=UTF-8',
        'htm' => 'text/html; charset=UTF-8',
        'txt' => 'text/plain; charset=UTF-8',
        'csv' => 'text/csv; charset=UTF-8',
        'xml' => 'application/xml; charset=UTF-8',
        'svg' => 'image/svg+xml',
        'png' => 'image/png',
        'jpg' => 'image/jpeg',
        'jpeg' => 'image/jpeg',
        'gif' => 'image/gif',
        'webp' => 'image/webp',
        'avif' => 'image/avif',
        'ico' => 'image/x-icon',
        'woff' => 'font/woff',
        'woff2' => 'font/woff2',
        'ttf' => 'font/ttf',
        'otf' => 'font/otf',
        'eot' => 'application/vnd.ms-fontobject',
        'pdf' => 'application/pdf',
        'zip' => 'application/zip',
        'gz' => 'application/gzip',
        'tar' => 'application/x-tar',
        'mp3' => 'audio/mpeg',
        'mp4' => 'video/mp4',
        'webm' => 'video/webm',
        'ogg' => 'audio/ogg',
        'wav' => 'audio/wav',
        'wasm' => 'application/wasm',
        'md' => 'text/markdown; charset=UTF-8',
    );
    $extension = strtolower(pathinfo($path, PATHINFO_EXTENSION));
    return $map[$extension] ?? 'application/octet-stream';
}

function __hera_front_execute($file, $root, $scriptName)
{
    $_SERVER['SCRIPT_FILENAME'] = $file;
    $_SERVER['SCRIPT_NAME'] = $scriptName;
    $_SERVER['PHP_SELF'] = $scriptName;
    $_SERVER['DOCUMENT_ROOT'] = $root;
    unset($_SERVER['PATH_INFO'], $_SERVER['ORIG_PATH_INFO']);
    putenv('SCRIPT_FILENAME=' . $file);
    chdir(dirname($file));
    return $file;
}

function __hera_front_dispatch()
{
    // Internal agent secrets must never be visible to site code (Nginx also clears them in FastCGI).
    unset($_SERVER['HTTP_X_HERA_RESTORE'], $_SERVER['HTTP_X_HERA_PROBE'],
          $_ENV['HTTP_X_HERA_RESTORE'], $_ENV['HTTP_X_HERA_PROBE']);
    putenv('HTTP_X_HERA_RESTORE');
    putenv('HTTP_X_HERA_PROBE');
    $env = __hera_front_env('HERA_DOCROOT');
    if ($env === null) {
        $env = '/data/www';
    }
    if ($env[0] !== '/' || strpos($env, "\0") !== false || strpos($env, '\\') !== false
        || strpos($env, '..') !== false) {
        __hera_front_error(500, 'Invalid document root');
    }
    $root = realpath($env);
    if (!__hera_front_inside($root) || !is_dir($root)) {
        __hera_front_error(404, 'Not found');
    }

    $fallback = __hera_front_env('HERA_FALLBACK');
    if ($fallback === null) {
        $fallback = 'index.php';
    }
    if ($fallback !== '404') {
        $checked = __hera_front_path('/' . $fallback);
        if ($checked === null || !$checked || !str_ends_with(strtolower(end($checked)), '.php')
            || str_starts_with($fallback, '/')) {
            $fallback = '404';
        }
    }

    $uri = isset($_SERVER['REQUEST_URI']) ? (string) $_SERVER['REQUEST_URI'] : '/';
    $path = explode('?', $uri, 2)[0];
    $segments = __hera_front_path($path);
    if ($segments === null) {
        __hera_front_error(400, 'Bad request');
    }
    foreach ($segments as $index => $segment) {
        if ($segment[0] === '.' && !($index === 0 && $segment === '.well-known')) {
            __hera_front_error(404, 'Not found');
        }
    }
    $relative = implode('/', $segments);
    $candidate = $relative === '' ? $root : $root . '/' . $relative;

    $file = null;
    $scriptName = null;
    if (is_file($candidate)) {
        $real = realpath($candidate);
        if (!__hera_front_allowed($real, $root)) {
            __hera_front_error(404, 'Not found');
        }
        if (!is_readable($real)) {
            __hera_front_error(403, 'Forbidden');
        }
        $lower = strtolower($real);
        if (str_ends_with($lower, '.php')) {
            $file = $real;
            $scriptName = '/' . $relative;
        } elseif (preg_match('/\.(?:php\d*|phtml|phar|inc)$/i', $lower) || str_contains($lower, '.php')) {
            __hera_front_error(404, 'Not found');
        } else {
            $method = $_SERVER['REQUEST_METHOD'] ?? 'GET';
            if ($method !== 'GET' && $method !== 'HEAD') {
                http_response_code(405);
                header('Allow: GET, HEAD');
                exit;
            }
            header('Content-Type: ' . __hera_front_mime($real));
            header('Content-Length: ' . filesize($real));
            header('X-Content-Type-Options: nosniff');
            if ($method === 'GET') {
                $handle = fopen($real, 'rb');
                if ($handle === false || fpassthru($handle) === false) {
                    __hera_front_error(500, 'Read error');
                }
                fclose($handle);
            }
            exit;
        }
    } elseif (is_dir($candidate)) {
        $realDir = realpath($candidate);
        if (!__hera_front_allowed($realDir, $root)) {
            __hera_front_error(404, 'Not found');
        }
        $index = realpath($realDir . '/index.php');
        if (__hera_front_allowed($index, $root) && is_file($index) && is_readable($index)) {
            $file = $index;
            $scriptName = '/' . $relative . ($relative === '' ? '' : '/') . 'index.php';
        }
    }

    if ($file === null) {
        if ($fallback === '404') {
            __hera_front_error(404, 'Not found');
        }
        $fb = realpath($root . '/' . $fallback);
        if (!__hera_front_allowed($fb, $root) || !is_file($fb) || !is_readable($fb)) {
            __hera_front_error(404, 'Not found');
        }
        $file = $fb;
        $scriptName = '/' . $fallback;
    }
    return __hera_front_execute($file, $root, $scriptName);
}

require __hera_front_dispatch();
