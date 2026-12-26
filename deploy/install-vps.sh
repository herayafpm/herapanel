#!/bin/bash
# Install HeraPanel Standard profile on a fresh Ubuntu 24.04 VPS. Run as root from the repo root.
#   sudo bash deploy/install-vps.sh target/debug/hera
# Installs packages, system users, the shared MariaDB socket service, the panel/agent/monitor
# units, and then applies the Standard module profile. Existing panel data is preserved.
set -euo pipefail
binary=${1:-target/debug/hera}
test -x "$binary"
test "$(id -u)" = 0
. /etc/os-release
test "${ID:-}" = ubuntu
test "${VERSION_ID:-}" = 24.04
export DEBIAN_FRONTEND=noninteractive

apt-get update
apt-get install -y --no-install-recommends -o DPkg::Lock::Timeout=300 ca-certificates curl gnupg software-properties-common
if ! grep -Rqs 'ondrej/php' /etc/apt/sources.list /etc/apt/sources.list.d; then
    add-apt-repository -y ppa:ondrej/php
fi
apt-get update
printf '%s\n' \
    'phpmyadmin phpmyadmin/dbconfig-install boolean false' \
    'phpmyadmin phpmyadmin/reconfigure-webserver multiselect ' | debconf-set-selections
apt-get install -y --no-install-recommends -o DPkg::Lock::Timeout=300 \
    git restic certbot python3-certbot-dns-cloudflare e2fsprogs \
    nginx mariadb-server mariadb-client \
    php8.2-fpm php8.2-cli php8.2-opcache php8.2-mysql php8.2-mbstring php8.2-xml php8.2-curl php8.2-zip \
    php8.3-fpm php8.3-cli php8.3-opcache php8.3-mysql php8.3-mbstring php8.3-xml php8.3-curl php8.3-zip \
    php8.4-fpm php8.4-cli php8.4-opcache php8.4-mysql php8.4-mbstring php8.4-xml php8.4-curl php8.4-zip \
    php8.5-fpm php8.5-cli php8.5-mysql php8.5-mbstring php8.5-xml php8.5-curl php8.5-zip \
    phpmyadmin
# The shared MariaDB instance uses its own unit, datadir and Unix socket.
systemctl disable --now mariadb.service >/dev/null 2>&1 || true

# System accounts.
getent group hera-data >/dev/null || groupadd -r hera-data
getent passwd hera-panel >/dev/null || useradd -r -U -M -s /usr/sbin/nologin -d /var/lib/hera-panel hera-panel
usermod -a -G hera-data hera-panel
getent passwd hera-nginx >/dev/null || useradd --system -U -M -s /usr/sbin/nologin hera-nginx
getent passwd hera-git >/dev/null || useradd -r -U -M -d /var/lib/hera-git -s /usr/sbin/nologin hera-git

# Directories. Panel and agent share SQLite through the hera-data group.
install -d -m750 -g hera-panel /var/lib/hera-panel
install -d -o hera-panel -g hera-data -m2770 /var/lib/hera-panel/data
chgrp -R hera-data /var/lib/hera-panel/data
find /var/lib/hera-panel/data -maxdepth 1 -type f -name 'hera.db*' -exec chmod g+rw {} +
install -d -m700 -o hera-git -g hera-git /var/lib/hera-git
install -d -m711 /var/lib/hera-agent
install -d -m755 /var/lib/hera-lab /var/lib/hera-lab/homes /var/lib/hera-lab/php
install -d -m2750 -g hera-panel /var/lib/hera-monitor
install -d -m755 /srv/hera /srv/hera/sites /etc/hera /etc/hera/tls
install -d -m700 /var/backups/hera
printf 'd /run/hera 0711 root root -\n' > /etc/tmpfiles.d/hera-panel.conf
systemd-tmpfiles --create /etc/tmpfiles.d/hera-panel.conf

# Panel binary, Python agent tools and unit files.
install -d -m755 /opt/hera/lab /opt/hera/deploy
install -m755 "$binary" /opt/hera/hera.new
mv -T /opt/hera/hera.new /opt/hera/hera
install -m644 lab/*.py lab/*.php lab/*.json /opt/hera/lab/
# Mail helpers and templates stay available when email is added later from Module Manager.
for name in mail-admin.py mailbox-backup.py mail-rate.py; do
    install -m755 "lab/$name" "/opt/hera/$name"
done
rm -rf /opt/hera/deploy/mail
cp -r deploy/mail /opt/hera/deploy/mail
install -m755 deploy/install-mail-wsl.py /opt/hera/deploy/
install -D -m755 deploy/renew-hera /etc/letsencrypt/renewal-hooks/deploy/renew-hera
install -m644 deploy/hera-{panel,agent,monitor}.service deploy/hera-state-backup.service deploy/hera-state-backup.timer /etc/systemd/system/

# Shared MariaDB instance on /run/hera-db/mariadb.sock.
python3 -B -c "import sys; sys.path.insert(0, '/opt/hera/lab'); import database; database.provision([])"

if ! test -s /var/lib/hera-panel/data/hera.db; then
    (cd /var/lib/hera-panel; umask 077; set -C
     runuser -u hera-panel -- /opt/hera/hera init-demo > /root/hera-panel-login)
fi

systemctl daemon-reload
systemctl enable hera-db hera-panel hera-agent hera-monitor hera-state-backup.timer
systemctl restart hera-db
systemctl restart hera-panel
systemctl restart hera-agent
systemctl restart hera-monitor
for _ in $(seq 1 60); do
    ready=1
    for unit in hera-panel hera-agent hera-monitor hera-sites; do
        systemctl is-active --quiet "$unit" || ready=0
    done
    if [ "$ready" = 1 ]; then
        break
    fi
    sleep 0.5
done
for unit in hera-panel hera-agent hera-monitor hera-sites; do
    systemctl is-active --quiet "$unit"
done
systemctl restart hera-state-backup.timer

python3 -B /opt/hera/lab/modules.py detect
python3 -B /opt/hera/lab/modules.py apply --profile standard
# Create an initial baseline status/snapshot; the daily timer keeps it fresh afterwards.
if ! systemctl start hera-state-backup.service; then
    echo "Peringatan: backup awal state panel gagal; periksa journalctl -u hera-state-backup." >&2
fi
echo "HeraPanel Standard terpasang. Panel loopback http://127.0.0.1:8787/"
echo "Kredensial awal ada di /root/hera-panel-login (root 0600)."
