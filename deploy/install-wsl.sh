#!/bin/bash
# Run from a trusted repo root in the Ubuntu 24.04 lab. Never overwrite a live DB.
set -euo pipefail
binary=${1:-target/debug/hera}
test -x "$binary"
for dependency in restic certbot git mariadb-dump resize2fs; do command -v "$dependency" >/dev/null; done
getent passwd hera-git >/dev/null || useradd -r -U -M -d /var/lib/hera-git -s /usr/sbin/nologin hera-git
install -d -m700 -o hera-git -g hera-git /var/lib/hera-git
test "$(id -u)" = 0
test -S /run/hera-db/mariadb.sock
test -d /var/lib/hera-lab/homes
test -d /var/lib/hera-lab/php
getent passwd hera-panel >/dev/null || useradd -r -U -M -s /usr/sbin/nologin -d /var/lib/hera-panel hera-panel
test "$(id -u hera-panel)" != 0
# The root agent writes SQLite WAL/SHM files directly; a shared group, setgid
# data directory and explicit chmod in lab/dbconnect.py keep them group-writable.
getent group hera-data >/dev/null || groupadd -r hera-data
usermod -a -G hera-data hera-panel
install -d -m750 -g hera-panel /var/lib/hera-panel
install -d -o hera-panel -g hera-data -m2770 /var/lib/hera-panel/data
if test -d /var/lib/hera-panel/data; then
    chgrp -R hera-data /var/lib/hera-panel/data
    find /var/lib/hera-panel/data -maxdepth 1 -type f -name 'hera.db*' -exec chmod g+rw {} +
fi
install -d /opt/hera/lab
install -m755 "$binary" /opt/hera/hera.new
mv -T /opt/hera/hera.new /opt/hera/hera
install -m644 lab/*.py lab/*.php lab/*.json /opt/hera/lab/
# Mail helpers run from /opt/hera; keep them in step with the lab tree when the email module is installed.
for name in mail-admin.py mailbox-backup.py mail-rate.py mailmilter.py; do
    install -m755 "lab/$name" "/opt/hera/$name"
done
if systemctl is-active --quiet hera-mail-admin; then
    systemctl restart hera-mail-admin
fi
# The Module Manager runs the mail installer from here, so it needs its templates next to it.
install -d /opt/hera/deploy
rm -rf /opt/hera/deploy/mail
cp -r deploy/mail /opt/hera/deploy/mail
install -m755 deploy/install-mail-wsl.py /opt/hera/deploy/
install -m755 deploy/install-powerdns.py /opt/hera/deploy/
install -m755 deploy/configure-mail-deliverability.py /opt/hera/deploy/
install -D -m755 deploy/renew-hera /etc/letsencrypt/renewal-hooks/deploy/renew-hera
install -m644 deploy/hera-{panel,agent,monitor}.service deploy/hera-logrotate.service deploy/hera-logrotate.timer /etc/systemd/system/
install -d -m2750 -g hera-panel /var/lib/hera-monitor
if ! test -e /var/lib/hera-panel/data/hera.db; then
    (cd /var/lib/hera-panel; umask 077; set -C
     runuser -u hera-panel -- /opt/hera/hera init-demo > /root/hera-panel-login)
fi
# The packaged nginx.service is not part of Hera; keep it from exposing a default port 80 site.
systemctl disable --now nginx.service >/dev/null 2>&1 || true
systemctl daemon-reload
systemctl enable hera-panel hera-agent hera-monitor hera-logrotate.timer
systemctl restart hera-panel
systemctl restart hera-agent
systemctl restart hera-monitor
systemctl restart hera-logrotate.timer
# Record what is already installed and healthy, then apply the lightweight default profile when possible.
python3 -B /opt/hera/lab/modules.py detect || true
python3 -B /opt/hera/lab/modules.py apply --profile standard || true
