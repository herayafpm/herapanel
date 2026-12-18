"""Single-use volume worker. Drop all host privileges before touching user paths."""
import base64
import hashlib
import shutil
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import stat
import sys
import tarfile

LIMIT = 256 * 1024


def require(ok, message):
    if not ok:
        raise ValueError(message)


def safe(path, check_links=True, release=False):
    require(isinstance(path,str) and len(path)<=512,'Jalur tidak valid.')
    p = Path('.')
    for part in path.split('/') if path else []:
        require(part not in ('','.','..','lost+found','own','.hera-releases','.git','.env','wp-config.php')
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
    path = safe(args.get('path',''))
    if kind=='list':
        entries=[]
        for p in path.iterdir():
            try:
                safe(str(p))
            except ValueError:
                continue
            if p.is_file() or p.is_dir():
                entries.append(dict(name=p.name,folder=p.is_dir(),size=p.stat().st_size))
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
        result={'error':'Nama sudah dipakai. Buka berkas dulu untuk mengedit.'}
    except ValueError as exc:
        result={'error':str(exc)}
    except OSError as exc:
        result={'error':os.strerror(exc.errno)}
    print(json.dumps(result))
