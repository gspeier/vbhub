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
PREV="$(as_user git rev-parse HEAD)"
as_user git config core.fileMode false          # pushes made through GitHub's API can drop the +x flag

# A rolled-back update leaves the checkout detached at the old version. Go back to the branch and offer
# the update again; if it's declined or refused, put the old version back exactly as it was.
RETRY=""
if ! as_user git symbolic-ref -q HEAD >/dev/null; then
  BRANCH="$(as_user git symbolic-ref -q --short refs/remotes/origin/HEAD 2>/dev/null || true)"
  BRANCH="${BRANCH#origin/}"
  as_user git show-ref -q --verify "refs/heads/${BRANCH:-none}" || BRANCH=main
  echo "A past update was rolled back (the checkout was detached at $(as_user git log --oneline -1 | cut -c1-60))."
  echo "Going back to $BRANCH to offer it again."
  as_user git checkout -q "$BRANCH"
  RETRY=1
fi
stay() { [ -z "$RETRY" ] || as_user git checkout -q "$PREV"; }   # leave the old version running untouched

# Look before installing: list what's new, refuse commits from anyone not trusted, and (when run
# by hand) ask first. VBHUB_UPDATE_TRUST in .env lists the author emails you accept.
as_user git fetch -q
INCOMING="$(as_user git log --reverse --format='  %h %ad %an <%ae>: %s' --date=short "$PREV..@{u}")"
if [ -z "$INCOMING" ]; then stay; echo "Already up to date."; exit 0; fi
echo "New commits:"; echo "$INCOMING"
TRUST="$(grep -E '^VBHUB_UPDATE_TRUST=' .env 2>/dev/null | cut -d= -f2- | tr -d ' ' || true)"
if [ -n "$TRUST" ]; then
  STRANGERS="$(as_user git log --format='%ae' "$PREV..@{u}" | sort -u | while read -r e; do
    case ",$TRUST," in *",$e,"*) ;; *) echo "$e" ;; esac; done)"
  if [ -n "$STRANGERS" ]; then
    stay
    echo "Stopping: these commits come from someone not in VBHUB_UPDATE_TRUST: $STRANGERS" >&2
    echo "Nothing was installed. Look at them on GitHub before deciding." >&2
    exit 1
  fi
else
  echo "(Set VBHUB_UPDATE_TRUST in .env to refuse commits from anyone else.)"
fi
if [ -t 0 ]; then
  read -r -p "Install these? [y/N] " ok
  case "$ok" in [Yy]*) ;; *) stay; echo "Not updated."; exit 0 ;; esac
fi
as_user git merge -q --ff-only @{u}              # exactly the commits listed above
chmod +x scripts/*.sh                            # API pushes can drop the +x flag: put it back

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
echo "Why it failed: $(journalctl -u vbhub -n 40 --no-pager 2>/dev/null | grep -E 'Error|error' | tail -1)" >&2
as_user git checkout -q "$PREV"
as_user .venv/bin/pip install -q .
systemctl restart vbhub
echo "Rolled back. Check .env too: a bad setting there fails the new version and the old one alike." >&2
echo "Run this script again after fixing; it picks the update back up." >&2
exit 1
