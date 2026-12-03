#!/usr/bin/env bash
# Gathers the Pi's own settings so the nightly backup can rebuild a fresh Pi (scripts/restore.sh).
# Runs as root just before each backup (vbhub-backup.service, and update.sh). Writes to
# <app>/backups/.system/, readable only by the hub's user; vbhub-backup puts it in the archive.
#
# Captured: the Cloudflare tunnel (service + its apt source), rclone's Google Drive settings,
# the pi user's SSH keys (including the GitHub deploy key) and git settings, SSH host keys and
# server settings, hostname/hosts/timezone, Wi-Fi, automatic updates, crontabs, and the list of
# packages you installed.
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
RUN_USER="${VBHUB_USER:-$(stat -c %U "$APP_DIR")}"
ROOT="${VBHUB_SYS_ROOT:-}"                    # tests point this at a fake filesystem
HOME_DIR="${VBHUB_USER_HOME:-$(getent passwd "$RUN_USER" | cut -d: -f6)}"
OUT="$APP_DIR/backups/.system"

[ "$(id -u)" -eq 0 ] || [ -n "$ROOT" ] || { echo "collect-system.sh needs root (it reads /etc)" >&2; exit 1; }

PATHS=(
  etc/systemd/system/cloudflared.service      # the tunnel (its token is in here)
  etc/cloudflared
  etc/apt/sources.list.d/cloudflared.list     # so apt can reinstall cloudflared
  usr/share/keyrings/cloudflare-main.gpg
  etc/hostname etc/hosts etc/timezone
  etc/ssh/ssh_host_ecdsa_key etc/ssh/ssh_host_ecdsa_key.pub
  etc/ssh/ssh_host_ed25519_key etc/ssh/ssh_host_ed25519_key.pub
  etc/ssh/ssh_host_rsa_key etc/ssh/ssh_host_rsa_key.pub
  etc/ssh/sshd_config.d
  etc/apt/apt.conf.d/20auto-upgrades etc/apt/apt.conf.d/50unattended-upgrades
  etc/NetworkManager/system-connections
  etc/wpa_supplicant/wpa_supplicant.conf
  "${HOME_DIR#/}/.ssh"
  "${HOME_DIR#/}/.config/rclone/rclone.conf"
  "${HOME_DIR#/}/.gitconfig"
)

if [ -z "$ROOT" ]; then install -d -o "$RUN_USER" -g "$RUN_USER" -m 700 "$APP_DIR/backups"; else mkdir -p "$APP_DIR/backups"; fi
mkdir -p "$OUT"
TMP="$(mktemp -d "$OUT/.tmp.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

present=()
for p in "${PATHS[@]}"; do [ -e "${ROOT:-/}/$p" ] && present+=("$p"); done
# -p keeps permissions; numeric owners so restore puts them back exactly
if [ ${#present[@]} -gt 0 ]; then
  tar -C "${ROOT:-/}" --numeric-owner -cpf "$TMP/system-files.tar" "${present[@]}"
else
  tar -cf "$TMP/system-files.tar" -T /dev/null
fi

if [ -z "$ROOT" ]; then
  apt-mark showmanual 2>/dev/null | sort > "$TMP/packages.txt" || true
  crontab -l -u "$RUN_USER" > "$TMP/crontab-user.txt" 2>/dev/null || true
  crontab -l -u root > "$TMP/crontab-root.txt" 2>/dev/null || true
else
  : > "$TMP/packages.txt"
fi
{
  echo "when=$(date -Iseconds)"
  echo "hostname=$(cat "${ROOT:-}/etc/hostname" 2>/dev/null || hostname)"
  echo "user=$RUN_USER"
  echo "home=$HOME_DIR"
  echo "app_dir=$APP_DIR"
  echo "os=$(. "${ROOT:-}/etc/os-release" 2>/dev/null && echo "${PRETTY_NAME:-unknown}" || echo unknown)"
  echo "repo=$(git -C "$APP_DIR" remote get-url origin 2>/dev/null || true)"
  echo "commit=$(git -C "$APP_DIR" rev-parse HEAD 2>/dev/null || true)"
  echo "files=${present[*]}"
} > "$TMP/info.txt"

rm -f "$OUT"/*.tar "$OUT"/*.txt
mv "$TMP"/* "$OUT"/
chmod 700 "$OUT"; chmod 600 "$OUT"/*
chown -R "$RUN_USER": "$OUT" 2>/dev/null || true
echo "system settings collected (${#present[@]} items)"
