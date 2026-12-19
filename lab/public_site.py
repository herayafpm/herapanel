"""Explicit domain allowlist, Cloudflare A records and ACME DNS-01."""
import configparser
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import urllib.request
import urllib.error
import ssl
from sitefiles import require

config = Path('/etc/hera')
tls = Path('/etc/hera/tls')


def certificate(site):
    return tls/site['linux_user']


def profile(site):
    path = config/(site['linux_user']+'.json')
    if not path.exists():
        return {}
    require(path.is_file() and not path.is_symlink() and path.stat().st_uid == 0
            and not path.stat().st_mode & 0o022, 'Profil DNS harus dilindungi oleh root.')
    settings = json.loads(path.read_text())
    provider = settings.setdefault('provider', 'cloudflare')
    domain = site['domain']
    require(settings.get('domain') == domain and provider in ('powerdns','cloudflare','manual'),
            'Domain atau penyedia DNS tidak cocok.')
    ip = ipaddress.IPv4Address(settings['ipv4'])
    require((ip.is_global and not domain.endswith(('.example','.test','.localhost','.invalid')))
            or (provider != 'cloudflare' and domain.endswith(('.test','.example'))),
            'Domain atau IP publik tidak cocok.')
    return settings


def status(site):
    path=certificate(site)/'fullchain.pem'
    settings = profile(site)
    dns = dict(dns=bool(settings),provider=settings.get('provider'),ipv4=settings.get('ipv4'))
    if not path.exists():
        return dict(**dns,tls='Belum aktif')
    meta=ssl._ssl._test_decode_cert(str(path))
    return dict(**dns,tls='Lokal' if meta['issuer']==meta['subject'] else 'ACME',expires=meta['notAfter'])


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def powerdns(site, settings, auth):
    domain = site['domain']+'.'
    zone = settings['zone'].rstrip('.')+'.'
    require(re.fullmatch(r'[a-z0-9-]+(?:\.[a-z0-9-]+)+\.',zone)
            and (domain == zone or domain.endswith('.'+zone)), 'Zona PowerDNS tidak cocok.')
    port = settings.get('port',8081)
    require(type(port) is int and 1024 <= port <= 65535, 'Port PowerDNS tidak valid.')
    key = config/(site['linux_user']+'.key')
    require(not key.is_symlink() and key.is_file() and key.stat().st_uid == 0
            and not key.stat().st_mode & 0o077, 'Kunci PowerDNS harus root 0600.')
    endpoint = f'http://127.0.0.1:{port}/api/v1/servers/localhost/zones/{zone}'
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    headers = {'X-API-Key':key.read_text().strip(),'Content-Type':'application/json'}

    def api(change=None):
        req = urllib.request.Request(endpoint,headers=headers,method='PATCH' if change else 'GET',
                                     data=json.dumps(change).encode() if change else None)
        try:
            with client.open(req,timeout=5) as response:
                if change is None:
                    result = json.load(response)
                    require(result['name']==zone,'Jawaban zona PowerDNS tidak cocok.')
                    return result['rrsets']
        except urllib.error.URLError:
            raise ValueError('PowerDNS tidak tersedia atau akses ditolak. Periksa zona sebelum mencoba lagi.') from None

    def exists():
        records = [r for r in api() if r['name']==domain and r['type'] in ('A','AAAA','CNAME')]
        if not records:
            return False
        require(len(records)==1 and records[0]['type']=='A' and len(records[0]['records'])==1
                and records[0]['records'][0]['content']==settings['ipv4']
                and not records[0]['records'][0]['disabled'], 'Konflik record web. Tidak ditimpa.')
        return True

    if not exists():
        auth()
        api(dict(rrsets=[dict(name=domain,type='A',ttl=300,changetype='REPLACE',
                             records=[dict(content=settings['ipv4'],disabled=False)])]))
    require(exists(),'Record A belum terkonfirmasi di PowerDNS.')
    return dict(message='Record A terverifikasi di API PowerDNS. Delegasi publik belum diperiksa.')


def install(site,source):
    target=certificate(site)
    target.mkdir(parents=True,exist_ok=True)
    for f in ('fullchain.pem','privkey.pem'):
        tmp=target/(f+'.new')
        subprocess.run(['install','-m640','-g','hera-nginx',source/f,tmp],check=True)
        tmp.replace(target/f)


def apply(site,kind,reload,auth):
    name=site['linux_user']
    domain=site['domain']
    settings=profile(site)
    require(settings,'Profil DNS belum dikonfigurasi.')
    ip=str(ipaddress.IPv4Address(settings['ipv4']))
    if settings['provider'] != 'cloudflare':
        require(kind=='dns','HTTPS otomatis memerlukan profil Cloudflare.')
        if settings['provider']=='powerdns':
            return powerdns(site,settings,auth)
        answers = socket.gethostbyname_ex(domain+'.')
        require(answers[0].rstrip('.')==domain and set(answers[2])=={ip},'Record A di resolver host belum cocok.')
        return dict(message='Alamat IPv4 cocok di resolver host. Delegasi belum diperiksa.')
    zone=settings['zone_id']
    require(domain==settings['domain'] and re.fullmatch('[0-9a-f]{32}',zone)
            and ipaddress.ip_address(ip).is_global and not domain.endswith(('.example','.test','.localhost','.invalid')),
            'Domain atau IP publik tidak cocok.')
    creds=config/(name+'.ini')
    require(not creds.stat().st_mode & 0o077 and creds.stat().st_uid==0,'Kredensial harus root 0600.')
    parser=configparser.ConfigParser(interpolation=None)
    parser.read_string('[cf]\n'+creds.read_text())
    token=parser['cf']['dns_cloudflare_api_token']
    def api(method,route,payload=None):
        request=urllib.request.Request('https://api.cloudflare.com/client/v4/zones/'+zone+'/dns_records'+route,
                data=json.dumps(payload).encode() if payload else None,method=method,
                headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
        with urllib.request.build_opener(NoRedirect()).open(request,timeout=20) as r:
            result=json.load(r)
        require(result['success'],'Cloudflare menolak permintaan.')
        return result['result']
    records=api('GET','?name='+domain)
    web=[r for r in records if r['type'] in ('A','AAAA','CNAME')]
    require(all(r['type']=='A' and r['content']==ip and not r['proxied'] for r in web),
            'Record lain sudah ada. Tidak ditimpa.')
    if kind=='dns':
        if not web:
            auth()
            api('POST','',dict(type='A',name=domain,content=ip,ttl=300,proxied=False))
            saved = api('GET','?name='+domain)
            require(any(r['type']=='A' and r['content']==ip and not r['proxied'] for r in saved),
                    'Record A belum terkonfirmasi di Cloudflare.')
        return dict(message='Record A Cloudflare tersimpan. Tunggu propagasi DNS.')
    require(web and ip in socket.gethostbyname_ex(domain)[2],'Record A belum terverifikasi.')
    subprocess.run(['certbot','certonly','--non-interactive','--agree-tos','--email',settings['email'],
                    '--cert-name',name,'--dns-cloudflare','--dns-cloudflare-credentials',creds,
                    '--dns-cloudflare-propagation-seconds','60','-d',domain,'--keep-until-expiring'],
                   check=True,timeout=360)
    install(site,Path('/etc/letsencrypt/live')/name)
    reload(site)
    return dict(message='Sertifikat ACME terpasang pada listener lokal 18443.')


if __name__=='__main__':
    lineage=Path(os.environ['RENEWED_LINEAGE'])
    if lineage.parent==Path('/etc/letsencrypt/live') and re.fullmatch('hp_panel_[0-9]+',lineage.name):
        install({'linux_user':lineage.name},lineage)
        subprocess.run(['systemctl','reload','hera-sites'],check=True)
