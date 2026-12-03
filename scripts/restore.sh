#!/usr/bin/env bash
# Rebuild a freshly flashed Pi from one vbhub backup. Every backup archive contains a copy of
# this script, so you can run it before the code is back:
#
#   tar -xzf vbhub-YYYYMMDD-HHMMSS.tar.gz restore.sh
#   sudo bash restore.sh vbhub-YYYYMMDD-HHMMSS.tar.gz
#
# What it does, in order (each step says what it's doing; safe to re-run):
#   1. Puts back the Pi's settings: SSH keys (yours, the GitHub deploy key, the Pi's host keys),
#      rclone's Google Drive settings, the Cloudflare tunnel, Wi-Fi, hostname, timezone,
#      automatic updates.
#   2. Reinstalls the packages you had installed, and your crontabs.
#   3. Clones the code from GitHub (using the restored deploy key) into the same folder as before.
#   4. Puts back .env, family.json, facts.json, rotation.json and the database.
#   5. Runs install.sh (services, nightly backups, the vb command), starts the tunnel, and checks
#      the hub is healthy.
# Then reboot so the hostname, SSH host keys and Wi-Fi settings take effect.
#
# Full walkthrough: docs/backups.md > Restoring onto a new Pi.
set -euo pipefail

ARCHIVE="${1:-}"
ROOT="${VBHUB_RESTORE_ROOT:-}"                      # tests restore into a fake filesystem
SKIP=" ${VBHUB_RESTORE_SKIP:-} "                    # tests skip: packages code install services

say()  { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }
fail() { printf '\nRestore stopped: %s\n' "$*" >&2; exit 1; }
skip() { [[ "$SKIP" == *" $1 "* ]]; }

[ -n "$ARCHIVE" ] && [ -f "$ARCHIVE" ] || fail "give the backup file, e.g. sudo bash restore.sh vbhub-20261202-033000.tar.gz"
[ "$(id -u)" -eq 0 ] || [ -n "$ROOT" ] || fail "run it with sudo"
ARCHIVE="$(cd "$(dirname "$ARCHIVE")" && pwd)/$(basename "$ARCHIVE")"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
tar -xzf "$ARCHIVE" -C "$WORK"
info() { grep -E "^$1=" "$WORK/system/info.txt" 2>/dev/null | head -1 | cut -d= -f2- || true; }

RUN_USER="$(info user)";  RUN_USER="${RUN_USER:-pi}"
APP_DIR="$(info app_dir)"; APP_DIR="${APP_DIR:-/opt/vbhub}"
REPO="$(info repo)"
TARGET="${ROOT}${APP_DIR}"

say "Restoring from $(basename "$ARCHIVE")"
if [ -f "$WORK/system/info.txt" ]; then
  note "taken $(info when) on $(info hostname) ($(info os))"
else
  note "this backup has no system settings (made before they were added); restoring the hub's files only"
fi
if [ -z "$ROOT" ]; then
  id "$RUN_USER" >/dev/null 2>&1 || fail "user '$RUN_USER' doesn't exist. Flash the card with Raspberry Pi Imager using that username, then re-run."
fi

# 1. The Pi's settings --------------------------------------------------------------------
if [ -f "$WORK/system/system-files.tar" ]; then
  say "Putting back the Pi's settings"
  { tar -tf "$WORK/system/system-files.tar" | grep -vE '/$' | sed 's#^#    /#' | head -40; } || true
  # -p and --same-owner restore permissions and owners exactly (private keys stay private)
  tar -xpf "$WORK/system/system-files.tar" -C "${ROOT:-/}" --same-owner 2>/dev/null \
    || tar -xpf "$WORK/system/system-files.tar" -C "${ROOT:-/}"
  if [ -z "$ROOT" ] && [ -f /etc/timezone ] && command -v timedatectl >/dev/null; then
    timedatectl set-timezone "$(cat /etc/timezone)" 2>/dev/null || true
  fi
fi

# 2. Packages and crontabs ------------------------------------------------------------------
if [ -s "$WORK/system/packages.txt" ] && ! skip packages; then
  say "Reinstalling your packages (this is the slow part)"
  apt-get update -qq
  wanted=()
  while read -r pkg; do
    [ -n "$pkg" ] || continue
    dpkg -s "$pkg" >/dev/null 2>&1 && continue                 # already there
    apt-cache show "$pkg" >/dev/null 2>&1 && wanted+=("$pkg") || note "not available any more, skipped: $pkg"
  done < "$WORK/system/packages.txt"
  if [ ${#wanted[@]} -gt 0 ]; then
    note "installing ${#wanted[@]}: ${wanted[*]}"
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${wanted[@]}" >/dev/null
  else
    note "nothing missing"
  fi
fi
if [ -z "$ROOT" ]; then
  [ -s "$WORK/system/crontab-user.txt" ] && crontab -u "$RUN_USER" "$WORK/system/crontab-user.txt" && note "restored $RUN_USER's crontab"
  [ -s "$WORK/system/crontab-root.txt" ] && crontab -u root "$WORK/system/crontab-root.txt" && note "restored root's crontab"
fi

# 3. The code -------------------------------------------------------------------------------
if ! skip code; then
  if [ -d "$TARGET/.git" ]; then
    say "Code is already at $APP_DIR"
  else
    [ -n "$REPO" ] || fail "the backup doesn't say where the code lives; clone it to $APP_DIR yourself and re-run"
    say "Getting the code from $REPO"
    command -v git >/dev/null || { apt-get update -qq && apt-get install -y -qq git >/dev/null; }
    mkdir -p "$TARGET" && chown "$RUN_USER": "$TARGET"
    [ -z "$(ls -A "$TARGET")" ] || fail "$APP_DIR exists and isn't empty; move it aside and re-run"
    sudo -u "$RUN_USER" env GIT_SSH_COMMAND="ssh -o StrictHostKeyChecking=accept-new" \
      git clone -q "$REPO" "$TARGET" \
      || fail "couldn't clone $REPO. Check the deploy key is still on GitHub (repo Settings > Deploy keys)."
  fi
else
  mkdir -p "$TARGET"
fi

# 4. The hub's files ------------------------------------------------------------------------
say "Putting back the hub's settings and data"
if [ -z "$ROOT" ] && systemctl is-active -q vbhub 2>/dev/null; then systemctl stop vbhub; fi
for f in .env family.json facts.json rotation.json vbhub.db; do
  [ -e "$WORK/$f" ] || continue
  install -m 600 "$WORK/$f" "$TARGET/$f"
  [ -n "$ROOT" ] || chown "$RUN_USER": "$TARGET/$f"
  note "$f"
done
# keep this backup with the others, so the folder isn't empty on the new Pi
mkdir -p "$TARGET/backups" && cp -n "$ARCHIVE" "$TARGET/backups/" 2>/dev/null || true
[ -n "$ROOT" ] || { chown -R "$RUN_USER": "$TARGET/backups"; chmod 700 "$TARGET/backups"; }

# 5. Services ---------------------------------------------------------------------------------
if ! skip install; then
  say "Installing the hub (services, nightly backups, vb command)"
  chmod +x "$TARGET"/scripts/*.sh
  (cd "$TARGET" && SUDO_USER="$RUN_USER" ./scripts/install.sh) | sed 's/^/    /'
fi
if ! skip services && [ -z "$ROOT" ]; then
  systemctl daemon-reload
  if [ -f /etc/systemd/system/cloudflared.service ]; then
    command -v cloudflared >/dev/null || note "cloudflared isn't installed; the package step should have added it"
    systemctl enable --now cloudflared >/dev/null 2>&1 && note "Cloudflare tunnel started" || note "couldn't start the Cloudflare tunnel; check: systemctl status cloudflared"
  fi
  PORT="$(grep -E '^VBHUB_PORT=' "$TARGET/.env" 2>/dev/null | cut -d= -f2)"; PORT="${PORT:-8080}"
  ok=0
  for _ in $(seq 1 30); do curl -fsS "http://localhost:$PORT/health" >/dev/null 2>&1 && { ok=1; break; }; sleep 1; done
  [ "$ok" -eq 1 ] && note "the hub is up and healthy" || note "the hub didn't answer yet; check: journalctl -u vbhub -n 30"
fi

say "Restore finished"
echo "    Reboot now so the hostname, SSH host keys and Wi-Fi settings take effect:  sudo reboot"
echo "    Your Mac will warn that raspberrypi's key changed (twice: once for the fresh card, once after"
echo "    this restore brings the old key back). Each time, run on the Mac:  ssh-keygen -R $(info hostname).local"
echo "    Then open the panel and check: board, sources, and that tonight's backup reaches Google Drive."
