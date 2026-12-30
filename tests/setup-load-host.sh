#!/usr/bin/env bash
# Prepare a fresh Ubuntu/Debian host as a temporary HeraPanel load-test source.
# Run as root from the provider console or an initial root SSH session.
#
# Creates a non-root user, installs one SSH public key, enables passwordless sudo
# (for test tooling/cleanup), and ensures python3 + sshd are available.
# The private key must be generated and kept on the operator machine.
#
# Usage:
#   sudo bash tests/setup-load-host.sh --user loadgen \
#     --pubkey 'ssh-ed25519 AAAA... load-source'
# or:
#   sudo bash tests/setup-load-host.sh --user loadgen --pubkey-file /tmp/loadgen.pub
#
# Remove after the test:
#   sudo rm -f /etc/sudoers.d/90-loadgen-nopasswd
#   sudo userdel -r loadgen   # only for a temporary source account
set -euo pipefail

DEFAULT_USER="hera"
USER_NAME="$DEFAULT_USER"
PUBKEY=""
PUBKEY_FILE=""

usage() {
    sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --user)
            [ "$#" -ge 2 ] || { echo "--user membutuhkan nama" >&2; exit 2; }
            USER_NAME="$2"
            shift 2
            ;;
        --user=*)
            USER_NAME="${1#*=}"
            shift
            ;;
        --pubkey)
            [ "$#" -ge 2 ] || { echo "--pubkey membutuhkan kunci publik" >&2; exit 2; }
            PUBKEY="$2"
            shift 2
            ;;
        --pubkey=*)
            PUBKEY="${1#*=}"
            shift
            ;;
        --pubkey-file)
            [ "$#" -ge 2 ] || { echo "--pubkey-file membutuhkan path" >&2; exit 2; }
            PUBKEY_FILE="$2"
            shift 2
            ;;
        --pubkey-file=*)
            PUBKEY_FILE="${1#*=}"
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Argumen tidak dikenal: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

if [ "$(id -u)" -ne 0 ]; then
    echo "Jalankan sebagai root (sudo)." >&2
    exit 1
fi

if [ -n "$PUBKEY_FILE" ]; then
    [ -r "$PUBKEY_FILE" ] || { echo "Berkas kunci publik tidak dapat dibaca: $PUBKEY_FILE" >&2; exit 1; }
    PUBKEY="$(cat "$PUBKEY_FILE")"
fi
if [ -z "$PUBKEY" ] && [ -n "${SSH_PUBKEY:-}" ]; then
    PUBKEY="$SSH_PUBKEY"
fi
if [ -z "$PUBKEY" ]; then
    echo "Sertakan --pubkey, --pubkey-file, atau SSH_PUBKEY." >&2
    exit 2
fi

# Normalize CR and reject multi-line input: every line in authorized_keys is a key or option.
PUBKEY="${PUBKEY%$'\r'}"
if [[ "$PUBKEY" == *$'\n'* ]]; then
    echo "Kunci publik harus satu baris (satu kunci saja)." >&2
    exit 1
fi
if ! [[ "$PUBKEY" =~ ^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)|sk-ssh-ed25519@openssh\.com|sk-ecdsa-sha2-nistp256@openssh\.com)[[:space:]]+[A-Za-z0-9+/=]+ ]]; then
    echo "Format kunci publik OpenSSH tidak dikenali." >&2
    exit 1
fi
if [[ ! "$USER_NAME" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || [ "$USER_NAME" = "root" ]; then
    echo "Nama pengguna tidak valid: $USER_NAME" >&2
    exit 2
fi

missing=()
[ -x /usr/bin/python3 ] || missing+=(python3)
command -v sudo >/dev/null 2>&1 || missing+=(sudo)
[ -x /usr/sbin/sshd ] || missing+=(openssh-server)
if [ "${#missing[@]}" -gt 0 ]; then
    if ! command -v apt-get >/dev/null 2>&1; then
        echo "Paket belum ada dan apt-get tidak tersedia: ${missing[*]}" >&2
        exit 1
    fi
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -y
    apt-get install -y "${missing[@]}"
fi

if ! getent group "$USER_NAME" >/dev/null; then
    groupadd "$USER_NAME"
fi
if ! id -u "$USER_NAME" >/dev/null 2>&1; then
    useradd --create-home --shell /bin/bash --gid "$USER_NAME" "$USER_NAME"
fi
# SSH key login only; do not leave an unlocked password on the temporary account.
passwd -l "$USER_NAME" >/dev/null

HOME_DIR="$(getent passwd "$USER_NAME" | cut -d: -f6)"
PRIMARY_GROUP="$(id -gn "$USER_NAME")"
[ -n "$HOME_DIR" ] && [ -d "$HOME_DIR" ] || { echo "Home pengguna tidak ditemukan: $HOME_DIR" >&2; exit 1; }

install -d -m 0700 -o "$USER_NAME" -g "$PRIMARY_GROUP" "$HOME_DIR/.ssh"
AUTH_KEYS="$HOME_DIR/.ssh/authorized_keys"
touch "$AUTH_KEYS"
chown "$USER_NAME:$PRIMARY_GROUP" "$AUTH_KEYS"
chmod 0600 "$AUTH_KEYS"
if ! grep -qxF -- "$PUBKEY" "$AUTH_KEYS"; then
    printf '%s\n' "$PUBKEY" >> "$AUTH_KEYS"
fi

if ! getent group sudo >/dev/null; then
    groupadd sudo
fi
usermod -aG sudo "$USER_NAME"
SUDOERS_FILE="/etc/sudoers.d/90-${USER_NAME}-nopasswd"
printf '%s ALL=(ALL) NOPASSWD:ALL\n' "$USER_NAME" > "$SUDOERS_FILE"
chown root:root "$SUDOERS_FILE"
chmod 0440 "$SUDOERS_FILE"
if command -v visudo >/dev/null 2>&1; then
    if ! visudo -cf "$SUDOERS_FILE" >/dev/null; then
        rm -f "$SUDOERS_FILE"
        echo "Validasi sudoers gagal; berkas dibatalkan." >&2
        exit 1
    fi
fi

if [ "${HERA_SETUP_SKIP_SSH_SERVICE:-0}" != "1" ] && [ -d /run/systemd/system ]; then
    if systemctl list-unit-files ssh.service >/dev/null 2>&1; then
        systemctl enable --now ssh.service >/dev/null 2>&1 || true
    elif systemctl list-unit-files sshd.service >/dev/null 2>&1; then
        systemctl enable --now sshd.service >/dev/null 2>&1 || true
    fi
    /usr/sbin/sshd -t
fi

echo "USER_READY user=$USER_NAME home=$HOME_DIR"
echo "PUBKEY_ADDED $AUTH_KEYS (mode 0600, owner $USER_NAME:$PRIMARY_GROUP)"
echo "SUDO_READY $SUDOERS_FILE (NOPASSWD:ALL; hapus setelah uji)"
echo "PYTHON $(/usr/bin/python3 --version 2>&1)"
echo "Verifikasi dari operator: ssh -i <private-key> $USER_NAME@<IP> 'python3 --version && sudo -n true && echo SUDO_OK'"
