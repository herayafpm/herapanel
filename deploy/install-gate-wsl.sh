#!/bin/bash
# HTTPS gateway for the panel (see deploy/HTTPS.md). Run as root from the repo root, after install-wsl.sh.
#   HERA_GATE_LISTEN  address:port the gateway listens on (default 127.0.0.1:8443)
#   HERA_GATE_NAMES   comma separated names/IPs users type in the browser (default localhost,127.0.0.1)
#   HERA_HSTS_SECONDS optional HSTS lifetime for the panel (default 0 = off)
# Put your own /etc/hera-gate/tls/server.crt and server.key there first to skip the pilot CA.
set -euo pipefail
test "$(id -u)" = 0
command -v nginx >/dev/null
command -v openssl >/dev/null
test -f /etc/systemd/system/hera-panel.service
listen=${HERA_GATE_LISTEN:-127.0.0.1:8443}
names=${HERA_GATE_NAMES:-localhost,127.0.0.1}
hsts=${HERA_HSTS_SECONDS:-0}
[[ $listen =~ ^([0-9]{1,3}(\.[0-9]{1,3}){3}|\[[0-9a-fA-F:]+\]):[0-9]{1,5}$ ]] || { echo "HERA_GATE_LISTEN harus alamat:port" >&2; exit 1; }
[[ $hsts =~ ^[0-9]{1,8}$ ]] || { echo "HERA_HSTS_SECONDS harus angka" >&2; exit 1; }
port=${listen##*:}
hosts=; san=
IFS=, read -ra list <<< "$names"
for n in "${list[@]}"; do
    if [[ $n =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; then san+="IP:$n,"
    elif [[ $n =~ ^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$ ]]; then san+="DNS:$n,"
    else echo "Nama tidak valid: $n" >&2; exit 1; fi
    hosts+="$n:$port,"
done
san=${san%,}; hosts=${hosts%,}
getent passwd hera-gate >/dev/null || useradd -r -U -M -d /nonexistent -s /usr/sbin/nologin hera-gate
install -d -m755 /etc/hera-gate
tls=/etc/hera-gate/tls
if ! test -e "$tls/server.crt"; then
    tmp=$(mktemp -d /etc/hera-gate/.tls.XXXXXX)
    (cd "$tmp"
     openssl req -x509 -newkey rsa:3072 -nodes -days 3650 -sha256 -subj '/CN=Hera Panel Lab CA' \
         -addext basicConstraints=critical,CA:TRUE -addext keyUsage=critical,keyCertSign,cRLSign \
         -keyout ca.key -out ca.crt 2>/dev/null
     openssl req -newkey rsa:2048 -nodes -subj /CN=hera-panel -keyout server.key -out server.csr 2>/dev/null
     printf 'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=%s\n' "$san" > server.ext
     openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 397 -sha256 \
         -extfile server.ext -out server.crt 2>/dev/null
     chmod 600 server.key ca.key; chmod 644 ca.crt server.crt)
    chmod 755 "$tmp"; mv -T "$tmp" "$tls"
    echo "Sertifikat pilot dibuat. Percayai $tls/ca.crt di peramban (lihat deploy/HTTPS.md)."
fi
test -f "$tls/server.key"
install -d -m755 /etc/hera-gate
sed "s|@LISTEN@|$listen|" deploy/gate/nginx.conf > /etc/hera-gate/nginx.conf.new
mv -T /etc/hera-gate/nginx.conf.new /etc/hera-gate/nginx.conf
install -m644 deploy/gate/hera-gate.service /etc/systemd/system/
install -d /etc/systemd/system/hera-panel.service.d
printf '[Service]\nEnvironment=HERA_HTTPS=1\nEnvironment=HERA_HOSTS=%s\nEnvironment=HERA_HSTS_SECONDS=%s\n' "$hosts" "$hsts" \
    > /etc/systemd/system/hera-panel.service.d/https.conf
# RuntimeDirectory is created by systemd at service start, but nginx -t also needs it.
mkdir -p /run/hera-gate
nginx -t -e stderr -c /etc/hera-gate/nginx.conf
systemctl daemon-reload
systemctl enable hera-gate
systemctl restart hera-panel
systemctl restart hera-gate
echo "Panel HTTPS: https://${list[0]}:$port/"
