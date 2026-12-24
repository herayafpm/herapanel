"""Additional per-site MariaDB users with read or read/write privileges on the site's own database."""
import re
import subprocess

from database import endpoint

NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')
SUFFIX = re.compile(r'[a-z][a-z0-9_]{0,15}')
HASH = re.compile(r'\*[0-9A-F]{40}')
MAX_USERS = 5


def require(ok, message):
    if not ok:
        raise ValueError(message)


def database_name(site):
    name = site.get('linux_user') if isinstance(site, dict) else None
    require(isinstance(name, str) and NAME.fullmatch(name) is not None and site.get('database') == name,
            'Identitas situs tidak valid.')
    return name


def validate_suffix(value):
    require(isinstance(value, str) and SUFFIX.fullmatch(value) is not None,
            'Akhiran pengguna 1–16 huruf kecil, angka atau garis bawah dan diawali huruf.')
    return value


def full_name(database, suffix):
    return database + '_' + suffix


def escaped_password(value, required):
    if value in (None, ''):
        require(not required, 'Kata sandi wajib untuk pengguna database baru.')
        return None
    require(isinstance(value, str) and 12 <= len(value.encode('utf-8')) <= 128
            and all(ord(char) >= 32 and ord(char) != 127 for char in value),
            'Kata sandi pengguna database 12–128 byte tanpa karakter kontrol.')
    return value.replace('\\', '\\\\').replace("'", "\\'")


def query(statement, sock):
    try:
        result = subprocess.run(['mariadb', '--no-defaults', '--socket=' + sock, '-uroot',
                                 '--batch', '--skip-column-names', '--binary-mode=1'],
                                input=statement.encode('utf-8'), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, check=True, timeout=15)
        return result.stdout.decode('utf-8').splitlines()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise ValueError('Pengguna database tidak dapat diperbarui. Periksa layanan MariaDB.') from None


def matching(database, sock, with_hash=False):
    rows = query("SELECT User, Password FROM mysql.user WHERE Host='localhost'"
                 if with_hash else "SELECT User FROM mysql.user WHERE Host='localhost'", sock)
    prefix, found = database + '_', []
    for row in rows:
        values = row.split('\t')
        if with_hash and len(values) != 2:
            continue
        user = values[0]
        if user.startswith(prefix) and SUFFIX.fullmatch(user[len(prefix):]):
            found.append((user[len(prefix):], values[1] if with_hash else None, user))
    return sorted(found)


def privilege(user, sock):
    grants = ' '.join(query(f"SHOW GRANTS FOR '{user}'@'localhost'", sock))
    return 'write' if re.search(r'\b(INSERT|UPDATE|DELETE|CREATE|DROP|ALTER)\b', grants) else 'read'


def list_users(site):
    name = database_name(site)
    sock = site.get('dbsock', endpoint)
    return [dict(name=user, suffix=suffix, privilege=privilege(user, sock))
            for suffix, _, user in matching(name, sock)]


def save(site, data):
    name = database_name(site)
    require(isinstance(data, dict) and set(data) == {'suffix', 'password', 'privilege'},
            'Permintaan pengguna database tidak valid.')
    suffix = validate_suffix(data['suffix'])
    require(data['privilege'] in ('read', 'write'), 'Hak akses pengguna database tidak valid.')
    sock = site.get('dbsock', endpoint)
    existing = matching(name, sock)
    found = any(item[0] == suffix for item in existing)
    require(found or len(existing) < MAX_USERS, 'Maksimal 5 pengguna database per situs.')
    password = escaped_password(data['password'], required=not found)
    user = full_name(name, suffix)
    statements = []
    if not found:
        statements.append(f"CREATE USER '{user}'@'localhost' IDENTIFIED BY '{password}';\n")
    elif password is not None:
        statements.append(f"ALTER USER '{user}'@'localhost' IDENTIFIED BY '{password}';\n")
    statements.append(f"REVOKE ALL PRIVILEGES, GRANT OPTION FROM '{user}'@'localhost';\n")
    grants = 'SELECT' if data['privilege'] == 'read' else 'SELECT, INSERT, UPDATE, DELETE'
    statements.append(f"GRANT {grants} ON `{name}`.* TO '{user}'@'localhost';\n")
    query(''.join(statements), sock)
    return list_users(site)


def delete(site, data):
    name = database_name(site)
    require(isinstance(data, dict) and set(data) == {'suffix'}, 'Permintaan pengguna database tidak valid.')
    suffix = validate_suffix(data['suffix'])
    sock = site.get('dbsock', endpoint)
    require(any(item[0] == suffix for item in matching(name, sock)), 'Pengguna database tidak ditemukan.')
    query(f"DROP USER IF EXISTS '{full_name(name, suffix)}'@'localhost';\n", sock)
    return list_users(site)


def drop_all(database, sock):
    require(isinstance(database, str) and NAME.fullmatch(database) is not None, 'Identitas situs tidak valid.')
    users = matching(database, sock)
    if users:
        query(''.join(f"DROP USER IF EXISTS '{user}'@'localhost';\n" for _, _, user in users), sock)
    return len(users)


def export_users(database, sock):
    require(isinstance(database, str) and NAME.fullmatch(database) is not None, 'Identitas situs tidak valid.')
    out = []
    for suffix, password, user in matching(database, sock, with_hash=True):
        out.append(dict(name=user, suffix=suffix, password=password, privilege=privilege(user, sock)))
    return out


def copy_users(database, source, target):
    """Recreate this site's extra users with their hashes and grants on another instance."""
    require(isinstance(database, str) and NAME.fullmatch(database) is not None, 'Identitas situs tidak valid.')
    if source == target:
        return 0
    drop_all(database, target)
    users = export_users(database, source)
    if not users:
        return 0
    statements = []
    for item in users:
        require(isinstance(item['password'], str) and HASH.fullmatch(item['password']) is not None,
                'Hash pengguna database tidak didukung untuk pemindahan.')
        user = item['name']
        statements.append(f"CREATE USER '{user}'@'localhost' IDENTIFIED BY PASSWORD '{item['password']}';\n")
        grants = 'SELECT' if item['privilege'] == 'read' else 'SELECT, INSERT, UPDATE, DELETE'
        statements.append(f"GRANT {grants} ON `{database}`.* TO '{user}'@'localhost';\n")
    query(''.join(statements), target)
    return len(users)
