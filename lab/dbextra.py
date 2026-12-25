"""Additional per-site MariaDB databases, scoped under the site's own name and state file."""
import json
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path

from database import endpoint

ROOT = Path('/var/lib/hera-agent')
NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')
SUFFIX = re.compile(r'[a-z][a-z0-9_]{0,11}')
OWNER = 0
MAX_DATABASES = 5
ERROR_REQUEST = 'Permintaan database tambahan tidak valid.'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_name(name):
    require(isinstance(name, str) and NAME.fullmatch(name) is not None, 'Identitas situs tidak valid.')
    return name


def database_name(site):
    name = site.get('linux_user') if isinstance(site, dict) else None
    require(isinstance(name, str) and NAME.fullmatch(name) is not None and site.get('database') == name,
            'Identitas situs tidak valid.')
    return name


def validate_suffix(value):
    require(isinstance(value, str) and SUFFIX.fullmatch(value) is not None,
            'Akhiran database 1–12 huruf kecil, angka atau garis bawah dan diawali huruf.')
    return value


def full_name(name, suffix):
    return check_name(name) + '_' + validate_suffix(suffix)


def suffix_of(name, schema):
    prefix = check_name(name) + '_'
    require(isinstance(schema, str) and schema.startswith(prefix), 'Nama database tambahan tidak valid.')
    return validate_suffix(schema[len(prefix):])


def path_for(name):
    return ROOT / (check_name(name) + '.databases.json')


def validate_state(value):
    require(isinstance(value, list) and len(value) <= MAX_DATABASES, 'Data database tambahan tidak valid.')
    out = []
    for suffix in value:
        require(isinstance(suffix, str) and SUFFIX.fullmatch(suffix) is not None, 'Data database tambahan tidak valid.')
        out.append(suffix)
    require(len(set(out)) == len(out), 'Data database tambahan tidak valid.')
    return sorted(out)


def load(name):
    path = path_for(name)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return []
    except OSError:
        raise ValueError('Berkas database tambahan tidak aman.') from None
    try:
        with os.fdopen(fd, 'r', encoding='utf-8') as source:
            info = os.fstat(source.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_uid == OWNER and not info.st_mode & 0o077,
                    'Berkas database tambahan tidak aman.')
            raw = source.read(65537)
        require(len(raw) <= 65536, 'Berkas database tambahan terlalu besar.')
        return validate_state(json.loads(raw))
    except (ValueError, json.JSONDecodeError, UnicodeError):
        raise ValueError('Berkas database tambahan tidak valid.') from None


def write_state(name, suffixes):
    path = path_for(name)
    suffixes = validate_state(suffixes)
    if not suffixes:
        path.unlink(missing_ok=True)
        return []
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=ROOT)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump(suffixes, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
    return suffixes


def sql(statement, sock):
    try:
        result = subprocess.run(['mariadb', '--no-defaults', '--socket=' + sock, '-uroot',
                                 '--batch', '--skip-column-names', '--binary-mode=1'],
                                input=statement.encode('utf-8'), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, check=True, timeout=30)
        return result.stdout.decode('utf-8').splitlines()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise ValueError('Database tambahan tidak dapat diperbarui. Periksa layanan MariaDB.') from None


def encoding(schema, sock):
    require(isinstance(schema, str) and re.fullmatch(r'[a-z0-9_]{1,64}', schema) is not None,
            'Nama database tambahan tidak valid.')
    rows = sql(f"SELECT DEFAULT_CHARACTER_SET_NAME, DEFAULT_COLLATION_NAME "
               f"FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='{schema}';", sock)
    require(len(rows) == 1 and len(rows[0].split('\t')) == 2, 'Database tambahan tidak ditemukan.')
    charset, collation = rows[0].split('\t')
    for value in (charset, collation):
        require(re.fullmatch(r'[A-Za-z0-9_]{1,64}', value) is not None, 'Konfigurasi database tambahan tidak valid.')
    return charset, collation


def drop_schema(schema, sock):
    require(isinstance(schema, str) and re.fullmatch(r'[a-z0-9_]{1,64}', schema) is not None,
            'Nama database tambahan tidak valid.')
    sql(f"DROP DATABASE IF EXISTS `{schema}`;\n", sock)


def names(name):
    return [full_name(name, suffix) for suffix in load(name)]


def list_databases(site):
    name = database_name(site)
    return [dict(suffix=suffix, name=full_name(name, suffix)) for suffix in load(name)]


def create(site, data):
    name = database_name(site)
    require(isinstance(data, dict) and set(data) == {'suffix'}, 'Permintaan database tambahan tidak valid.')
    suffix = validate_suffix(data['suffix'])
    suffixes = load(name)
    require(suffix not in suffixes, 'Database tambahan sudah ada.')
    require(len(suffixes) < MAX_DATABASES, 'Maksimal 5 database tambahan per situs.')
    sock = site.get('dbsock', endpoint)
    schema = full_name(name, suffix)
    sql(f"CREATE DATABASE `{schema}` CHARACTER SET utf8mb4;\n"
        f"GRANT ALL PRIVILEGES ON `{schema}`.* TO '{name}'@'localhost';\n", sock)
    try:
        write_state(name, suffixes + [suffix])
    except Exception:
        try:
            sql(f"DROP DATABASE IF EXISTS `{schema}`;\n", sock)
        except Exception:
            pass
        raise
    return list_databases(site)


def delete(site, data):
    name = database_name(site)
    require(isinstance(data, dict) and set(data) == {'suffix'}, 'Permintaan database tambahan tidak valid.')
    suffix = validate_suffix(data['suffix'])
    suffixes = load(name)
    require(suffix in suffixes, 'Database tambahan tidak ditemukan.')
    sock = site.get('dbsock', endpoint)
    schema = full_name(name, suffix)
    remaining = [item for item in suffixes if item != suffix]
    import dbusers
    revoked = []
    try:
        revoked = dbusers.revoke_schema(name, schema, sock)
        write_state(name, remaining)
        sql(f"DROP DATABASE IF EXISTS `{schema}`;\n", sock)
    except Exception:
        try:
            write_state(name, suffixes)
        except Exception:
            pass
        if revoked:
            try:
                dbusers.grant_schema(revoked, schema, sock)
            except Exception:
                pass
        raise
    return list_databases(site)


def drop_all(site, sock):
    name = database_name(site) if isinstance(site, dict) else check_name(site)
    schemas = names(name)
    if schemas:
        sql(''.join(f"DROP DATABASE IF EXISTS `{schema}`;\n" for schema in schemas), sock)
    return len(schemas)


def grant(account, schema, sock):
    account = check_name(account)
    suffix_of(account, schema)
    sql(f"GRANT ALL PRIVILEGES ON `{schema}`.* TO '{account}'@'localhost';\n", sock)


def copy(account, schema, src, dst, work, timeout=1800):
    account = check_name(account)
    suffix_of(account, schema)
    if src == dst:
        raise ValueError('Source and target are the same instance')
    sql(f"DROP DATABASE IF EXISTS `{schema}`;\n", dst)
    sql(f"CREATE DATABASE `{schema}` CHARACTER SET utf8mb4;\n", dst)
    dump = work / (schema + '.sql')
    with dump.open('wb') as out:
        subprocess.run(['mariadb-dump', '--no-defaults', '--socket=' + src, '--single-transaction',
                        '--quick', '--skip-lock-tables', schema], stdout=out, check=True, timeout=timeout)
    with dump.open('rb') as source:
        subprocess.run(['mariadb', '--no-defaults', '--socket=' + dst, '-uroot', '--binary-mode',
                        '--local-infile=0', schema], stdin=source, stdout=subprocess.DEVNULL, check=True, timeout=timeout)
    dump.unlink()
    grant(account, schema, dst)


def present(sock, schema):
    return bool(sql(f"SELECT 1 FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='{schema}';", sock))


def fingerprint(sock, schema):
    """Row count and table checksum for every base table of an extra database."""
    rows = sql(f"""SELECT HEX(TABLE_NAME) FROM information_schema.TABLES
        WHERE TABLE_SCHEMA='{schema}' AND TABLE_TYPE='BASE TABLE' ORDER BY TABLE_NAME;""", sock)
    result = {}
    for row in rows:
        table = bytes.fromhex(row).decode('utf-8')
        quoted = '`' + table.replace('`', '``') + '`'
        full = f'`{schema}`.{quoted}'
        count_rows = sql(f'SELECT COUNT(*) FROM {full};', sock)
        checksum_rows = sql(f'CHECKSUM TABLE {full};', sock)
        require(len(count_rows) == 1 and len(checksum_rows) == 1, 'Pemeriksaan database tambahan gagal.')
        result[table] = (int(count_rows[0]), checksum_rows[0].split('\t')[-1])
    return result
