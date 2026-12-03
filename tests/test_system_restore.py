"""Full-Pi backup and restore: system settings go into the archive and come back out."""
import getpass
import json
import os
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

import pytest

from vbhub import backup as bk
from vbhub.monitor import Health, Monitor

REPO = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")


def fake_pi(root: Path) -> None:
    files = {
        "etc/hostname": "raspberrypi\n",
        "etc/timezone": "America/Chicago\n",
        "etc/systemd/system/cloudflared.service": "ExecStart=/usr/bin/cloudflared tunnel run --token SECRET\n",
        "etc/apt/sources.list.d/cloudflared.list": "deb https://pkg.cloudflare.com/cloudflared any main\n",
        "etc/ssh/ssh_host_ed25519_key": "HOSTKEY\n",
        "home/pi/.ssh/vbhub_deploy": "DEPLOYKEY\n",
        "home/pi/.ssh/config": "Host github.com\n",
        "home/pi/.config/rclone/rclone.conf": "[gdrive]\ntype = drive\n",
    }
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    for secret in ("etc/ssh/ssh_host_ed25519_key", "home/pi/.ssh/vbhub_deploy", "home/pi/.config/rclone/rclone.conf"):
        os.chmod(root / secret, 0o600)


@pytest.fixture
def app(tmp_path, monkeypatch):
    app = tmp_path / "app"
    (app / "scripts").mkdir(parents=True)
    for s in ("collect-system.sh", "restore.sh"):
        shutil.copy(REPO / "scripts" / s, app / "scripts" / s)
    (app / ".env").write_text("VBHUB_TOKEN=x\n")
    (app / "family.json").write_text('{"people": []}')
    monkeypatch.chdir(app)
    for k in ("VBHUB_BACKUP_REMOTE", "VBHUB_BACKUP_DIR"):
        monkeypatch.delenv(k, raising=False)
    return app


def run(script, env, *args):
    return subprocess.run(["bash", str(script), *args], env={**os.environ, **env},
                          capture_output=True, text=True, check=True)


def test_collect_backup_restore_round_trip(app, tmp_path):
    old = tmp_path / "old-pi"
    fake_pi(old)
    out = run(app / "scripts/collect-system.sh", {"VBHUB_SYS_ROOT": str(old), "VBHUB_USER": getpass.getuser(),
                                                  "VBHUB_USER_HOME": "/home/pi"})
    assert "system settings collected (7 items)" in out.stdout
    assert oct((app / "backups/.system").stat().st_mode)[-3:] == "700"

    bk.main(["--no-upload"])
    [archive] = (app / "backups").glob("vbhub-*.tar.gz")
    names = tarfile.open(archive).getnames()
    assert {"restore.sh", ".env", "family.json", "system/system-files.tar", "system/info.txt"} <= set(names)
    st_line = [ln for ln in tarfile.open(archive).extractfile("system/info.txt").read().decode().splitlines()
               if ln.startswith("files=")][0]
    assert "etc/systemd/system/cloudflared.service" in st_line and "home/pi/.ssh" in st_line

    new = tmp_path / "new-pi"
    new.mkdir()
    out = run(app / "scripts/restore.sh", {"VBHUB_RESTORE_ROOT": str(new),
                                           "VBHUB_RESTORE_SKIP": "packages code install services"}, str(archive))
    assert "Restore finished" in out.stdout
    assert (new / "etc/systemd/system/cloudflared.service").read_text().endswith("SECRET\n")
    assert (new / "home/pi/.ssh/vbhub_deploy").read_text() == "DEPLOYKEY\n"
    assert oct((new / "home/pi/.ssh/vbhub_deploy").stat().st_mode)[-3:] == "600"       # private keys stay private
    target = new / str(app).lstrip("/")
    assert (target / ".env").read_text() == "VBHUB_TOKEN=x\n"
    assert oct((target / ".env").stat().st_mode)[-3:] == "600"
    assert list((target / "backups").glob("vbhub-*.tar.gz"))


def test_restore_without_system_settings_still_restores_files(app, tmp_path):
    bk.main(["--no-upload"])                     # no collect step: an older-style backup
    [archive] = (app / "backups").glob("vbhub-*.tar.gz")
    new = tmp_path / "new-pi"
    new.mkdir()
    out = run(app / "scripts/restore.sh", {"VBHUB_RESTORE_ROOT": str(new),
                                           "VBHUB_RESTORE_SKIP": "packages code install services"}, str(archive))
    assert "has no system settings" in out.stdout


def test_monitor_flags_missing_system_settings(tmp_path):
    def check(status):
        p = tmp_path / "last-upload.json"
        p.write_text(json.dumps(status))
        h = Health(fail_threshold=1)
        m = Monitor.__new__(Monitor)
        m.health, m.backup_status, m.backup_max_age = h, p, 2 * 86400
        m.check_backup()
        return h
    now = time.time()
    assert check({"ok": True, "last_ok_at": now}).problems == []                     # older status files: no flag
    assert "backup" in check({"ok": True, "last_ok_at": now, "system_at": None}).problems
    assert "backup" in check({"ok": True, "last_ok_at": now, "system_at": now - 5 * 86400}).problems
    assert check({"ok": True, "last_ok_at": now, "system_at": now - 3600}).problems == []
