#!/usr/bin/env bash
# One-command update with automatic rollback:
#   sudo /opt/vbhub/scripts/update.sh          (or over SSH: ssh pi@raspberrypi.local sudo /opt/vbhub/scripts/update.sh)
# Pulls from wherever /opt/vbhub was cloned from. Backs up, pulls the latest code, reinstalls, restarts, and checks health. If the hub
# doesn't come back healthy, it returns to the previous version and restarts that.
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
RUN_USER="$(stat -c %U "$APP_DIR")"
PORT="$(grep -E '^VBHUB_PORT=' "$APP_DIR/.env" 2>/dev/null | cut -d= -f2)"; PORT="${PORT:-8080}"
as_user() { sudo -u "$RUN_USER" "$@"; }

cd "$APP_DIR"
[ -d .git ] || { echo "Not a git checkout; see README > Updates."; exit 1; }
if [ -x scripts/collect-system.sh ]; then
  scripts/collect-system.sh >/dev/null || echo "couldn't gather system settings for the backup" >&2
fi
as_user .venv/bin/vbhub-backup >/dev/null && echo "backup done"
PREV="$(git rev-parse HEAD)"
as_user git config core.fileMode false          # pushes made through GitHub's API can drop the +x flag
as_user git pull --ff-only
chmod +x scripts/*.sh                            # ...so restore it on the Pi after every pull
NEW="$(git rev-parse HEAD)"
if [ "$PREV" = "$NEW" ]; then echo "Already up to date."; exit 0; fi

as_user .venv/bin/pip install -q .
for unit in vbhub.service vbhub-backup.service vbhub-backup.timer; do  # services can change between versions
  sed -e "s#/opt/vbhub#$APP_DIR#g" -e "s#^User=.*#User=$RUN_USER#" "systemd/$unit" > "/etc/systemd/system/$unit"
done
systemctl daemon-reload
if ! as_user env PY=.venv/bin/python ./scripts/audit.sh >/tmp/vbhub-audit.log 2>&1; then
  echo "Security audit flagged something after updating (details: /tmp/vbhub-audit.log). Continuing; review soon." >&2
fi
systemctl restart vbhub
for i in $(seq 1 20); do
  if curl -fsS "http://localhost:$PORT/health" >/dev/null 2>&1; then
    echo "Updated $(git log --oneline -1)"; exit 0
  fi
  sleep 1
done

echo "Hub didn't come back healthy. Rolling back to $PREV" >&2
as_user git checkout -q "$PREV"
as_user .venv/bin/pip install -q .
systemctl restart vbhub
echo "Rolled back. Your branch is detached at the old version; 'git checkout main' after fixing." >&2
exit 1
