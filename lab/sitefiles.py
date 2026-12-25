"""Single-use volume worker. Drop all host privileges before touching user paths."""
import base64
import codecs
import ctypes
import errno
import hashlib
import gzip
import lzma
import shutil
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import stat
import struct
import sys
import tarfile
import time
import zipfile
import zlib

LIMIT = 256 * 1024
COPY_LIMIT = 64 * 1024 * 1024
COPY_ENTRY_LIMIT = 2000
COPY_DEPTH_LIMIT = 16
ZIP_LIMIT = 64 * 1024 * 1024
TAR_LIMIT = 64 * 1024 * 1024
GZIP_LIMIT = 64 * 1024 * 1024
USAGE_ENTRY_LIMIT = 10000
USAGE_ROOT_LIMIT = 2000
USAGE_DEPTH_LIMIT = 16
USAGE_SECONDS = 5.0
SEARCH_ENTRY_LIMIT = 10000
SEARCH_RESULT_LIMIT = 200
SEARCH_DEPTH_LIMIT = 16
SEARCH_SECONDS = 5.0


def require(ok, message):
    if not ok:
        raise ValueError(message)


def safe(path, check_links=True, release=False):
    require(isinstance(path,str) and len(path)<=512,'Jalur tidak valid.')
    p = Path('.')
    for part in path.split('/') if path else []:
        require(part not in ('','.','..','lost+found','own','.hera-releases','.hera-trash','.git','.env','wp-config.php')
                and (not part.startswith(('.env.', '.hera-upload-')) or (release and part=='.env.example')) and not any(ord(c)<32 for c in part)
                and len(part)<=180 and '\\' not in part,'Nama dilindungi atau jalur tidak valid.')
        p /= part
        require(not check_links or not p.is_symlink(),'Tautan simbolis ditolak.')
    return p


def read(path):
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
        st = os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_nlink==1,'Hanya berkas biasa.')
        data = f.read(LIMIT+1)
    require(len(data)<=LIMIT,'Ukuran maksimum 256 KiB.')
    return data


def digest(data):
    return hashlib.sha256(data).hexdigest()


def parent_fd(path):
    """Open each directory without following symlinks; caller closes the returned fd."""
    directory = os.open('.', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        return directory
    except Exception:
        os.close(directory)
        raise


def rename_no_replace(source_dir, source, target_dir, target):
    libc = ctypes.CDLL(None, use_errno=True)
    rename = libc.renameat2
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(source_dir, os.fsencode(source), target_dir, os.fsencode(target), 1) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def trash_dir():
    try:
        os.mkdir('.hera-trash', 0o700)
    except FileExistsError:
        pass
    fd = os.open('.hera-trash', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    info = os.fstat(fd)
    if info.st_uid != os.geteuid() or info.st_mode & 0o077:
        os.close(fd)
        raise ValueError('Tempat sampah tidak aman.')
    return fd


def trash_meta(directory, token):
    require(isinstance(token, str) and re.fullmatch('[a-f0-9]{32}', token), 'ID tempat sampah tidak valid.')
    fd = os.open(token + '.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, 'rb') as source:
        info = os.fstat(source.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= 4096, 'Metadata tempat sampah tidak valid.')
        meta = json.loads(source.read(4097))
    require(isinstance(meta, dict) and set(meta) == {'path', 'deleted'} and
            type(meta['deleted']) is int and meta['deleted'] >= 0, 'Metadata tempat sampah tidak valid.')
    path = safe(meta['path'], check_links=False)
    require(path.parts and str(path) == meta['path'], 'Jalur tempat sampah tidak valid.')
    return meta


def trash_file(kind, args):
    directory = trash_dir()
    try:
        if kind == 'trash_list':
            names = os.listdir(directory)
            require(len(names) <= 4000, 'Tempat sampah terlalu besar.')
            entries = []
            for name in names:
                if not re.fullmatch('[a-f0-9]{32}\\.json', name):
                    continue
                token = name[:-5]
                try:
                    meta = trash_meta(directory, token)
                    info = os.stat(token + '.data', dir_fd=directory, follow_symlinks=False)
                    folder = stat.S_ISDIR(info.st_mode)
                    if (stat.S_ISREG(info.st_mode) and info.st_nlink == 1) or folder:
                        empty = False
                        if folder:
                            fd = os.open(token + '.data', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                            try:
                                current = os.fstat(fd)
                                require((current.st_dev, current.st_ino) == (info.st_dev, info.st_ino), 'Folder berubah.')
                                with os.scandir(fd) as children:
                                    empty = next(children, None) is None
                            finally:
                                os.close(fd)
                        entries.append(dict(id=token, path=meta['path'], deleted=meta['deleted'], size=info.st_size, folder=folder, empty=empty))
                except (OSError, ValueError, UnicodeError):
                    continue
            return {'entries': sorted(entries, key=lambda entry: (entry['deleted'], entry['id']), reverse=True)}
        if kind == 'file_trash':
            require(len(os.listdir(directory)) <= 3998, 'Tempat sampah penuh.')
            source = safe(args.get('path'), check_links=False)
            require(source.parts, 'Pilih satu berkas.')
            parent = parent_fd(source)
            try:
                fd = os.open(source.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
                try:
                    info = os.fstat(fd)
                    require((stat.S_ISREG(info.st_mode) and info.st_nlink == 1) or stat.S_ISDIR(info.st_mode),
                            'Hanya berkas biasa atau folder.')
                    token = secrets.token_hex(16)
                    meta_name = token + '.json'
                    meta_fd = os.open(meta_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
                    moved = False
                    try:
                        with os.fdopen(meta_fd, 'w', encoding='utf-8') as meta:
                            json.dump({'path': str(source), 'deleted': int(time.time())}, meta, ensure_ascii=False)
                            meta.flush()
                            os.fsync(meta.fileno())
                        os.fsync(directory)
                        current = os.stat(source.name, dir_fd=parent, follow_symlinks=False)
                        require((current.st_dev, current.st_ino) == (info.st_dev, info.st_ino), 'Berkas sumber berubah.')
                        rename_no_replace(parent, source.name, directory, token + '.data')
                        moved = True
                        os.fsync(parent)
                        os.fsync(directory)
                    finally:
                        if not moved:
                            os.unlink(meta_name, dir_fd=directory)
                    return {}
                finally:
                    os.close(fd)
            finally:
                os.close(parent)
        token = args.get('id')
        meta = trash_meta(directory, token)
        fd = os.open(token + '.data', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        try:
            info = os.fstat(fd)
            require((stat.S_ISREG(info.st_mode) and info.st_nlink == 1) or stat.S_ISDIR(info.st_mode),
                    'Hanya berkas biasa atau folder.')
            current = os.stat(token + '.data', dir_fd=directory, follow_symlinks=False)
            require((current.st_dev, current.st_ino) == (info.st_dev, info.st_ino), 'Berkas sumber berubah.')
            if kind == 'trash_restore':
                target = safe(meta['path'], check_links=False)
                parent = parent_fd(target)
                try:
                    rename_no_replace(directory, token + '.data', parent, target.name)
                    os.fsync(parent)
                    os.fsync(directory)
                finally:
                    os.close(parent)
            else:
                require(kind == 'trash_delete', 'Operasi tidak dikenal.')
                if stat.S_ISDIR(info.st_mode):
                    require(shutil.rmtree.avoids_symlink_attacks, 'Penghapusan folder tidak tersedia pada sistem ini.')
                    shutil.rmtree(token + '.data', dir_fd=directory)
                else:
                    os.unlink(token + '.data', dir_fd=directory)
            os.unlink(token + '.json', dir_fd=directory)
            os.fsync(directory)
            return {}
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def is_ancestor(ancestor, directory):
    """Check the opened destination ancestry, including bind-mounted aliases."""
    cursor = os.dup(directory)
    try:
        for _ in range(1024):
            current = os.fstat(cursor)
            if (current.st_dev, current.st_ino) == (ancestor.st_dev, ancestor.st_ino):
                return True
            parent = os.open('..', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cursor)
            previous = os.fstat(parent)
            if (current.st_dev, current.st_ino) == (previous.st_dev, previous.st_ino):
                os.close(parent)
                return False
            os.close(cursor)
            cursor = parent
        raise ValueError('Jalur tujuan terlalu dalam.')
    finally:
        os.close(cursor)


def directory_names(directory):
    names = set()
    with os.scandir(directory) as children:
        for entry in children:
            names.add(entry.name)
            require(len(names) <= COPY_ENTRY_LIMIT, 'Terlalu banyak isi folder untuk disalin.')
    return names


def copy_tree(source, destination, target, device, budget, depth=0):
    require(depth <= COPY_DEPTH_LIMIT, 'Folder terlalu dalam untuk disalin.')
    before = os.fstat(source)
    names = set()
    with os.scandir(source) as children:
        for entry in children:
            names.add(entry.name)
            budget['entries'] += 1
            require(budget['entries'] <= COPY_ENTRY_LIMIT, 'Terlalu banyak isi folder untuk disalin.')
            safe(str(target / entry.name), check_links=False)
            fd = os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=source)
            try:
                info = os.fstat(fd)
                require(info.st_dev == device, 'Salinan lintas filesystem ditolak.')
                current = os.stat(entry.name, dir_fd=source, follow_symlinks=False)
                require((current.st_dev, current.st_ino) == (info.st_dev, info.st_ino), 'Isi folder berubah.')
                if stat.S_ISDIR(info.st_mode):
                    os.mkdir(entry.name, 0o700, dir_fd=destination)
                    child = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=destination)
                    try:
                        copy_tree(fd, child, target / entry.name, device, budget, depth + 1)
                    finally:
                        os.close(child)
                else:
                    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'Folder mengandung tautan atau berkas khusus.')
                    require(info.st_size <= COPY_LIMIT - budget['bytes'], 'Ukuran salinan maksimum 64 MiB.')
                    out = os.open(entry.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=destination)
                    with os.fdopen(out, 'wb') as dest, os.fdopen(os.dup(fd), 'rb') as src:
                        remaining = COPY_LIMIT - budget['bytes'] + 1
                        while remaining:
                            chunk = src.read(min(LIMIT, remaining))
                            if not chunk:
                                break
                            dest.write(chunk)
                            remaining -= len(chunk)
                        copied = COPY_LIMIT - budget['bytes'] + 1 - remaining
                        after = os.fstat(fd)
                        require(remaining > 0 and copied == info.st_size and
                                (after.st_size, after.st_mtime_ns, after.st_ctime_ns) ==
                                (info.st_size, info.st_mtime_ns, info.st_ctime_ns), 'Berkas sumber berubah atau terlalu besar.')
                        budget['bytes'] += copied
                        dest.flush()
                        os.fsync(dest.fileno())
            finally:
                os.close(fd)
    after = os.fstat(source)
    require((after.st_mtime_ns, after.st_ctime_ns) == (before.st_mtime_ns, before.st_ctime_ns) and
            names == directory_names(source), 'Isi folder berubah.')
    os.fsync(destination)
    return names


def copy_folder(source, source_info, source_parent, source_name, target, dst_dir):
    require(shutil.rmtree.avoids_symlink_attacks, 'Penyalinan folder tidak tersedia pada sistem ini.')
    require(not is_ancestor(source_info, dst_dir), 'Tujuan tidak boleh berada di dalam folder sumber.')
    temporary = '.hera-upload-' + secrets.token_hex(16)
    os.mkdir(temporary, 0o700, dir_fd=dst_dir)
    temp_info = os.stat(temporary, dir_fd=dst_dir, follow_symlinks=False)
    try:
        fd = os.open(temporary, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dst_dir)
        try:
            current = os.fstat(fd)
            require((current.st_dev, current.st_ino) == (temp_info.st_dev, temp_info.st_ino), 'Folder sementara berubah.')
            names = copy_tree(source, fd, target, source_info.st_dev, {'entries': 0, 'bytes': 0})
        finally:
            os.close(fd)
        current = os.stat(temporary, dir_fd=dst_dir, follow_symlinks=False)
        after = os.fstat(source)
        original = os.stat(source_name, dir_fd=source_parent, follow_symlinks=False)
        require((current.st_dev, current.st_ino) == (temp_info.st_dev, temp_info.st_ino) and
                (original.st_dev, original.st_ino) == (source_info.st_dev, source_info.st_ino) and
                (after.st_mtime_ns, after.st_ctime_ns) == (source_info.st_mtime_ns, source_info.st_ctime_ns) and
                names == directory_names(source), 'Folder berubah.')
        rename_no_replace(dst_dir, temporary, dst_dir, target.name)
    finally:
        try:
            current = os.stat(temporary, dir_fd=dst_dir, follow_symlinks=False)
            if stat.S_ISDIR(current.st_mode) and (current.st_dev, current.st_ino) == (temp_info.st_dev, temp_info.st_ino):
                shutil.rmtree(temporary, dir_fd=dst_dir)
        except FileNotFoundError:
            pass


def zip_directory_record(path):
    record = zipfile.ZipInfo(path + '/')
    record.create_system = 3
    record.external_attr = ((stat.S_IFDIR | 0o700) << 16) | 0x10
    return record


def zip_regular(archive, fd, name, info, budget):
    require(info.st_size <= ZIP_LIMIT - budget['bytes'], 'Ukuran arsip maksimum 64 MiB.')
    record = zipfile.ZipInfo(name)
    record.create_system = 3
    record.external_attr = (stat.S_IFREG | 0o600) << 16
    record.compress_type = zipfile.ZIP_DEFLATED
    with archive.open(record, 'w') as dest, os.fdopen(os.dup(fd), 'rb') as source:
        remaining = ZIP_LIMIT - budget['bytes'] + 1
        while remaining:
            chunk = source.read(min(LIMIT, remaining))
            if not chunk:
                break
            dest.write(chunk)
            remaining -= len(chunk)
        copied = ZIP_LIMIT - budget['bytes'] + 1 - remaining
        after = os.fstat(fd)
        require(remaining > 0 and copied == info.st_size and
                (after.st_size, after.st_mtime_ns, after.st_ctime_ns) ==
                (info.st_size, info.st_mtime_ns, info.st_ctime_ns), 'Berkas sumber berubah atau terlalu besar.')
        budget['bytes'] += copied


def zip_tree(archive, directory, prefix, device, budget, depth=0):
    require(depth < COPY_DEPTH_LIMIT and len(Path(prefix).parts) <= COPY_DEPTH_LIMIT, 'Folder terlalu dalam untuk diarsipkan.')
    before = os.fstat(directory)
    archive.writestr(zip_directory_record(prefix), b'')
    names = set()
    with os.scandir(directory) as children:
        for entry in children:
            names.add(entry.name)
            budget['entries'] += 1
            require(budget['entries'] < COPY_ENTRY_LIMIT, 'Terlalu banyak isi folder untuk diarsipkan.')
            name = prefix + '/' + entry.name
            safe(name, check_links=False)
            require(len(Path(name).parts) <= COPY_DEPTH_LIMIT, 'Folder terlalu dalam untuk diarsipkan.')
            fd = os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            try:
                info = os.fstat(fd)
                current = os.stat(entry.name, dir_fd=directory, follow_symlinks=False)
                require(info.st_dev == device and (current.st_dev, current.st_ino) == (info.st_dev, info.st_ino), 'Isi folder berubah atau berada di perangkat lain.')
                if stat.S_ISDIR(info.st_mode):
                    zip_tree(archive, fd, name, device, budget, depth + 1)
                else:
                    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'Folder mengandung tautan atau berkas khusus.')
                    zip_regular(archive, fd, name, info, budget)
            finally:
                os.close(fd)
    after = os.fstat(directory)
    require((after.st_mtime_ns, after.st_ctime_ns) == (before.st_mtime_ns, before.st_ctime_ns) and
            names == directory_names(directory), 'Isi folder berubah.')
    return names


TAR_SUFFIXES = ('.tar', '.tar.gz', '.tgz', '.tar.bz2', '.tbz2', '.tar.xz', '.txz')


def is_tar_archive(name):
    return name.lower().endswith(TAR_SUFFIXES)


def tar_write_mode(name):
    lower = name.lower()
    if lower.endswith('.tar'):
        return 'w'
    if lower.endswith(('.tar.gz', '.tgz')):
        return 'w:gz'
    if lower.endswith(('.tar.bz2', '.tbz2')):
        return 'w:bz2'
    if lower.endswith(('.tar.xz', '.txz')):
        return 'w:xz'
    raise ValueError('Tujuan arsip tidak valid.')


def is_gzip_archive(name):
    lower = name.lower()
    return lower.endswith('.gz') and not lower.endswith('.tar.gz')


def create_gzip(args):
    source = safe(args.get('path'), check_links=False)
    target = safe(args.get('target'), check_links=False)
    require(source.parts and target.parts and source != target and is_gzip_archive(target.name),
            'Tujuan arsip tidak valid.')
    parent = parent_fd(source)
    try:
        dst = parent_fd(target)
        try:
            fd = os.open(source.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            try:
                info = os.fstat(fd)
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'GZIP hanya untuk satu berkas biasa.')
                require(info.st_size <= GZIP_LIMIT, 'Ukuran berkas maksimum 64 MiB untuk GZIP.')
                temporary = '.hera-upload-' + secrets.token_hex(16)
                out = os.open(temporary, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dst)
                try:
                    with os.fdopen(out, 'wb') as stream:
                        with gzip.GzipFile(filename='', mode='wb', fileobj=stream, mtime=int(info.st_mtime)) as archive:
                            remaining = info.st_size
                            while remaining > 0:
                                chunk = os.read(fd, min(65536, remaining))
                                require(chunk, 'Berkas sumber berubah atau terlalu besar.')
                                archive.write(chunk)
                                remaining -= len(chunk)
                        after = os.fstat(fd)
                        current = os.stat(source.name, dir_fd=parent, follow_symlinks=False)
                        require((after.st_size, after.st_mtime_ns, after.st_ctime_ns) ==
                                (info.st_size, info.st_mtime_ns, info.st_ctime_ns) and
                                (current.st_dev, current.st_ino) == (info.st_dev, info.st_ino),
                                'Berkas sumber berubah atau terlalu besar.')
                        stream.flush()
                        require(stream.tell() <= GZIP_LIMIT, 'Ukuran arsip maksimum 64 MiB.')
                        os.fsync(stream.fileno())
                    rename_no_replace(dst, temporary, dst, target.name)
                finally:
                    try:
                        os.unlink(temporary, dir_fd=dst)
                    except FileNotFoundError:
                        pass
                return {}
            finally:
                os.close(fd)
        finally:
            os.close(dst)
    finally:
        os.close(parent)


def extract_gzip(args):
    source = safe(args.get('path'), check_links=False)
    target = safe(args.get('target'), check_links=False)
    require(source.parts and target.parts and source != target and is_gzip_archive(source.name),
            'Jalur arsip tidak valid.')
    parent = parent_fd(source)
    try:
        dst = parent_fd(target)
        try:
            fd = os.open(source.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            try:
                info = os.fstat(fd)
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'Hanya berkas biasa.')
                require(info.st_size <= GZIP_LIMIT, 'Ukuran arsip maksimum 64 MiB.')
                temporary = '.hera-upload-' + secrets.token_hex(16)
                try:
                    try:
                        with os.fdopen(os.dup(fd), 'rb') as raw:
                            with gzip.GzipFile(fileobj=raw) as archive:
                                out = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                              0o600, dir_fd=dst)
                                with os.fdopen(out, 'wb') as dest:
                                    copied = 0
                                    while True:
                                        chunk = archive.read(65536)
                                        if not chunk:
                                            break
                                        copied += len(chunk)
                                        require(copied <= GZIP_LIMIT, 'Ukuran ekstraksi maksimum 64 MiB.')
                                        dest.write(chunk)
                                    dest.flush()
                                    os.fsync(dest.fileno())
                    except (gzip.BadGzipFile, EOFError, zlib.error):
                        raise ValueError('Arsip GZIP tidak valid atau tidak didukung.') from None
                    except OSError as error:
                        if error.errno is None:
                            raise ValueError('Arsip GZIP tidak valid atau tidak didukung.') from None
                        raise
                    after = os.fstat(fd)
                    current = os.stat(source.name, dir_fd=parent, follow_symlinks=False)
                    require((after.st_size, after.st_mtime_ns, after.st_ctime_ns) ==
                            (info.st_size, info.st_mtime_ns, info.st_ctime_ns) and
                            (current.st_dev, current.st_ino) == (info.st_dev, info.st_ino),
                            'Arsip sumber berubah saat dibaca.')
                    rename_no_replace(dst, temporary, dst, target.name)
                finally:
                    try:
                        os.unlink(temporary, dir_fd=dst)
                    except FileNotFoundError:
                        pass
                return {}
            finally:
                os.close(fd)
        finally:
            os.close(dst)
    finally:
        os.close(parent)


class BoundedReader:
    def __init__(self, fd, size):
        self.fd = fd
        self.left = size
        self.total = 0

    def read(self, count=-1):
        if self.left <= 0:
            return b''
        if count is None or count < 0 or count > self.left:
            count = self.left
        chunk = os.read(self.fd, min(count, 64 * 1024))
        if not chunk:
            return b''
        self.left -= len(chunk)
        self.total += len(chunk)
        return chunk


def tar_regular(archive, fd, name, info, budget):
    require(info.st_size <= TAR_LIMIT - budget['bytes'], 'Ukuran arsip maksimum 64 MiB.')
    record = tarfile.TarInfo(name)
    record.type = tarfile.REGTYPE
    record.mode = 0o600
    record.size = info.st_size
    record.mtime = int(info.st_mtime)
    source = BoundedReader(fd, info.st_size)
    archive.addfile(record, source)
    after = os.fstat(fd)
    require(source.left == 0 and source.total == info.st_size and
            (after.st_size, after.st_mtime_ns, after.st_ctime_ns) ==
            (info.st_size, info.st_mtime_ns, info.st_ctime_ns), 'Berkas sumber berubah atau terlalu besar.')
    budget['bytes'] += source.total


def tar_tree(archive, directory, prefix, device, budget, depth=0):
    require(depth < COPY_DEPTH_LIMIT and len(Path(prefix).parts) <= COPY_DEPTH_LIMIT, 'Folder terlalu dalam untuk diarsipkan.')
    before = os.fstat(directory)
    record = tarfile.TarInfo(prefix + '/')
    record.type = tarfile.DIRTYPE
    record.mode = 0o700
    record.mtime = int(before.st_mtime)
    archive.addfile(record)
    names = set()
    with os.scandir(directory) as children:
        for entry in children:
            names.add(entry.name)
            budget['entries'] += 1
            require(budget['entries'] < COPY_ENTRY_LIMIT, 'Terlalu banyak isi folder untuk diarsipkan.')
            name = prefix + '/' + entry.name
            safe(name, check_links=False)
            require(len(Path(name).parts) <= COPY_DEPTH_LIMIT, 'Folder terlalu dalam untuk diarsipkan.')
            fd = os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            try:
                info = os.fstat(fd)
                current = os.stat(entry.name, dir_fd=directory, follow_symlinks=False)
                require(info.st_dev == device and (current.st_dev, current.st_ino) == (info.st_dev, info.st_ino), 'Isi folder berubah atau berada di perangkat lain.')
                if stat.S_ISDIR(info.st_mode):
                    tar_tree(archive, fd, name, device, budget, depth + 1)
                else:
                    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'Folder mengandung tautan atau berkas khusus.')
                    tar_regular(archive, fd, name, info, budget)
            finally:
                os.close(fd)
    after = os.fstat(directory)
    require((after.st_mtime_ns, after.st_ctime_ns) == (before.st_mtime_ns, before.st_ctime_ns) and
            names == directory_names(directory), 'Isi folder berubah.')
    return names


def create_tar(args):
    source = safe(args.get('path'), check_links=False)
    target = safe(args.get('target'), check_links=False)
    require(source.parts and target.parts and source != target and is_tar_archive(target.name), 'Tujuan arsip tidak valid.')
    parent = parent_fd(source)
    try:
        dst = parent_fd(target)
        try:
            fd = os.open(source.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            try:
                info = os.fstat(fd)
                require((stat.S_ISREG(info.st_mode) and info.st_nlink == 1) or stat.S_ISDIR(info.st_mode), 'Hanya berkas biasa atau folder.')
                if stat.S_ISDIR(info.st_mode):
                    require(not is_ancestor(info, dst), 'Tujuan tidak boleh berada di dalam folder sumber.')
                temporary = '.hera-upload-' + secrets.token_hex(16)
                out = os.open(temporary, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dst)
                try:
                    with os.fdopen(out, 'w+b') as stream:
                        with tarfile.open(fileobj=stream, mode=tar_write_mode(target.name)) as archive:
                            budget = {'entries': 0, 'bytes': 0}
                            if stat.S_ISDIR(info.st_mode):
                                names = tar_tree(archive, fd, source.name, info.st_dev, budget)
                            else:
                                names = None
                                tar_regular(archive, fd, source.name, info, budget)
                        after = os.fstat(fd)
                        current = os.stat(source.name, dir_fd=parent, follow_symlinks=False)
                        require((current.st_dev, current.st_ino) == (info.st_dev, info.st_ino) and
                                (after.st_size, after.st_mtime_ns, after.st_ctime_ns) ==
                                (info.st_size, info.st_mtime_ns, info.st_ctime_ns) and
                                (names is None or names == directory_names(fd)), 'Sumber arsip berubah.')
                        stream.flush()
                        require(stream.tell() <= TAR_LIMIT, 'Ukuran arsip maksimum 64 MiB.')
                        os.fsync(stream.fileno())
                    rename_no_replace(dst, temporary, dst, target.name)
                finally:
                    try:
                        os.unlink(temporary, dir_fd=dst)
                    except FileNotFoundError:
                        pass
                return {}
            finally:
                os.close(fd)
        finally:
            os.close(dst)
    finally:
        os.close(parent)


def extract_tar(args):
    source = safe(args.get('path'), check_links=False)
    target = safe(args.get('target'), check_links=False)
    require(source.parts and target.parts and source != target and is_tar_archive(source.name), 'Jalur arsip tidak valid.')
    require(shutil.rmtree.avoids_symlink_attacks, 'Ekstraksi tidak tersedia pada sistem ini.')
    parent = parent_fd(source)
    try:
        dst = parent_fd(target)
        try:
            fd = os.open(source.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            try:
                info = os.fstat(fd)
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'Hanya berkas biasa.')
                require(info.st_size <= TAR_LIMIT, 'Ukuran arsip maksimum 64 MiB.')

                def make_dirs(root_fd, parts):
                    current_fd = os.dup(root_fd)
                    try:
                        for part in parts:
                            try:
                                os.mkdir(part, 0o700, dir_fd=current_fd)
                            except FileExistsError:
                                pass
                            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current_fd)
                            os.close(current_fd)
                            current_fd = child
                        return current_fd
                    except Exception:
                        os.close(current_fd)
                        raise

                with os.fdopen(os.dup(fd), 'rb') as stream:
                    temporary = '.hera-upload-' + secrets.token_hex(16)
                    os.mkdir(temporary, 0o700, dir_fd=dst)
                    temp_info = os.stat(temporary, dir_fd=dst, follow_symlinks=False)
                    try:
                        root = os.open(temporary, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dst)
                        try:
                            root_info = os.fstat(root)
                            require((root_info.st_dev, root_info.st_ino) == (temp_info.st_dev, temp_info.st_ino), 'Folder sementara berubah.')
                            seen, files, directories = set(), set(), set()
                            total, count = 0, 0
                            try:
                                with tarfile.open(fileobj=stream, mode='r|*') as archive:
                                    for member in archive:
                                        count += 1
                                        require(count <= COPY_ENTRY_LIMIT, 'Terlalu banyak entri arsip.')
                                        raw = member.name
                                        if raw in ('.', './'):
                                            require(member.isdir(), 'Jalur arsip tidak valid atau berulang.')
                                            continue
                                        while raw.startswith('./'):
                                            raw = raw[2:]
                                        require(raw and '\x00' not in raw and '\\' not in raw, 'Jalur arsip tidak valid atau berulang.')
                                        if member.isdir():
                                            raw = raw.rstrip('/')
                                        require(raw, 'Jalur arsip tidak valid atau berulang.')
                                        relative = safe(raw, check_links=False)
                                        require(relative.parts and len(relative.parts) <= COPY_DEPTH_LIMIT and str(relative) not in seen, 'Jalur arsip tidak valid atau berulang.')
                                        safe(str(target / relative), check_links=False)
                                        seen.add(str(relative))
                                        require(member.type in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE), 'Arsip mengandung tautan atau berkas khusus.')
                                        require(getattr(member, 'sparse', None) is None, 'Arsip mengandung berkas sparse yang tidak didukung.')
                                        if member.isdir():
                                            require(member.size == 0 and str(relative) not in files, 'Jalur berkas dan folder bertabrakan.')
                                            directories.add(str(relative))
                                            cursor = make_dirs(root, relative.parts)
                                            os.close(cursor)
                                        else:
                                            require(str(relative) not in directories and str(relative) not in files, 'Jalur berkas dan folder bertabrakan.')
                                            for index in range(1, len(relative.parts)):
                                                folder = '/'.join(relative.parts[:index])
                                                require(folder not in files, 'Jalur berkas dan folder bertabrakan.')
                                                directories.add(folder)
                                            files.add(str(relative))
                                            require(member.size <= TAR_LIMIT - total, 'Ukuran ekstraksi maksimum 64 MiB.')
                                            total += member.size
                                            cursor = make_dirs(root, relative.parts[:-1])
                                            try:
                                                output = os.open(relative.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=cursor)
                                                with os.fdopen(output, 'wb') as dest:
                                                    content = archive.extractfile(member)
                                                    require(content is not None, 'Arsip mengandung berkas tidak valid.')
                                                    copied = 0
                                                    while True:
                                                        chunk = content.read(min(LIMIT, member.size - copied + 1))
                                                        if not chunk:
                                                            break
                                                        copied += len(chunk)
                                                        require(copied <= member.size, 'Ukuran entri arsip tidak sesuai.')
                                                        dest.write(chunk)
                                                    require(copied == member.size, 'Ukuran entri arsip tidak sesuai.')
                                                    dest.flush()
                                                    os.fsync(dest.fileno())
                                            finally:
                                                os.close(cursor)
                            except (tarfile.TarError, EOFError, gzip.BadGzipFile, lzma.LZMAError, zlib.error):
                                raise ValueError('Arsip TAR tidak valid atau tidak didukung.') from None
                            except OSError as error:
                                if error.errno is None:
                                    raise ValueError('Arsip TAR tidak valid atau tidak didukung.') from None
                                raise
                            require(not files.intersection(directories), 'Jalur berkas dan folder bertabrakan.')
                            os.fsync(root)
                        finally:
                            os.close(root)
                        after = os.fstat(fd)
                        original = os.stat(source.name, dir_fd=parent, follow_symlinks=False)
                        current = os.stat(temporary, dir_fd=dst, follow_symlinks=False)
                        require((original.st_dev, original.st_ino) == (info.st_dev, info.st_ino) and
                                (after.st_size, after.st_mtime_ns, after.st_ctime_ns) ==
                                (info.st_size, info.st_mtime_ns, info.st_ctime_ns) and
                                (current.st_dev, current.st_ino) == (temp_info.st_dev, temp_info.st_ino), 'Arsip atau folder sementara berubah.')
                        rename_no_replace(dst, temporary, dst, target.name)
                    finally:
                        try:
                            current = os.stat(temporary, dir_fd=dst, follow_symlinks=False)
                            if stat.S_ISDIR(current.st_mode) and (current.st_dev, current.st_ino) == (temp_info.st_dev, temp_info.st_ino):
                                shutil.rmtree(temporary, dir_fd=dst)
                        except FileNotFoundError:
                            pass
                return {}
            finally:
                os.close(fd)
        finally:
            os.close(dst)
    finally:
        os.close(parent)


def create_zip(args):
    source = safe(args.get('path'), check_links=False)
    target = safe(args.get('target'), check_links=False)
    require(source.parts and target.parts and source != target and target.name.lower().endswith('.zip'), 'Tujuan arsip tidak valid.')
    parent = parent_fd(source)
    try:
        dst = parent_fd(target)
        try:
            fd = os.open(source.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            try:
                info = os.fstat(fd)
                require((stat.S_ISREG(info.st_mode) and info.st_nlink == 1) or stat.S_ISDIR(info.st_mode), 'Hanya berkas biasa atau folder.')
                if stat.S_ISDIR(info.st_mode):
                    require(not is_ancestor(info, dst), 'Tujuan tidak boleh berada di dalam folder sumber.')
                temporary = '.hera-upload-' + secrets.token_hex(16)
                out = os.open(temporary, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dst)
                try:
                    with os.fdopen(out, 'w+b') as stream:
                        with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED, allowZip64=False) as archive:
                            budget = {'entries': 0, 'bytes': 0}
                            if stat.S_ISDIR(info.st_mode):
                                names = zip_tree(archive, fd, source.name, info.st_dev, budget)
                            else:
                                names = None
                                zip_regular(archive, fd, source.name, info, budget)
                        after = os.fstat(fd)
                        current = os.stat(source.name, dir_fd=parent, follow_symlinks=False)
                        require((current.st_dev, current.st_ino) == (info.st_dev, info.st_ino) and
                                (after.st_size, after.st_mtime_ns, after.st_ctime_ns) ==
                                (info.st_size, info.st_mtime_ns, info.st_ctime_ns) and
                                (names is None or names == directory_names(fd)), 'Sumber arsip berubah.')
                        stream.flush()
                        size = stream.tell()
                        require(size <= ZIP_LIMIT, 'Ukuran arsip maksimum 64 MiB.')
                        check_zip_directory(stream, size)
                        os.fsync(stream.fileno())
                    rename_no_replace(dst, temporary, dst, target.name)
                finally:
                    try:
                        os.unlink(temporary, dir_fd=dst)
                    except FileNotFoundError:
                        pass
                return {}
            finally:
                os.close(fd)
        finally:
            os.close(dst)
    finally:
        os.close(parent)


def check_zip_directory(stream, size):
    """Bound central directory before ZipFile allocates one object per entry."""
    require(22 <= size <= ZIP_LIMIT, 'Ukuran arsip tidak valid.')
    tail_size = min(size, 65557)
    stream.seek(size - tail_size)
    tail = stream.read(tail_size)
    index = tail.rfind(b'PK\x05\x06')
    require(index >= 0 and len(tail) - index >= 22, 'Arsip ZIP tidak valid.')
    _, disk, first, on_disk, total, length, offset, comment = struct.unpack_from('<4s4H2LH', tail, index)
    position = size - tail_size + index
    require(disk == 0 and first == 0 and on_disk == total and total <= COPY_ENTRY_LIMIT and
            total != 0xffff and length != 0xffffffff and offset != 0xffffffff and
            length <= 2 * 1024 * 1024 and offset + length == position and
            position + 22 + comment == size, 'Direktori arsip tidak valid atau terlalu besar.')
    stream.seek(0)
    return total


def checked_zip_entries(archive, expected, target):
    entries = archive.infolist()
    require(len(entries) == expected, 'Jumlah entri arsip tidak sesuai.')
    files, directories, seen = set(), set(), set()
    size = 0
    result = []
    for entry in entries:
        name = entry.filename
        require(entry.orig_filename == name and '\x00' not in name and not entry.flag_bits & 1 and
                entry.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED), 'Isi arsip tidak didukung.')
        offset = 0
        while offset < len(entry.extra):
            require(offset + 4 <= len(entry.extra), 'Metadata arsip tidak valid.')
            tag, length = struct.unpack_from('<HH', entry.extra, offset)
            offset += 4
            require(tag != 1 and offset + length <= len(entry.extra), 'ZIP64 atau metadata arsip tidak didukung.')
            offset += length
        relative = safe(name[:-1] if entry.is_dir() else name, check_links=False)
        require(relative.parts and len(relative.parts) <= COPY_DEPTH_LIMIT and str(relative) not in seen, 'Jalur arsip tidak valid atau berulang.')
        safe(str(target / relative), check_links=False)
        seen.add(str(relative))
        mode = entry.external_attr >> 16
        kind = stat.S_IFMT(mode)
        require(entry.create_system != 3 or kind == 0 or
                (entry.is_dir() and stat.S_ISDIR(mode)) or (not entry.is_dir() and stat.S_ISREG(mode)), 'Arsip mengandung tautan atau berkas khusus.')
        require(not entry.is_dir() or entry.file_size == 0, 'Folder arsip tidak valid.')
        require(entry.file_size <= ZIP_LIMIT and entry.compress_size <= ZIP_LIMIT, 'Ukuran arsip maksimum 64 MiB.')
        size += entry.file_size
        require(size <= ZIP_LIMIT, 'Ukuran ekstraksi maksimum 64 MiB.')
        for i in range(1, len(relative.parts)):
            directories.add('/'.join(relative.parts[:i]))
        (directories if entry.is_dir() else files).add(str(relative))
        result.append((entry, relative))
    require(not files.intersection(directories), 'Jalur berkas dan folder bertabrakan.')
    return result


def extract_zip(args):
    source = safe(args.get('path'), check_links=False)
    target = safe(args.get('target'), check_links=False)
    require(source.parts and target.parts and source != target and source.name.lower().endswith('.zip'), 'Jalur arsip tidak valid.')
    require(shutil.rmtree.avoids_symlink_attacks, 'Ekstraksi tidak tersedia pada sistem ini.')
    parent = parent_fd(source)
    try:
        dst = parent_fd(target)
        try:
            fd = os.open(source.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            try:
                info = os.fstat(fd)
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'Hanya berkas biasa.')
                with os.fdopen(os.dup(fd), 'rb') as stream:
                    expected = check_zip_directory(stream, info.st_size)
                    with zipfile.ZipFile(stream, 'r', allowZip64=False) as archive:
                        entries = checked_zip_entries(archive, expected, target)
                        temporary = '.hera-upload-' + secrets.token_hex(16)
                        os.mkdir(temporary, 0o700, dir_fd=dst)
                        temp_info = os.stat(temporary, dir_fd=dst, follow_symlinks=False)
                        try:
                            root = os.open(temporary, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dst)
                            try:
                                root_info = os.fstat(root)
                                require((root_info.st_dev, root_info.st_ino) == (temp_info.st_dev, temp_info.st_ino), 'Folder sementara berubah.')
                                for item, relative in entries:
                                    cursor = os.dup(root)
                                    try:
                                        pieces = relative.parts if item.is_dir() else relative.parts[:-1]
                                        for part in pieces:
                                            try:
                                                os.mkdir(part, 0o700, dir_fd=cursor)
                                            except FileExistsError:
                                                pass
                                            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cursor)
                                            os.close(cursor)
                                            cursor = child
                                        if not item.is_dir():
                                            output = os.open(relative.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=cursor)
                                            with os.fdopen(output, 'wb') as dest, archive.open(item, 'r') as content:
                                                copied = 0
                                                while True:
                                                    chunk = content.read(min(LIMIT, item.file_size - copied + 1))
                                                    if not chunk:
                                                        break
                                                    copied += len(chunk)
                                                    require(copied <= item.file_size, 'Ukuran entri arsip tidak sesuai.')
                                                    dest.write(chunk)
                                                require(copied == item.file_size, 'Ukuran entri arsip tidak sesuai.')
                                                dest.flush()
                                                os.fsync(dest.fileno())
                                    finally:
                                        os.close(cursor)
                                os.fsync(root)
                            finally:
                                os.close(root)
                            after = os.fstat(fd)
                            original = os.stat(source.name, dir_fd=parent, follow_symlinks=False)
                            current = os.stat(temporary, dir_fd=dst, follow_symlinks=False)
                            require((original.st_dev, original.st_ino) == (info.st_dev, info.st_ino) and
                                    (after.st_size, after.st_mtime_ns, after.st_ctime_ns) ==
                                    (info.st_size, info.st_mtime_ns, info.st_ctime_ns) and
                                    (current.st_dev, current.st_ino) == (temp_info.st_dev, temp_info.st_ino), 'Arsip atau folder sementara berubah.')
                            rename_no_replace(dst, temporary, dst, target.name)
                        finally:
                            try:
                                current = os.stat(temporary, dir_fd=dst, follow_symlinks=False)
                                if stat.S_ISDIR(current.st_mode) and (current.st_dev, current.st_ino) == (temp_info.st_dev, temp_info.st_ino):
                                    shutil.rmtree(temporary, dir_fd=dst)
                            except FileNotFoundError:
                                pass
                return {}
            finally:
                os.close(fd)
        finally:
            os.close(dst)
    finally:
        os.close(parent)


def transfer(kind, args):
    source = safe(args.get('path'), check_links=False)
    target = safe(args.get('target'), check_links=False)
    require(source.parts and target.parts and source != target, 'Jalur tujuan tidak valid.')
    src_dir = parent_fd(source)
    try:
        dst_dir = parent_fd(target)
        try:
            fd = os.open(source.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=src_dir)
            try:
                info = os.fstat(fd)
                require((stat.S_ISREG(info.st_mode) and info.st_nlink == 1) or stat.S_ISDIR(info.st_mode),
                        'Hanya berkas biasa atau folder.')
                if kind == 'file_move':
                    current = os.stat(source.name, dir_fd=src_dir, follow_symlinks=False)
                    require((current.st_dev, current.st_ino) == (info.st_dev, info.st_ino), 'Berkas sumber berubah.')
                    rename_no_replace(src_dir, source.name, dst_dir, target.name)
                    return {}
                if stat.S_ISDIR(info.st_mode):
                    copy_folder(fd, info, src_dir, source.name, target, dst_dir)
                    return {}
                require(info.st_size <= COPY_LIMIT, 'Ukuran salinan maksimum 64 MiB.')
                temporary = '.hera-upload-' + secrets.token_hex(16)
                out = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dst_dir)
                try:
                    with os.fdopen(out, 'wb') as dest, os.fdopen(os.dup(fd), 'rb') as src:
                        remaining = COPY_LIMIT + 1
                        while remaining:
                            chunk = src.read(min(LIMIT, remaining))
                            if not chunk:
                                break
                            dest.write(chunk)
                            remaining -= len(chunk)
                        require(remaining > 0, 'Ukuran salinan maksimum 64 MiB.')
                        after = os.fstat(fd)
                        require(COPY_LIMIT + 1 - remaining == info.st_size and
                                (after.st_size, after.st_mtime_ns, after.st_ctime_ns) ==
                                (info.st_size, info.st_mtime_ns, info.st_ctime_ns),
                                'Berkas sumber berubah selama penyalinan.')
                        dest.flush()
                        os.fsync(dest.fileno())
                    rename_no_replace(dst_dir, temporary, dst_dir, target.name)
                finally:
                    try:
                        os.unlink(temporary, dir_fd=dst_dir)
                    except FileNotFoundError:
                        pass
                return {}
            finally:
                os.close(fd)
        finally:
            os.close(dst_dir)
    finally:
        os.close(src_dir)


def permissions(args):
    path = safe(args.get('path'), check_links=False)
    mode = args.get('mode')
    require(path.parts and isinstance(mode, str), 'Izin tidak valid.')
    parent = parent_fd(path)
    try:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        try:
            info = os.fstat(fd)
            if stat.S_ISDIR(info.st_mode):
                allowed = ('0700', '0750', '0755', '0770', '0775', '1777', '2770', '2775')
            else:
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'Hanya berkas biasa atau folder.')
                allowed = ('0600', '0640', '0644', '0660', '0664', '0700', '0750', '0755', '0770', '0775',
                           '2640', '2644', '2755')
            require(mode in allowed, 'Izin tidak tersedia.')
            os.fchmod(fd, int(mode, 8))
            return {}
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def usage_child(directory, name, relative, device, budget, depth):
    if budget['scanned'] >= USAGE_ENTRY_LIMIT or time.monotonic() >= budget['deadline']:
        budget['truncated'] = True
        return None
    budget['scanned'] += 1
    try:
        name.encode('utf-8')
        safe(str(relative), check_links=False)
        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if info.st_dev != device or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            budget['skipped'] += 1
            return None
        if stat.S_ISDIR(info.st_mode):
            fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            try:
                current = os.fstat(fd)
                require((current.st_dev, current.st_ino) == (info.st_dev, info.st_ino), 'Folder berubah.')
                key = (current.st_dev, current.st_ino)
                if key in budget['seen']:
                    budget['skipped'] += 1
                    return None
                budget['seen'].add(key)
                total = current.st_blocks * 512
                if depth >= USAGE_DEPTH_LIMIT:
                    budget['skipped'] += 1
                    return {'bytes': total, 'folder': True}
                with os.scandir(fd) as children:
                    for entry in children:
                        item = usage_child(fd, entry.name, relative / entry.name, device, budget, depth + 1)
                        if item is not None:
                            total += item['bytes']
                        if budget['truncated']:
                            break
                return {'bytes': total, 'folder': True}
            finally:
                os.close(fd)
        key = (info.st_dev, info.st_ino)
        if key in budget['seen']:
            return {'bytes': 0, 'folder': False}
        budget['seen'].add(key)
        return {'bytes': info.st_blocks * 512, 'folder': False}
    except (OSError, ValueError, UnicodeError):
        budget['skipped'] += 1
        return None


def file_search(args):
    path = safe(args.get('path', ''), check_links=False)
    query = args.get('query')
    hidden = args.get('hidden', True)
    require(isinstance(query, str) and 1 <= len(query) <= 180 and query.strip() and
            '/' not in query and '\\' not in query and not any(ord(c) < 32 for c in query) and
            type(hidden) is bool, 'Pencarian tidak valid.')
    parent = parent_fd(path)
    try:
        fd = os.open(path.name if path.parts else '.', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    finally:
        os.close(parent)
    try:
        root = os.fstat(fd)
        state = {'entries': [], 'scanned': 0, 'skipped': 0, 'truncated': False,
                 'deadline': time.monotonic() + SEARCH_SECONDS, 'seen': {(root.st_dev, root.st_ino)}}
        needle = query.casefold()

        def visit(directory, relative, depth):
            with os.scandir(directory) as children:
                for child in children:
                    if state['scanned'] >= SEARCH_ENTRY_LIMIT or time.monotonic() >= state['deadline']:
                        state['truncated'] = True
                        break
                    state['scanned'] += 1
                    try:
                        name = child.name
                        name.encode('utf-8')
                        item_path = relative / name
                        safe(str(item_path), check_links=False)
                        if not hidden and name.startswith('.'):
                            continue
                        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                        folder = stat.S_ISDIR(info.st_mode)
                        if info.st_dev != root.st_dev or not (folder or stat.S_ISREG(info.st_mode)):
                            state['skipped'] += 1
                            continue
                        if needle in name.casefold():
                            state['entries'].append({'path': str(item_path), 'folder': folder})
                            if len(state['entries']) >= SEARCH_RESULT_LIMIT:
                                state['truncated'] = True
                                break
                        if folder:
                            if depth + 1 >= SEARCH_DEPTH_LIMIT:
                                state['skipped'] += 1
                                continue
                            next_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                            try:
                                actual = os.fstat(next_fd)
                                require((actual.st_dev, actual.st_ino) == (info.st_dev, info.st_ino), 'Folder berubah.')
                                key = (actual.st_dev, actual.st_ino)
                                if key in state['seen']:
                                    state['skipped'] += 1
                                else:
                                    state['seen'].add(key)
                                    visit(next_fd, item_path, depth + 1)
                            finally:
                                os.close(next_fd)
                            if state['truncated']:
                                break
                    except (OSError, ValueError, UnicodeError):
                        state['skipped'] += 1
        visit(fd, path, 0)
        state['entries'].sort(key=lambda item: (item['path'].casefold(), item['path']))
        return {key: state[key] for key in ('entries', 'scanned', 'skipped', 'truncated')}
    finally:
        os.close(fd)


def disk_usage(args):
    path = safe(args.get('path', ''), check_links=False)
    parent = parent_fd(path)
    try:
        fd = os.open(path.name if path.parts else '.', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    finally:
        os.close(parent)
    try:
        root = os.fstat(fd)
        budget = {'scanned': 0, 'skipped': 0, 'truncated': False,
                  'deadline': time.monotonic() + USAGE_SECONDS, 'seen': {(root.st_dev, root.st_ino)}}
        names = []
        with os.scandir(fd) as children:
            for entry in children:
                if len(names) >= USAGE_ROOT_LIMIT or time.monotonic() >= budget['deadline']:
                    budget['truncated'] = True
                    break
                names.append(entry.name)
        rows = []
        for name in sorted(names):
            item = usage_child(fd, name, path / name, root.st_dev, budget, 0)
            if item is not None:
                rows.append({'name': name, **item})
            if budget['truncated']:
                break
        rows.sort(key=lambda item: (-item['bytes'], item['name']))
        return {'entries': rows, 'bytes': sum(item['bytes'] for item in rows),
                'scanned': budget['scanned'], 'skipped': budget['skipped'], 'truncated': budget['truncated']}
    finally:
        os.close(fd)


def extract_release(commit, app, target):
    require(re.fullmatch('[0-9a-f]{40}',commit),'Commit tidak valid.')
    total = 0
    with tarfile.open(fileobj=sys.stdin.buffer,mode='r|*') as archive:
        for i,member in enumerate(archive):
            require(i<20000 and (member.isdir() or member.isfile()),'Arsip Git tidak aman.')
            dest = target / safe(member.name.rstrip('/'),release=True)
            if member.isdir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            total += member.size
            require(total<=256*1024**2,'Rilis melebihi 256 MiB.')
            dest.parent.mkdir(parents=True,exist_ok=True)
            with dest.open('xb') as f:
                shutil.copyfileobj(archive.extractfile(member),f,length=256*1024)
    entry = 'public/index.php' if app=='Laravel' else 'index.php'
    require((target/entry).is_file(),'Entry point aplikasi tidak ditemukan.')
    if app=='WordPress':
        require((target/'wp-settings.php').is_file(),'Sertakan WordPress lengkap.')
        with (target/'wp-config.php').open('xb') as out:
            out.write(read(Path('www/wp-config.php')))
        media=target/'wp-content/uploads'
        require(not media.exists(),'Keluarkan uploads dari Git.')
        media.symlink_to('/data/www/wp-content/uploads')
    if app=='Laravel':
        require((target/'vendor/autoload.php').is_file() and (target/'bootstrap/app.php').is_file(),
                'Sertakan dependensi Laravel hasil build dan bootstrap/app.php.')
        storage=target/'storage'
        if storage.exists():
            require(not any(p.is_file() and p.name not in ('.gitignore','.gitkeep') for p in storage.rglob('*')),'Keluarkan data storage dari Git.')
            shutil.rmtree(storage)
        storage.symlink_to('/data/www/storage')
        (target/'.env').symlink_to('/data/www/.env')
    return {'release':target.name}


def release(commit, app):
    root=Path('.hera-releases')
    require(not root.is_symlink(),'Lokasi rilis tidak valid.')
    root.mkdir(exist_ok=True)
    require(re.fullmatch('[0-9a-f]{40}',commit),'Commit tidak valid.')
    target=root/(commit+'-'+secrets.token_hex(5))
    target.mkdir()
    try:
        return extract_release(commit,app,target)
    except Exception:
        shutil.rmtree(target)
        raise


def upload(kind, args, path):
    token, total = args.get('upload'), args.get('size')
    require(isinstance(token,str) and re.fullmatch('[a-f0-9]{64}',token)
            and type(total)==int and 0<=total<=10*1024**3,'Transfer tidak valid.')
    identity=digest(f'{path}:{token}:{total}'.encode())
    part=path.with_name('.hera-upload-'+identity)
    if kind=='upload_cancel':
        part.unlink(missing_ok=True)
        return {}
    require(not path.exists(),'Nama sudah dipakai.')
    fd=os.open(part,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    with os.fdopen(fd,'r+b',buffering=0) as stream:
        info=os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and info.st_size<=total,'Transfer rusak.')
        offset=info.st_size
        if kind=='upload_chunk':
            require(type(args.get('offset'))==int and args['offset']==offset,'Offset berubah. Pilih kembali berkas untuk melanjutkan.')
            chunk=base64.b64decode(args['content'],validate=True)
            require(0<len(chunk)<=LIMIT and offset+len(chunk)<=total,'Potongan tidak valid.')
            stream.seek(offset)
            try:
                require(stream.write(chunk)==len(chunk),'Penulisan tidak lengkap.')
                os.fsync(fd)
            except Exception:
                stream.truncate(offset)
                raise
            offset+=len(chunk)
        if kind=='upload_finish':
            require(offset==total,'Transfer belum lengkap.')
            os.link(part,path,follow_symlinks=False)
            part.unlink()
    return {'offset':offset}


def files(kind,args):
    if kind == 'file_search':
        return file_search(args)
    if kind == 'disk_usage':
        return disk_usage(args)
    if kind == 'file_zip':
        target = args.get('target')
        if isinstance(target, str) and is_tar_archive(target):
            return create_tar(args)
        if isinstance(target, str) and is_gzip_archive(target):
            return create_gzip(args)
        return create_zip(args)
    if kind == 'file_unzip':
        source = args.get('path')
        if isinstance(source, str) and is_tar_archive(source):
            return extract_tar(args)
        if isinstance(source, str) and is_gzip_archive(source):
            return extract_gzip(args)
        return extract_zip(args)
    if kind == 'file_chmod':
        return permissions(args)
    if kind in ('file_trash', 'trash_list', 'trash_restore', 'trash_delete'):
        return trash_file(kind, args)
    if kind in ('file_copy', 'file_move'):
        return transfer(kind, args)
    path = safe(args.get('path',''))
    if kind=='list':
        entries=[]
        for p in path.iterdir():
            try:
                safe(str(p))
            except ValueError:
                continue
            if p.is_file() or p.is_dir():
                info = p.stat()
                entries.append(dict(name=p.name,folder=p.is_dir(),size=info.st_size,mode=stat.S_IMODE(info.st_mode),modified=int(info.st_mtime * 1000)))
            require(len(entries)<=2000,'Folder terlalu besar.')
        fs=os.statvfs('.')
        return dict(entries=sorted(entries,key=lambda e:(not e['folder'],e['name'])),
                    free=fs.f_bavail*fs.f_frsize)
    require(str(path)!='.','Pilih nama berkas.')
    if kind.startswith('upload_'):
        return upload(kind,args,path)
    if kind=='mkdir':
        path.mkdir()
        return {}
    if kind=='read':
        data=read(path)
        return dict(content=base64.b64encode(data).decode(),version=digest(data))
    require(kind=='write','Operasi tidak dikenal.')
    data=base64.b64decode(args['content'],validate=True)
    require(len(data)<=LIMIT,'Ukuran maksimum 256 KiB.')
    tmp=path.with_name('.tmp-'+secrets.token_hex(16))
    with tmp.open('xb') as f:
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            if args.get('version'):
                require(digest(read(path))==args['version'],'Konflik versi. Salin draf sebelum memuat ulang.')
                tmp.replace(path)
            else:
                os.link(tmp,path,follow_symlinks=False)
        finally:
            tmp.unlink(missing_ok=True)
    return dict(version=digest(data))


def restore_file(relative):
    path=safe(relative)
    require(str(path)!='.','Pilih satu berkas.')
    target=path.with_name(path.name+'.restore-'+secrets.token_hex(4))
    tmp=path.with_name('.hera-upload-'+secrets.token_hex(16))
    try:
        with tmp.open('xb') as dest:
            shutil.copyfileobj(sys.stdin.buffer,dest,length=256*1024)
            dest.flush()
            os.fsync(dest.fileno())
        os.link(tmp,target,follow_symlinks=False)
    finally:
        tmp.unlink(missing_ok=True)
    return {'restored':str(target)}


def download(relative):
    path = safe(relative, check_links=False)
    require(path.parts, 'Pilih satu berkas.')
    directory = os.open('.', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    finally:
        os.close(directory)
    with os.fdopen(fd, 'rb') as source:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'Hanya berkas biasa.')
        out = sys.stdout.buffer
        out.write(f'{info.st_size}\n'.encode())
        out.flush()
        remaining = info.st_size
        while remaining:
            chunk = source.read(min(remaining, LIMIT))
            if not chunk:
                break
            out.write(chunk)
            remaining -= len(chunk)


if __name__=='__main__':
    name,kind=sys.argv[1:]
    user=pwd.getpwnam(name)
    root=Path('/srv/hera/sites')/name
    require(root.is_mount() and root.stat().st_uid==user.pw_uid and user.pw_uid>=1000,'Volume tidak sesuai.')
    # ZIP filenames may use CP437; Python cannot load its codec after chroot.
    codecs.lookup('cp437')
    os.chroot(root)
    os.chdir('/')
    os.setgroups([])
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    os.umask(0o077)
    if kind=='download':
        try:
            download(json.load(sys.stdin)['path'])
        except (OSError, ValueError):
            # The stream may already contain a length and file data.
            sys.exit(1)
        sys.exit(0)
    try:
        if kind=='release':
            result=release(os.environ['COMMIT'],os.environ['HERA_APP'])
        elif kind=='restore_file':
            result=restore_file(os.environ['HERA_PATH'])
        else:
            result=files(kind,json.load(sys.stdin))
    except FileExistsError:
        result={'error': 'Nama tujuan sudah dipakai.' if kind in ('file_copy', 'file_move', 'file_zip', 'file_unzip', 'trash_restore')
                else 'Nama sudah dipakai. Buka berkas dulu untuk mengedit.'}
    except ValueError as exc:
        result={'error':str(exc)}
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, RuntimeError, NotImplementedError, struct.error, zlib.error):
        result={'error':'Arsip ZIP tidak valid atau tidak didukung.'}
    except OSError as exc:
        result={'error':os.strerror(exc.errno)}
    print(json.dumps(result))
