#!/usr/bin/env bash
# First-time setup on the Pi. Run from the project folder (ideally a git clone at /opt/vbhub):
#   sudo ./scripts/install.sh
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
RUN_USER="${SUDO_USER:-$USER}"

apt-get update -qq && apt-get install -y -qq python3-venv git curl >/dev/null
cd "$APP_DIR"
sudo -u "$RUN_USER" python3 -m venv .venv
sudo -u "$RUN_USER" .venv/bin/pip install -q --upgrade pip
sudo -u "$RUN_USER" .venv/bin/pip install -q .
[ -f .env ] || sudo -u "$RUN_USER" cp .env.example .env
chown "$RUN_USER":"$RUN_USER" .env && chmod 600 .env          # only the hub's user can read secrets
if grep -qE '^VBHUB_TOKEN=$' .env; then                       # never run with an open API
  TOKEN="$(head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 40)"
  sed -i "s/^VBHUB_TOKEN=$/VBHUB_TOKEN=$TOKEN/" .env
  echo "Generated an access token (in .env as VBHUB_TOKEN). Enter it once on each device's panel."
fi
[ -f family.json ] && chmod 600 family.json

for unit in vbhub.service vbhub-backup.service vbhub-backup.timer; do
  sed -e "s#/opt/vbhub#$APP_DIR#g" -e "s#^User=.*#User=$RUN_USER#" "systemd/$unit" > "/etc/systemd/system/$unit"
done
ln -sf "$APP_DIR/.venv/bin/vb" /usr/local/bin/vb
systemctl daemon-reload
systemctl enable --now vbhub vbhub-backup.timer
systemctl restart vbhub                                        # pick up new code when re-run after an update
echo "Installed. Edit $APP_DIR/.env, then: sudo systemctl restart vbhub"
echo "Control panel: http://$(hostname).local:8080/"
echo "Off-Pi backups to Google Drive: run ./scripts/setup-gdrive.sh from the Pi's desktop (docs/backups.md)."
