#!/usr/bin/env bash
# One-time setup: copy each nightly backup to Google Drive, encrypted on the Pi first.
# Run it on the Pi as pi, without sudo:  cd /opt/vbhub && ./scripts/setup-gdrive.sh
# Google sign-in needs a browser: on the Pi's desktop it opens there; over SSH, the script
# explains a one-line tunnel so your Mac's browser can do it. Details: docs/backups.md
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DRIVE_REMOTE="gdrive"
CRYPT_REMOTE="vbhub-crypt"
FOLDER="vbhub-backups"

say()  { printf '\n\033[1m%s\033[0m\n' "$*"; }
fail() { printf '\n%s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -ne 0 ] || fail "Run this as pi, without sudo (rclone's settings belong to your user)."

# 1. rclone
if ! command -v rclone >/dev/null; then
  say "Installing rclone…"
  sudo apt-get update -qq && sudo apt-get install -y -qq rclone >/dev/null
fi
ver="$(rclone version | head -1 | grep -oE '[0-9]+\.[0-9]+' | head -1)"
major="${ver%%.*}"; minor="${ver#*.}"
if [ "$major" -lt 1 ] || { [ "$major" -eq 1 ] && [ "$minor" -lt 55 ]; }; then
  fail "rclone $ver is too old (need 1.55+). Update Raspberry Pi OS, or see https://rclone.org/install/"
fi

# 2. Google Drive, with access only to files rclone itself creates (drive.file)
if rclone listremotes | grep -qx "${DRIVE_REMOTE}:"; then
  say "Google Drive is already connected (remote '${DRIVE_REMOTE}')."
else
  say "Connecting Google Drive. Sign in with the Google account that should hold the backups."
  echo "rclone only gets access to files it creates, not the rest of your Drive."
  if [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
    echo
    echo "You're on SSH, so no browser will open here. First open a SECOND terminal on your Mac and run"
    echo "(it installs nothing; it just lets your Mac's browser reach the Pi):"
    echo
    echo "    ssh -L 53682:127.0.0.1:53682 pi@$(hostname).local"
    echo
    echo "Then open the http://127.0.0.1:53682/auth... link printed below in your Mac's browser."
    read -r -p "Press Enter once that tunnel is connected… " _
  fi
  rclone config create "$DRIVE_REMOTE" drive scope=drive.file
fi

# 3. Encryption layer: backups contain your secrets, so Google only ever sees scrambled files
if rclone listremotes | grep -qx "${CRYPT_REMOTE}:"; then
  say "Encryption is already set up (remote '${CRYPT_REMOTE}')."
else
  say "Setting up encryption."
  echo "Press Enter to create a new encryption password, or paste the one you saved earlier"
  echo "(only when restoring onto a new Pi), then press Enter:"
  read -r -s PASS || true
  NEW=0
  if [ -z "${PASS:-}" ]; then
    PASS="$(head -c 48 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 32)"
    NEW=1
  fi
  rclone config create "$CRYPT_REMOTE" crypt remote="${DRIVE_REMOTE}:${FOLDER}" \
    password="$PASS" filename_encryption=standard --obscure >/dev/null
  if [ "$NEW" -eq 1 ]; then
    say "SAVE THIS PASSWORD in your password manager now:"
    echo
    echo "    $PASS"
    echo
    echo "Without it, the copies on Google Drive can't be opened if this Pi or its SD card dies."
    read -r -p "Press Enter once it's saved… " _
    clear
  fi
  unset PASS
fi
chmod 600 "$(rclone config file | tail -1)"

# 4. Tell the hub
ENV="$APP_DIR/.env"
if grep -q '^VBHUB_BACKUP_REMOTE=' "$ENV"; then
  sed -i "s|^VBHUB_BACKUP_REMOTE=.*|VBHUB_BACKUP_REMOTE=${CRYPT_REMOTE}:|" "$ENV"
else
  printf '\n# Off-Pi backups (scripts/setup-gdrive.sh)\nVBHUB_BACKUP_REMOTE=%s:\nVBHUB_BACKUP_REMOTE_KEEP_DAYS=0\n' "$CRYPT_REMOTE" >> "$ENV"
fi

# 5. First backup, and proof it arrived
say "Running a backup now…"
cd "$APP_DIR" && .venv/bin/vbhub-backup
say "On Google Drive (decrypted names; in Drive itself they look scrambled, in a folder named ${FOLDER}):"
rclone ls "${CRYPT_REMOTE}:"
sudo systemctl restart vbhub
say "Done. Backups now go to Google Drive every night at 3:30, and before every update."
echo "Drive keeps every copy; the Pi keeps the newest ones (VBHUB_BACKUP_KEEP). If uploads stop working, the panel says so."
