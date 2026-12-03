#!/usr/bin/env bash
# One-time setup for FireBoard thermometers. Run on the Pi as pi (over SSH is fine):
#   cd /opt/vbhub && ./scripts/setup-fireboard.sh
# Signs in to FireBoard once to get an API key, saves the key in .env (your password is not stored),
# and shows how the hub reads each FireBoard's channels.
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$APP_DIR"
[ "$(id -u)" -ne 0 ] || { echo "Run this as pi, without sudo."; exit 1; }

read -r -p "FireBoard account sign-in: " FB_USER
read -r -s -p "FireBoard password: " FB_PASS; echo
export FB_USER FB_PASS

.venv/bin/python - <<'PY'
import os, re, sys
from pathlib import Path
import httpx
from vbhub.plugins.smoker import describe

ua = {"User-Agent": "vbhub"}                   # FireBoard requires a User-Agent on every call
r = httpx.post("https://fireboard.io/api/rest-auth/login/", headers=ua, timeout=20,
               json={"username": os.environ["FB_USER"], "password": os.environ["FB_PASS"]})
if r.status_code in (400, 401, 403):
    sys.exit("FireBoard didn't accept that sign-in and password.")
if r.status_code == 429:
    sys.exit("FireBoard's rate limit was hit. Wait 5 minutes and run this again.")
r.raise_for_status()
key = r.json()["key"]
d = httpx.get("https://fireboard.io/api/v1/devices.json", headers={**ua, "Authorization": f"Token {key}"}, timeout=20)
d.raise_for_status()

env = Path(".env")
text = env.read_text()
def setv(text, k, v):
    if re.search(rf"^{k}=", text, re.M):
        return re.sub(rf"^{k}=.*$", f"{k}={v}", text, flags=re.M)
    return text.rstrip("\n") + f"\n{k}={v}\n"
text = setv(text, "VBHUB_SMOKER_SOURCE", "fireboard")
text = setv(text, "VBHUB_FIREBOARD_TOKEN", key)
m = re.search(r"^VBHUB_PLUGINS=(.*)$", text, re.M)
if m and "smoker" not in m.group(1).split(","):
    text = setv(text, "VBHUB_PLUGINS", m.group(1) + ",smoker")
env.write_text(text)
os.chmod(env, 0o600)
print("\nConnected. Here's how the hub reads your FireBoards:\n")
ig = [x.strip().lower() for x in os.environ.get("VBHUB_FIREBOARD_IGNORE", "Spark").split(",") if x.strip()]
print("\n".join(describe(d.json(), ignore=ig)))
PY
unset FB_USER FB_PASS
sudo systemctl restart vbhub
cat <<'MSG'

Done. In the FireBoard app, name each channel so the board knows what it is:
  "Pit"            the pit/ambient probe (Ambient, Grill, Smoker or Oven work too)
  "Brisket 203"    a meat probe called BRISKET with a 203° target
Rename probes between cooks and the board follows within a minute. Name each FireBoard
(e.g. "Yoder", "Kitchen") too; that's what the board shows at the top of its screen.
MSG
