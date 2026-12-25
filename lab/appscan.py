"""Read-only, bounded detection of the application framework in a site's www folder.

Detectors are independent functions registered with @detector. Add new frameworks or
languages by registering another detector; scanning never executes site code, follows
symlinks, or returns file contents.
"""
import os
import re
import stat
import time

ROOT = None  # resolved lazily from appmanager.ROOT so tests can redirect both
SITES = None
READ_LIMIT = 131072
ENTRY_LIMIT = 2000
DEPTH_LIMIT = 12
SECONDS = 4.0
EVIDENCE_LIMIT = 8
ERROR_SCAN = 'Permintaan scan aplikasi tidak valid.'
SITE_NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')
SAFE_PART = re.compile(r'[A-Za-z0-9._@+-]{1,180}')
DETECTORS = []


def require(ok, message):
    if not ok:
        raise ValueError(message)


def detector(identifier, label, category, language, priority=100):
    def register(function):
        DETECTORS.append(dict(id=identifier, label=label, category=category, language=language,
                              priority=priority, detect=function))
        return function
    return register


class Scan:
    def __init__(self, www):
        self.www = www
        self.scanned = 0
        self.skipped = 0
        self.truncated = False
        self.deadline = time.monotonic() + SECONDS

    def relative(self, relative):
        require(isinstance(relative, str) and relative and not relative.startswith('/') and '\\' not in relative,
                'Jalur scan tidak valid.')
        parts = relative.split('/')
        require(all(part not in ('', '.', '..') and SAFE_PART.fullmatch(part) for part in parts),
                'Jalur scan tidak valid.')
        return parts

    def _open(self, relative, directory=False):
        try:
            parts = self.relative(relative)
        except ValueError:
            return None
        try:
            fd = os.open(self.www, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            return None
        try:
            for part in parts[:-1]:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = child
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            if directory:
                flags |= os.O_DIRECTORY
            return os.open(parts[-1], flags, dir_fd=fd), fd
        except OSError:
            os.close(fd)
            return None

    def exists(self, relative):
        opened = self._open(relative, directory=False)
        if opened is None:
            # A directory cannot be opened with O_RDONLY|O_NONBLOCK? It can on Linux.
            return False
        fd, parent = opened
        try:
            info = os.fstat(fd)
            return stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)
        finally:
            os.close(fd)
            os.close(parent)

    def read(self, relative):
        opened = self._open(relative, directory=False)
        if opened is None:
            return None
        fd, parent = opened
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > READ_LIMIT:
                return None
            with os.fdopen(fd, 'rb') as source:
                fd = -1
                return source.read(READ_LIMIT + 1)[:READ_LIMIT].decode('utf-8', 'replace')
        except OSError:
            return None
        finally:
            if fd >= 0:
                os.close(fd)
            os.close(parent)

    def version(self, relative, pattern):
        text = self.read(relative)
        if text is None:
            return None
        match = re.search(pattern, text)
        return match[1][:64] if match else None

    def walk(self, relative=''):
        """Count PHP/HTML files safely within bounds. Returns counts and observed paths."""
        found = {'php': 0, 'html': 0, 'entries': 0, 'php_files': [], 'html_files': []}
        try:
            root = os.open(self.www, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            return found

        def visit(directory, prefix, depth):
            if depth >= DEPTH_LIMIT or self.truncated:
                return
            try:
                with os.scandir(directory) as children:
                    for child in children:
                        if self.scanned >= ENTRY_LIMIT or time.monotonic() >= self.deadline:
                            self.truncated = True
                            return
                        self.scanned += 1
                        name = child.name
                        if name in ('.', '..') or not SAFE_PART.fullmatch(name):
                            self.skipped += 1
                            continue
                        info = child.stat(follow_symlinks=False)
                        rel = (prefix + '/' + name).lstrip('/')
                        if stat.S_ISDIR(info.st_mode):
                            try:
                                sub = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                            except OSError:
                                self.skipped += 1
                                continue
                            try:
                                visit(sub, rel, depth + 1)
                            finally:
                                os.close(sub)
                        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                            found['entries'] += 1
                            lower = name.lower()
                            if lower.endswith('.php'):
                                found['php'] += 1
                                if len(found['php_files']) < EVIDENCE_LIMIT:
                                    found['php_files'].append(rel)
                            elif lower.endswith(('.html', '.htm')):
                                found['html'] += 1
                                if len(found['html_files']) < EVIDENCE_LIMIT:
                                    found['html_files'].append(rel)
                        else:
                            self.skipped += 1
            except OSError:
                self.skipped += 1

        try:
            visit(root, relative, 0)
        finally:
            os.close(root)
        return found


def _evidence(paths):
    return [path for path in paths if isinstance(path, str)][:EVIDENCE_LIMIT]


@detector('wordpress', 'WordPress', 'framework', 'php', 10)
def wordpress(scan):
    if not scan.exists('wp-includes/version.php') and not (scan.exists('wp-config.php') and scan.exists('wp-includes')):
        return None
    evidence = ['wp-includes/version.php'] if scan.exists('wp-includes/version.php') else []
    if scan.exists('wp-config.php'):
        evidence.append('wp-config.php')
    return dict(version=scan.version('wp-includes/version.php', r"\$wp_version\s*=\s*'([^']+)'"),
                evidence=_evidence(evidence))


@detector('laravel', 'Laravel', 'framework', 'php', 20)
def laravel(scan):
    if not (scan.exists('artisan') and (scan.exists('bootstrap/app.php')
                                         or scan.exists('vendor/laravel/framework/src/Illuminate/Foundation/Application.php'))):
        return None
    evidence = ['artisan']
    if scan.exists('bootstrap/app.php'):
        evidence.append('bootstrap/app.php')
    version = scan.version('vendor/laravel/framework/src/Illuminate/Foundation/Application.php',
                           r"const\s+VERSION\s*=\s*'([^']+)'")
    if version is None:
        composer = scan.read('composer.json') or ''
        version = (re.search(r'"laravel/framework"\s*:\s*"[^0-9]*([0-9][^"]*)"', composer) or [None, None])[1]
        if version:
            version = version[:64]
            evidence.append('composer.json')
    return dict(version=version, evidence=_evidence(evidence))


@detector('codeigniter', 'CodeIgniter', 'framework', 'php', 30)
def codeigniter(scan):
    if scan.exists('system/core/CodeIgniter.php'):
        evidence = ['system/core/CodeIgniter.php']
        version = scan.version('system/core/CodeIgniter.php', r"CI_VERSION',\s*'([^']+)'")
        return dict(version=version, evidence=evidence)
    if scan.exists('spark') and scan.exists('app/Config/App.php'):
        composer = scan.read('composer.json') or ''
        if 'codeigniter4/framework' in composer:
            match = re.search(r'"codeigniter4/framework"\s*:\s*"[^0-9]*([0-9][^"]*)"', composer)
            return dict(version=match[1][:64] if match else None,
                        evidence=_evidence(['spark', 'app/Config/App.php', 'composer.json']))
    return None


@detector('yii', 'Yii', 'framework', 'php', 40)
def yii(scan):
    marker = next((path for path in ('vendor/yiisoft/yii2/Yii.php', 'framework/Yii.php', 'vendor/yiisoft/yii/Yii.php')
                   if scan.exists(path)), None)
    if marker is None:
        return None
    evidence = [marker]
    version = None
    base = 'vendor/yiisoft/yii2/BaseYii.php'
    if scan.exists(base):
        evidence.append(base)
        version = scan.version(base, r"const\s+VERSION\s*=\s*'([^']+)'")
    return dict(version=version, evidence=_evidence(evidence))


def scan(site):
    """Scan one site and return findings plus bounded scan metadata."""
    name = site.get('linux_user') if isinstance(site, dict) else None
    require(isinstance(name, str) and SITE_NAME.fullmatch(name) is not None, ERROR_SCAN)
    if ROOT is None:
        import appmanager
        base = appmanager.ROOT
    else:
        base = ROOT
    volume = site.get('volume') if isinstance(site, dict) else None
    require(volume == str(base / name), 'Identitas situs tidak valid.')
    root = base / name
    www = root / 'www'
    require(root.is_dir() and not root.is_symlink(), 'Volume situs tidak ditemukan.')
    scanner = Scan(www)
    findings = []
    if www.is_dir() and not www.is_symlink():
        for spec in sorted(DETECTORS, key=lambda item: item['priority']):
            result = spec['detect'](scanner)
            if result is not None:
                findings.append(dict(id=spec['id'], label=spec['label'], category=spec['category'],
                                     language=spec['language'], version=result.get('version'),
                                     evidence=result.get('evidence', [])))
        walked = scanner.walk()
        if not findings:
            if walked['php']:
                findings.append(dict(id='php', label='PHP kustom', category='application', language='php',
                                     version=None, evidence=walked['php_files']))
            elif walked['html']:
                findings.append(dict(id='html', label='HTML statis', category='static', language='html',
                                     version=None, evidence=walked['html_files']))
        if not findings:
            findings.append(dict(id='empty', label='Kosong / tidak terdeteksi', category='empty', language=None,
                                 version=None, evidence=[]))
        entries = walked['entries']
    else:
        findings.append(dict(id='empty', label='Kosong / tidak terdeteksi', category='empty', language=None,
                             version=None, evidence=[]))
        entries = 0
    return dict(findings=findings, scanned=scanner.scanned, skipped=scanner.skipped,
                entries=entries, truncated=scanner.truncated, time=int(time.time()))
