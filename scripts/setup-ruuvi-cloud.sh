#!/usr/bin/env bash
# One-time setup for Ruuvi sensors whose Gateway is somewhere else (a cabin, another home). Run on the Pi
# as pi (over SSH is fine):
#   cd /opt/vbhub && ./scripts/setup-ruuvi-cloud.sh
# Signs in to Ruuvi Cloud with the email you use in the Ruuvi Station app (Ruuvi emails you a 4-character
# code), saves the sign-in in .env (your email is not stored), and lists the sensors the hub can see.
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$APP_DIR"
[ "$(id -u)" -ne 0 ] || { echo "Run this as pi, without sudo."; exit 1; }

read -r -p "Email you use for Ruuvi Station / Ruuvi Cloud: " RUUVI_EMAIL
export RUUVI_EMAIL

.venv/bin/python - <<'PY'
import os, re, sys, time
from pathlib import Path
import httpx
from vbhub.plugins.ruuvi import CLOUD, decode, short_id

r = httpx.post(f"{CLOUD}/register", json={"email": os.environ["RUUVI_EMAIL"]}, timeout=20)
if r.status_code != 200 or r.json().get("result") != "success":
    sys.exit(f"Ruuvi Cloud didn't accept that email ({r.status_code}).")
# This program arrives on stdin, so ask for the code on the terminal itself.
token = None
with open("/dev/tty") as tty:
    for attempt in range(3):
        print("Ruuvi just emailed you a short code. Enter it: " if attempt == 0 else "That didn't work. Try again: ",
              end="", flush=True)
        code = tty.readline().strip().upper()
        v = httpx.get(f"{CLOUD}/verify", params={"token": code}, timeout=20)
        token = (v.json().get("data") or {}).get("accessToken") if v.status_code == 200 else None
        if token:
            break
if not token:
    sys.exit("That code didn't work. Run this again for a new one.")

env = Path(".env")
text = env.read_text()
def setv(text, k, val):
    if re.search(rf"^{k}=", text, re.M):
        return re.sub(rf"^{k}=.*$", lambda _: f"{k}={val}", text, flags=re.M)
    return text.rstrip("\n") + f"\n{k}={val}\n"
text = setv(text, "VBHUB_RUUVI_SOURCE", "cloud")
text = setv(text, "VBHUB_RUUVI_CLOUD_TOKEN", token)
m = re.search(r"^VBHUB_PLUGINS=(.*)$", text, re.M)
if m and "ruuvi" not in m.group(1).split(","):
    text = setv(text, "VBHUB_PLUGINS", m.group(1) + ",ruuvi")
env.write_text(text)
os.chmod(env, 0o600)

s = httpx.get(f"{CLOUD}/sensors-dense", params={"measurements": "true", "sharedToMe": "true", "mode": "dense"},
              headers={"Authorization": f"Bearer {token}"}, timeout=20)
s.raise_for_status()
sensors = (s.json().get("data") or {}).get("sensors") or []
F = not re.search(r"^VBHUB_WEATHER_UNITS=celsius\s*$", text, re.M)     # the board's units (Fahrenheit unless set)
print(f"\nSigned in. Ruuvi Cloud has {len(sensors)} sensor(s) for you:\n")
for x in sensors:
    m = max(x.get("measurements") or [], key=lambda m: float(m.get("timestamp") or 0), default=None)
    d = decode(m.get("data", "")) if m else None
    c = d["t"] + float(x.get("offsetTemperature") or 0) if d else None
    now = (f"{c * 9 / 5 + 32:.1f}°F" if F else f"{c:.1f}°C") if d else "no recent reading"
    age = f", {int((time.time() - float(m['timestamp'])) // 60)} min ago" if d else ""
    print(f"  {short_id(x.get('sensor', ''))}  {str(x.get('name') or '(no name)'):24} {now}{age}")
print("\nThe board uses the names above unless you set VBHUB_RUUVI_SENSORS (e.g. INSIDE=9C2C).")
PY
unset RUUVI_EMAIL
sudo systemctl restart vbhub
echo "Done. The Sensors screen joins the rotation; readings refresh every 5 minutes."
