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
import ssl
from sitefiles import require

config = Path('/etc/hera')
tls = Path('/etc/hera/tls')


def certificate(site):
    return tls/site['linux_user']


def status(site):
    path=certificate(site)/'fullchain.pem'
    enabled=(config/(site['linux_user']+'.json')).exists()
    if not path.exists():
        return dict(dns=enabled,tls='Belum aktif')
    meta=ssl._ssl._test_decode_cert(str(path))
    return dict(dns=enabled,tls='Lokal' if meta['issuer']==meta['subject'] else 'ACME',expires=meta['notAfter'])


def install(site,source):
    target=certificate(site)
    target.mkdir(parents=True,exist_ok=True)
    for f in ('fullchain.pem','privkey.pem'):
        tmp=target/(f+'.new')
        subprocess.run(['install','-m640','-g','hera-nginx',source/f,tmp],check=True)
        tmp.replace(target/f)


def apply(site,kind,reload):
    name=site['linux_user']
    domain=site['domain']
    allow=config/(name+'.json')
    require(allow.is_file(),'Domain publik dan kredensial Cloudflare belum dikonfigurasi.')
    settings=json.loads(allow.read_text())
    ip=str(ipaddress.IPv4Address(settings['ipv4']))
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
        with urllib.request.urlopen(request,timeout=20) as r:
            result=json.load(r)
        require(result['success'],'Cloudflare menolak permintaan.')
        return result['result']
    records=api('GET','?name='+domain)
    web=[r for r in records if r['type'] in ('A','AAAA','CNAME')]
    require(all(r['type']=='A' and r['content']==ip and not r['proxied'] for r in web),
            'Record lain sudah ada. Tidak ditimpa.')
    if kind=='dns':
        if not web:
            api('POST','',dict(type='A',name=domain,content=ip,ttl=300,proxied=False))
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
