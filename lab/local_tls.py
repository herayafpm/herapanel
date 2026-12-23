"""Create isolated, self-signed certificates only for reserved demo domains."""
import json
import sqlite3
import subprocess
import tempfile
from pathlib import Path
import dbconnect
import agent
import public_site


def main():
    db=dbconnect.connect(agent.dbpath)
    db.row_factory=sqlite3.Row
    for row in db.execute(agent.query):
        site=agent.descriptor(row)
        domain=site['domain']
        if row['state']!='ready' or row['stopped'] or not domain.endswith('.example'):
            continue
        if (public_site.certificate(site)/'privkey.pem').exists():
            continue
        with tempfile.TemporaryDirectory() as work:
            folder=Path(work)
            subprocess.run(['openssl','req','-x509','-newkey','ec','-pkeyopt','ec_paramgen_curve:prime256v1',
                '-nodes','-days','30','-subj','/CN='+domain,'-addext','subjectAltName=DNS:'+domain,
                '-keyout',folder/'privkey.pem','-out',folder/'fullchain.pem'],check=True)
            public_site.install(site,folder)
    agent.routes(db)


if __name__=='__main__':
    main()
