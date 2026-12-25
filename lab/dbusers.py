"""Additional per-site MariaDB users with read or read/write privileges on the site's own database."""
import re
import subprocess

from database import endpoint
import dbextra

NAME = re.compile(r'hp_panel_[1-9][0-9]{0,11}')
SUFFIX = re.compile(r'[a-z][a-z0-9_]{0,15}')
HASH = re.compile(r'\*[0-9A-F]{40}')
MAX_USERS = 5
WRITE_RIGHT = re.compile(r'\b(?:ALL PRIVILEGES|INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|INDEX|REFERENCES)\b')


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


def rights_for(privilege):
    return 'SELECT' if privilege == 'read' else 'SELECT, INSERT, UPDATE, DELETE'


def grants(user, sock):
    """Parse SHOW GRANTS for this account into schema -> read/write, ignoring USAGE/global rows."""
    found = {}
    for row in query(f"SHOW GRANTS FOR '{user}'@'localhost'", sock):
        match = re.match(r'^GRANT (.+?) ON (?:`([^`]+)`|\*)\.\* TO ', row)
        if not match or not match.group(2):
            continue
        rights, schema = match.group(1).upper(), match.group(2)
        if WRITE_RIGHT.search(rights):
            found[schema] = 'write'
        elif 'SELECT' in rights:
            found[schema] = 'read'
    return found


def privilege(database, user, sock):
    return grants(user, sock).get(database, 'read')


def validate_extra_grants(name, value):
    require(isinstance(value, list) and len(value) <= dbextra.MAX_DATABASES,
            'Hak akses database tambahan tidak valid.')
    available = set(dbextra.load(name))
    out, seen = [], set()
    for item in value:
        require(isinstance(item, dict) and set(item) == {'suffix', 'privilege'},
                'Hak akses database tambahan tidak valid.')
        suffix = item['suffix']
        require(isinstance(suffix, str) and dbextra.SUFFIX.fullmatch(suffix) is not None,
                'Hak akses database tambahan tidak valid.')
        require(suffix in available, 'Database tambahan tidak ditemukan.')
        require(item['privilege'] in ('read', 'write'), 'Hak akses database tambahan tidak valid.')
        require(suffix not in seen, 'Database tambahan untuk pengguna duplikat.')
        seen.add(suffix)
        out.append(dict(suffix=suffix, privilege=item['privilege']))
    return sorted(out, key=lambda item: item['suffix'])


def list_users(site):
    name = database_name(site)
    sock = site.get('dbsock', endpoint)
    extras = dbextra.load(name)
    users = []
    for suffix, _, user in matching(name, sock):
        found = grants(user, sock)
        users.append(dict(
            name=user, suffix=suffix, privilege=found.get(name, 'read'),
            extras=[dict(suffix=extra, privilege=found[dbextra.full_name(name, extra)])
                    for extra in extras if dbextra.full_name(name, extra) in found]))
    return users


def save(site, data):
    name = database_name(site)
    require(isinstance(data, dict) and {'suffix', 'password', 'privilege'} <= set(data)
            <= {'suffix', 'password', 'privilege', 'extras'},
            'Permintaan pengguna database tidak valid.')
    suffix = validate_suffix(data['suffix'])
    require(data['privilege'] in ('read', 'write'), 'Hak akses pengguna database tidak valid.')
    extra_grants = validate_extra_grants(name, data.get('extras', []))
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
    statements.append(f"GRANT {rights_for(data['privilege'])} ON `{name}`.* TO '{user}'@'localhost';\n")
    for item in extra_grants:
        schema = dbextra.full_name(name, item['suffix'])
        statements.append(f"GRANT {rights_for(item['privilege'])} ON `{schema}`.* TO '{user}'@'localhost';\n")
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


def extra_schema_suffix(database, schema):
    prefix = database + '_'
    if not isinstance(schema, str) or not schema.startswith(prefix):
        return None
    suffix = schema[len(prefix):]
    return suffix if dbextra.SUFFIX.fullmatch(suffix) is not None else None


def export_users(database, sock):
    require(isinstance(database, str) and NAME.fullmatch(database) is not None, 'Identitas situs tidak valid.')
    out = []
    for user_suffix, password, user in matching(database, sock, with_hash=True):
        found = grants(user, sock)
        extras = [dict(suffix=extra, privilege=found[database + '_' + extra])
                  for extra in sorted(filter(None, (extra_schema_suffix(database, schema) for schema in found)))]
        out.append(dict(name=user, suffix=user_suffix, password=password,
                        privilege=found.get(database, 'read'), extras=extras))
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
        statements.append(f"GRANT {rights_for(item['privilege'])} ON `{database}`.* TO '{user}'@'localhost';\n")
        for extra in item['extras']:
            suffix = dbextra.validate_suffix(extra['suffix'])
            require(extra['privilege'] in ('read', 'write'), 'Hak akses database tambahan tidak valid.')
            statements.append(f"GRANT {rights_for(extra['privilege'])} ON `{database}_{suffix}`.* "
                              f"TO '{user}'@'localhost';\n")
    query(''.join(statements), target)
    return len(users)


def revoke_schema(database, schema, sock):
    """Remove every additional user's grant on one additional database, returning what was removed."""
    require(isinstance(database, str) and NAME.fullmatch(database) is not None, 'Identitas situs tidak valid.')
    require(extra_schema_suffix(database, schema) is not None, 'Nama database tambahan tidak valid.')
    entries = []
    for _, _, user in matching(database, sock):
        found = grants(user, sock)
        if schema in found:
            entries.append((user, found[schema]))
    if not entries:
        return []
    try:
        query(''.join(f"REVOKE ALL PRIVILEGES ON `{schema}`.* FROM '{user}'@'localhost';\n"
                      for user, _ in entries), sock)
    except Exception:
        try:
            grant_schema(entries, schema, sock)
        except Exception:
            pass
        raise
    return entries


def grant_schema(entries, schema, sock):
    """Re-apply grants previously returned by revoke_schema, for rollback after a failed database delete."""
    match = re.fullmatch(r'(hp_panel_[1-9][0-9]{0,11})_[a-z][a-z0-9_]{0,11}', schema or '')
    require(match is not None and isinstance(entries, list), 'Nama database tambahan tidak valid.')
    database = match.group(1)
    statements = []
    for item in entries:
        require(isinstance(item, (list, tuple)) and len(item) == 2, 'Hak akses pengguna database tidak valid.')
        user, mode = item
        require(isinstance(user, str) and re.fullmatch(re.escape(database) + r'_[a-z][a-z0-9_]{0,15}', user) is not None
                and mode in ('read', 'write'), 'Hak akses pengguna database tidak valid.')
        statements.append(f"GRANT {rights_for(mode)} ON `{schema}`.* TO '{user}'@'localhost';\n")
    if statements:
        query(''.join(statements), sock)
