#!/bin/bash
# Install HeraPanel on a fresh Ubuntu 24.04 VPS. Run as root from the repo root.
#   sudo bash deploy/install-vps.sh [target/debug/hera] [--web-server nginx|openlitespeed]
# Installs packages, system users, the shared MariaDB socket service, the panel/agent/monitor
# units, and then applies the Standard module profile. Existing panel data is preserved.
# OpenLiteSpeed must be installed first from the official package (see deploy/OPENLITESPEED.md).
set -euo pipefail
binary=target/debug/hera
web_server=
while [ "$#" -gt 0 ]; do
    case "$1" in
        --web-server)
            [ "$#" -ge 2 ] || { echo "--web-server memerlukan nginx atau openlitespeed." >&2; exit 2; }
            web_server=$2
            shift 2
            ;;
        --web-server=*)
            web_server=${1#*=}
            shift
            ;;
        -*)
            echo "Opsi tidak dikenal: $1" >&2
            exit 2
            ;;
        *)
            binary=$1
            shift
            ;;
    esac
done
case "$web_server" in
    ""|nginx|openlitespeed) ;;
    *) echo "Web server tidak dikenal: $web_server" >&2; exit 2 ;;
esac
if [ -z "$web_server" ]; then
    if [ -s /etc/hera/web_server ]; then
        web_server=$(tr -d '[:space:]' < /etc/hera/web_server)
    else
        web_server=nginx
    fi
elif [ -s /etc/hera/web_server ]; then
    existing=$(tr -d '[:space:]' < /etc/hera/web_server)
    if [ "$existing" != "$web_server" ]; then
        echo "Web server instalasi ini sudah $existing; pergantian memerlukan rencana migrasi tersendiri." >&2
        exit 1
    fi
fi
case "$web_server" in
    nginx|openlitespeed) ;;
    *) echo "Isi /etc/hera/web_server tidak dikenal: $web_server" >&2; exit 1 ;;
esac
if [ "$web_server" = openlitespeed ] && [ ! -x /usr/local/lsws/bin/openlitespeed ]; then
    echo "OpenLiteSpeed belum terpasang di /usr/local/lsws/bin/openlitespeed." >&2
    echo "Pasang paket resmi OpenLiteSpeed lebih dulu (lihat deploy/OPENLITESPEED.md), lalu jalankan ulang installer." >&2
    exit 1
fi
test -x "$binary"
test "$(id -u)" = 0
. /etc/os-release
test "${ID:-}" = ubuntu
test "${VERSION_ID:-}" = 24.04
export DEBIAN_FRONTEND=noninteractive

apt-get update -o Acquire::ForceIPv4=true
apt-get install -y --no-install-recommends -o Acquire::ForceIPv4=true -o DPkg::Lock::Timeout=300 ca-certificates curl gnupg software-properties-common
if ! grep -Rqs 'ondrej/php' /etc/apt/sources.list /etc/apt/sources.list.d; then
    # Add the PHP PPA without launchpadlib (which may hang on an unreachable IPv6 route).
    install -d -m 0755 /etc/apt/keyrings
    fingerprint=$(curl -4fsSL --retry 3 --max-time 30 'https://api.launchpad.net/1.0/~ondrej/+archive/ubuntu/php' \
        | python3 -c 'import json,sys; print(json.load(sys.stdin)["signing_key_fingerprint"])')
    test -n "$fingerprint"
    curl -4fsSL --retry 3 --max-time 30 "https://keyserver.ubuntu.com/pks/lookup?op=get&search=0x$fingerprint" \
        | gpg --dearmor --yes -o /etc/apt/keyrings/ondrej-php.gpg
    cat > /etc/apt/sources.list.d/ondrej-php.sources <<'EOF'
Types: deb
URIs: https://ppa.launchpadcontent.net/ondrej/php/ubuntu/
Suites: noble
Components: main
Signed-By: /etc/apt/keyrings/ondrej-php.gpg
EOF
    chmod 0644 /etc/apt/sources.list.d/ondrej-php.sources
fi
apt-get update -o Acquire::ForceIPv4=true
printf '%s\n' \
    'phpmyadmin phpmyadmin/dbconfig-install boolean false' \
    'phpmyadmin phpmyadmin/reconfigure-webserver multiselect ' | debconf-set-selections
apt-get install -y --no-install-recommends -o Acquire::ForceIPv4=true -o DPkg::Lock::Timeout=300 \
    git restic certbot python3-certbot-dns-cloudflare e2fsprogs \
    nginx mariadb-server mariadb-client \
    php8.2-fpm php8.2-cli php8.2-opcache php8.2-mysql php8.2-mbstring php8.2-xml php8.2-curl php8.2-zip \
    php8.3-fpm php8.3-cli php8.3-opcache php8.3-mysql php8.3-mbstring php8.3-xml php8.3-curl php8.3-zip \
    php8.4-fpm php8.4-cli php8.4-opcache php8.4-mysql php8.4-mbstring php8.4-xml php8.4-curl php8.4-zip \
    php8.5-fpm php8.5-cli php8.5-mysql php8.5-mbstring php8.5-xml php8.5-curl php8.5-zip \
    phpmyadmin
# The shared MariaDB instance uses its own unit, datadir and Unix socket.
systemctl disable --now mariadb.service >/dev/null 2>&1 || true
# OpenLiteSpeed is started only by the Hera frontend unit with its generated configuration.
# The distro Nginx package stays installed for phpMyAdmin's private unit, but its port 80 service is not needed.
# It must not stay enabled on 0.0.0.0:80 in either web server mode.
systemctl disable --now nginx.service >/dev/null 2>&1 || true
if [ "$web_server" = openlitespeed ]; then
    systemctl disable --now lshttpd.service >/dev/null 2>&1 || true
    systemctl disable --now openlitespeed.service >/dev/null 2>&1 || true
    # The packaged webAdmin listener is bound to all interfaces by default. The panel never uses it;
    # keep it on loopback so a fresh VPS does not expose port 7080 to the network.
    for admin_conf in /usr/local/lsws/admin/conf/admin_config.conf /usr/local/lsws/admin/conf/admin_config.conf.txt; do
        if [ -s "$admin_conf" ]; then
            sed -i -E 's/(address[[:space:]]+)\*:7080/\1127.0.0.1:7080/' "$admin_conf"
        fi
    done
fi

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
# The web server choice is fixed for this installation before the agent first renders routes.
if [ ! -s /etc/hera/web_server ]; then
    printf '%s\n' "$web_server" > /etc/hera/web_server
    chmod 0644 /etc/hera/web_server
fi
printf 'd /run/hera 0711 root root -\n' > /etc/tmpfiles.d/hera-panel.conf
systemd-tmpfiles --create /etc/tmpfiles.d/hera-panel.conf

# Panel binary, Python agent tools and unit files.
install -d -m755 /opt/hera/lab /opt/hera/deploy
install -m755 "$binary" /opt/hera/hera.new
mv -T /opt/hera/hera.new /opt/hera/hera
install -m644 lab/*.py lab/*.php lab/*.json /opt/hera/lab/
# Mail helpers and templates stay available when email is added later from Module Manager.
for name in mail-admin.py mailbox-backup.py mail-rate.py mailmilter.py; do
    install -m755 "lab/$name" "/opt/hera/$name"
done
rm -rf /opt/hera/deploy/mail
cp -r deploy/mail /opt/hera/deploy/mail
install -m755 deploy/install-mail-wsl.py /opt/hera/deploy/
install -m755 deploy/install-powerdns.py /opt/hera/deploy/
install -m755 deploy/configure-mail-deliverability.py /opt/hera/deploy/
install -D -m755 deploy/renew-hera /etc/letsencrypt/renewal-hooks/deploy/renew-hera
install -m644 deploy/hera-{panel,agent,monitor}.service deploy/hera-state-backup.service deploy/hera-state-backup.timer deploy/hera-logrotate.service deploy/hera-logrotate.timer /etc/systemd/system/

# Shared MariaDB instance on /run/hera-db/mariadb.sock.
python3 -B -c "import sys; sys.path.insert(0, '/opt/hera/lab'); import database; database.provision([])"

if ! test -s /var/lib/hera-panel/data/hera.db; then
    (cd /var/lib/hera-panel; umask 077; set -C
     runuser -u hera-panel -- /opt/hera/hera init-demo > /root/hera-panel-login)
fi

systemctl daemon-reload
systemctl enable hera-db hera-panel hera-agent hera-monitor hera-state-backup.timer hera-logrotate.timer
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
systemctl restart hera-logrotate.timer

python3 -B /opt/hera/lab/modules.py detect --web-server "$web_server"
python3 -B /opt/hera/lab/modules.py apply --profile standard --web-server "$web_server"
# Create an initial baseline status/snapshot; the daily timer keeps it fresh afterwards.
if ! systemctl start hera-state-backup.service; then
    echo "Peringatan: backup awal state panel gagal; periksa journalctl -u hera-state-backup." >&2
fi
echo "HeraPanel Standard terpasang dengan web server $web_server. Panel loopback http://127.0.0.1:8787/"
echo "Kredensial awal ada di /root/hera-panel-login (root 0600)."
