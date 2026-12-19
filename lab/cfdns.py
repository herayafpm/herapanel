"""Cloudflare DNS for one site: connect from the panel, list and edit records, clean up on deletion.

Runs as root inside the agent. The API token lives only in /etc/hera/<site>.ini (root, 0600); it is never
returned, logged, or put into an error message. Every record the panel creates carries the comment
`hera:<site>`. Only those records can be changed or deleted from here, so MX, SPF, DKIM, DMARC and anything
else that already existed in the zone stays read-only. Names are limited to the site's own domain and below.
"""
import configparser
import ipaddress
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

from sitefiles import require

API = 'https://api.cloudflare.com/client/v4'
CONFIG = Path('/etc/hera')
OWNER = 0                      # uid that must own credential files (tests run unprivileged)
TYPES = ('A', 'AAAA', 'CNAME', 'TXT', 'MX')
LABEL = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?')
# Record names may have service labels such as _dmarc or _acme-challenge; targets of CNAME and MX may not.
NAME_LABEL = re.compile(r'_?[a-z0-9](?:[a-z0-9_-]{0,61}[a-z0-9])?')
RECORD_ID = re.compile(r'[0-9a-f]{32}')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


# Tests replace this with a fake that has the same .open(request, timeout) shape.
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

ERRORS = {
    400: 'Cloudflare menolak data record.',
    401: 'Token Cloudflare ditolak.',
    403: 'Token Cloudflare tidak punya izin DNS untuk zona ini.',
    404: 'Zona atau record Cloudflare tidak ditemukan.',
    409: 'Cloudflare menolak record yang bertentangan.',
    429: 'Cloudflare membatasi permintaan. Coba lagi nanti.',
}


def tag(site):
    return 'hera:' + site['linux_user']


def call(token, method, route, payload=None):
    """One Cloudflare API call. Failures become short fixed messages; nothing from the reply or the token leaks."""
    req = urllib.request.Request(API + route, method=method,
                                 data=json.dumps(payload).encode() if payload is not None else None,
                                 headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    try:
        with opener.open(req, timeout=20) as reply:
            body = json.load(reply)
    except urllib.error.HTTPError as error:
        raise ValueError(ERRORS.get(error.code, 'Cloudflare tidak dapat dihubungi atau menolak permintaan.')) from None
    except (urllib.error.URLError, OSError, ValueError):
        raise ValueError('Cloudflare tidak dapat dihubungi atau menolak permintaan.') from None
    require(isinstance(body, dict) and body.get('success') is True, 'Cloudflare menolak permintaan.')
    return body


def secure(path):
    st = path.lstat()
    return path.is_file() and not path.is_symlink() and st.st_uid == OWNER and not st.st_mode & 0o077


def token_of(site):
    path = CONFIG / (site['linux_user'] + '.ini')
    require(secure(path), 'Kredensial harus milik root dengan izin 0600.')
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string('[cf]\n' + path.read_text())
    return parser['cf']['dns_cloudflare_api_token']


def write_private(path, text):
    """Atomic write that never follows a symlink and is never readable by anyone else."""
    tmp = path.with_name(path.name + '.tmp')
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as out:
        out.write(text)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, path)


def forbidden_domain(domain):
    return domain.endswith(('.example', '.test', '.localhost', '.invalid')) or '.' not in domain


def setup(site, data, profile):
    """Save the zone, address and token after checking that the token really works for this zone.
    `profile` is public_site.profile (injected to avoid a circular import)."""
    name, domain = site['linux_user'], site['domain']
    zone, token, email = data.get('zone_id'), data.get('token'), data.get('email')
    proxied = data.get('proxied', False)
    require(isinstance(zone, str) and re.fullmatch('[0-9a-f]{32}', zone), 'ID zona Cloudflare harus 32 karakter heksadesimal.')
    require(isinstance(token, str) and re.fullmatch(r'[A-Za-z0-9_-]{20,200}', token), 'Format token Cloudflare tidak valid.')
    require(isinstance(email, str) and re.fullmatch(r'[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}', email), 'Email ACME tidak valid.')
    require(type(proxied) is bool, 'Pilihan proxy tidak valid.')
    require(isinstance(data.get('ipv4'), str), 'Alamat IPv4 tidak valid.')
    try:
        ip = ipaddress.IPv4Address(data.get('ipv4'))
    except ValueError:
        raise ValueError('Alamat IPv4 tidak valid.') from None
    require(ip.is_global and not forbidden_domain(domain), 'Domain atau IP publik tidak cocok.')
    existing = profile(site)
    require(not existing or existing.get('provider') == 'cloudflare',
            'Situs ini memakai penyedia DNS lain. Hapus profilnya di server terlebih dahulu.')
    # The token must be able to read this zone's records. Reading the zone itself is optional for a scoped token.
    call(token, 'GET', f'/zones/{zone}/dns_records?per_page=1')
    try:
        zone_name = call(token, 'GET', f'/zones/{zone}')['result']['name']
    except ValueError:
        zone_name = None
    require(zone_name is None or domain == zone_name or domain.endswith('.' + zone_name),
            'Domain situs tidak berada di zona Cloudflare itu.')
    settings = dict(provider='cloudflare', domain=domain, zone_id=zone, ipv4=str(ip), email=email, proxied=proxied)
    write_private(CONFIG / (name + '.ini'), f'dns_cloudflare_api_token = {token}\n')
    write_private(CONFIG / (name + '.json'), json.dumps(settings))
    return dict(message='Cloudflare terhubung. Token tersimpan di server dan tidak ditampilkan lagi.')


def disconnect(site):
    """Forget the credentials. DNS records stay where they are."""
    for suffix in ('json', 'ini'):
        (CONFIG / (site['linux_user'] + '.' + suffix)).unlink(missing_ok=True)
    return dict(message='Cloudflare diputus. Token dihapus dari server; record DNS tidak diubah.')


def context(site, profile):
    settings = profile(site)
    require(settings and settings['provider'] == 'cloudflare', 'Situs ini belum memakai profil Cloudflare.')
    zone = settings['zone_id']
    require(re.fullmatch('[0-9a-f]{32}', zone), 'ID zona tidak valid.')
    return settings, zone, token_of(site)


def inside(site, name):
    return name == site['domain'] or name.endswith('.' + site['domain'])


def fetch(site, zone, token):
    """Records at the site's domain and below, one page of up to 100."""
    domain = site['domain']
    seen, truncated = {}, False
    for query in (f'name.exact={domain}', f'name.endswith=.{domain}'):
        body = call(token, 'GET', f'/zones/{zone}/dns_records?{query}&per_page=100')
        truncated = truncated or (body.get('result_info') or {}).get('total_pages', 1) > 1
        for r in body['result']:
            if inside(site, r['name']) and r['type'] in ('A', 'AAAA', 'CNAME', 'TXT', 'MX', 'NS', 'SRV', 'CAA'):
                seen[r['id']] = r
    return list(seen.values()), truncated


def view(site, record):
    return dict(id=record['id'], type=record['type'], name=record['name'], content=record['content'],
                ttl=record.get('ttl', 1), proxied=bool(record.get('proxied')), priority=record.get('priority'),
                managed=record.get('comment') == tag(site))


def listing(site, profile):
    settings, zone, token = context(site, profile)
    records, truncated = fetch(site, zone, token)
    records.sort(key=lambda r: (r['name'], r['type'], r['content']))
    return dict(records=[view(site, r) for r in records], truncated=truncated, proxied=settings.get('proxied', False))


def hostname(value, label=LABEL):
    value = value.rstrip('.').lower() if isinstance(value, str) else ''
    return len(value) <= 253 and '.' in value and all(label.fullmatch(p) for p in value.split('.')) and value


def clean(site, data):
    """Validate a record sent by the browser. Returns the fields to send to Cloudflare."""
    kind = data.get('type')
    require(kind in TYPES, 'Jenis record tidak didukung.')
    name = data.get('name')
    name = name.strip().lower().rstrip('.') if isinstance(name, str) else ''
    require(inside(site, name) and hostname(name, NAME_LABEL), 'Nama harus domain situs atau subdomainnya.')
    content, ttl, proxied = data.get('content'), data.get('ttl', 1), data.get('proxied', False)
    require(type(ttl) is int and (ttl == 1 or 60 <= ttl <= 86400), 'TTL harus 1 (otomatis) atau 60–86400.')
    require(type(proxied) is bool, 'Pilihan proxy tidak valid.')
    record = dict(type=kind, name=name, ttl=ttl, comment=tag(site))
    if kind in ('A', 'AAAA'):
        require(isinstance(content, str), 'Alamat IP tidak valid.')
        try:
            ip = ipaddress.ip_address(content)
        except ValueError:
            raise ValueError('Alamat IP tidak valid.') from None
        require(ip.version == (4 if kind == 'A' else 6) and ip.is_global, 'Alamat IP harus publik dan sesuai jenis record.')
        record.update(content=str(ip), proxied=proxied)
    elif kind == 'CNAME':
        target = hostname(content)
        require(target and target != name, 'Tujuan CNAME tidak valid.')
        record.update(content=target, proxied=proxied)
    elif kind == 'MX':
        target, priority = hostname(content), data.get('priority')
        require(target and type(priority) is int and 0 <= priority <= 65535, 'Server atau prioritas MX tidak valid.')
        require(not proxied, 'Record MX tidak boleh diproxy.')
        record.update(content=target, priority=priority, proxied=False)
    else:
        require(isinstance(content, str) and 1 <= len(content) <= 255 and content.isprintable(), 'Isi TXT harus 1–255 karakter yang dapat dicetak.')
        require(not proxied, 'Record TXT tidak boleh diproxy.')
        record.update(content=content, proxied=False)
    return record


def same_value(a, b):
    strip = lambda v: str(v).strip('"').rstrip('.').lower()
    return strip(a['content']) == strip(b['content'])


def conflicts(record, others, ignore=None):
    """A CNAME cannot share a name with anything, and an exact duplicate adds nothing."""
    at = [r for r in others if r['name'] == record['name'] and r['id'] != ignore]
    require(not (record['type'] == 'CNAME' and at), 'Nama itu sudah punya record lain; CNAME tidak boleh berdampingan.')
    require(not any(r['type'] == 'CNAME' for r in at), 'Nama itu sudah berupa CNAME.')
    require(not any(r['type'] == record['type'] and same_value(r, record)
                    and r.get('priority') == record.get('priority') for r in at), 'Record yang sama sudah ada.')


def change(site, data, profile, auth):
    settings, zone, token = context(site, profile)
    action = data.get('action')
    require(action in ('add', 'update', 'delete'), 'Tindakan tidak tersedia.')
    records, truncated = fetch(site, zone, token)
    if action == 'add':
        record = clean(site, data)
        conflicts(record, records)
        auth()
        call(token, 'POST', f'/zones/{zone}/dns_records', record)
        message = 'Record ditambahkan.'
    else:
        rid = data.get('id')
        require(isinstance(rid, str) and RECORD_ID.fullmatch(rid), 'ID record tidak valid.')
        current = next((r for r in records if r['id'] == rid), None)
        # The client only names the record. Whether it may be touched is decided from what Cloudflare says.
        require(current is not None, 'Record tidak ditemukan di bawah domain situs.')
        require(current.get('comment') == tag(site), 'Record ini bukan buatan HeraPanel. Ubah di Cloudflare.')
        if action == 'delete':
            auth()
            call(token, 'DELETE', f'/zones/{zone}/dns_records/{rid}')
            message = 'Record dihapus.'
        else:
            record = clean(site, data)
            conflicts(record, records, ignore=rid)
            auth()
            call(token, 'PATCH', f'/zones/{zone}/dns_records/{rid}', record)
            message = 'Record diubah.'
    return dict(message=message, **listing(site, profile))


def cleanup(site, profile):
    """Delete the records this panel created for the site, then forget the credentials. Returns how many records."""
    try:
        settings, zone, token = context(site, profile)
    except ValueError:
        return 0
    records, _ = fetch(site, zone, token)
    mine = [r for r in records if r.get('comment') == tag(site)]
    for r in mine:
        call(token, 'DELETE', f'/zones/{zone}/dns_records/{r["id"]}')
    disconnect(site)
    return len(mine)
