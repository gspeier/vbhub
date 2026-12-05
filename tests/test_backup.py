"""Backups: local copies, Google Drive uploads, and full-Pi restore."""
import getpass
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
from pathlib import Path

import pytest

from vbhub import backup as bk
from vbhub.backup import backup
from vbhub.store import Store


# -------------------------------------------------------------- backup ----
def test_backup_contents_and_pruning(tmp_path):
    (tmp_path / ".env").write_text("VBHUB_TOKEN=x")
    (tmp_path / "family.json").write_text("{}")
    st = Store(str(tmp_path / "vbhub.db"))
    st.kv_set("k", 1)
    dest = tmp_path / "backups"
    for i in range(3):
        out = backup(tmp_path, dest, "vbhub.db", keep=30)
    assert len(list(dest.glob("*.tar.gz"))) == 3                       # same second: unique names, nothing lost
    names = tarfile.open(out).getnames()
    assert {".env", "family.json", "vbhub.db"} <= set(names)


def fake_rclone(tmp_path: Path, exit_code: int = 0) -> tuple[Path, Path]:
    log = tmp_path / "rclone-calls.txt"
    exe = tmp_path / "rclone"
    exe.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\n'
                   f'[ {exit_code} -eq 0 ] || {{ echo "Failed to copy: couldn\'t reach Google" >&2; exit {exit_code}; }}\n')
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return exe, log


@pytest.fixture
def project(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("VBHUB_TOKEN=x\n")
    Store(str(tmp_path / "vbhub.db")).kv_set("k", 1)
    monkeypatch.chdir(tmp_path)
    for k in ("VBHUB_BACKUP_REMOTE", "VBHUB_RCLONE", "VBHUB_BACKUP_REMOTE_KEEP_DAYS", "VBHUB_BACKUP_DIR"):
        monkeypatch.delenv(k, raising=False)
    return tmp_path


def status(p: Path) -> dict:
    return json.loads((p / "backups" / "last-upload.json").read_text())


def test_local_only_when_no_remote(project):
    bk.main([])
    assert list((project / "backups").glob("vbhub-*.tar.gz"))
    assert not (project / "backups" / "last-upload.json").exists()


def test_upload_keeps_everything_on_drive_by_default(project, monkeypatch):
    exe, log = fake_rclone(project)
    monkeypatch.setenv("VBHUB_BACKUP_REMOTE", "vbhub-crypt:")
    monkeypatch.setenv("VBHUB_RCLONE", str(exe))
    bk.main([])
    [copy] = log.read_text().strip().splitlines()                      # no delete call at all
    assert re.fullmatch(r"copy /.*/backups/vbhub-\d{8}-\d{6}\.tar\.gz vbhub-crypt:", copy)
    st = status(project)
    assert st["ok"] and st["last_ok_at"] and st["error"] is None
    assert oct((project / "backups" / "last-upload.json").stat().st_mode)[-3:] == "600"


def test_drive_pruning_when_asked(project, monkeypatch):
    exe, log = fake_rclone(project)
    monkeypatch.setenv("VBHUB_BACKUP_REMOTE", "vbhub-crypt:")
    monkeypatch.setenv("VBHUB_RCLONE", str(exe))
    monkeypatch.setenv("VBHUB_BACKUP_REMOTE_KEEP_DAYS", "90")
    bk.main([])
    assert log.read_text().strip().splitlines()[1] == "delete vbhub-crypt: --min-age 90d --include vbhub-*.tar.gz"


def test_local_copies_pruned_by_count(tmp_path):
    dest = tmp_path / "backups"; dest.mkdir()
    names = [f"vbhub-202612{d:02d}-033000.tar.gz" for d in range(1, 8)] + ["vbhub-20261207-033000-2.tar.gz"]
    for n in names:
        (dest / n).write_text("x")
    removed = bk.prune(dest, 3)
    left = sorted(p.name for p in dest.glob("*.tar.gz"))
    assert len(removed) == 5 and left == ["vbhub-20261206-033000.tar.gz", "vbhub-20261207-033000-2.tar.gz",
                                          "vbhub-20261207-033000.tar.gz"]
    assert bk.prune(dest, 0) == [] and len(list(dest.glob("*.tar.gz"))) == 3     # 0 = keep everything


def test_failed_upload_is_recorded_and_keeps_last_success(project, monkeypatch):
    good, _ = fake_rclone(project)
    monkeypatch.setenv("VBHUB_BACKUP_REMOTE", "vbhub-crypt:")
    monkeypatch.setenv("VBHUB_RCLONE", str(good))
    bk.main([])
    first_ok = status(project)["last_ok_at"]
    bad_dir = project / "bad"; bad_dir.mkdir()
    bad, _ = fake_rclone(bad_dir, exit_code=1)
    monkeypatch.setenv("VBHUB_RCLONE", str(bad))
    with pytest.raises(SystemExit):
        bk.main([])
    st = status(project)
    assert st["ok"] is False and "couldn't reach Google" in st["error"] and st["last_ok_at"] == first_ok
    assert len(list((project / "backups").glob("vbhub-*.tar.gz"))) == 2      # local copy still made


def test_missing_rclone(project, monkeypatch):
    monkeypatch.setenv("VBHUB_BACKUP_REMOTE", "vbhub-crypt:")
    monkeypatch.setenv("VBHUB_RCLONE", str(project / "nope"))
    with pytest.raises(SystemExit):
        bk.main([])
    assert "isn't installed" in status(project)["error"]


REPO = Path(__file__).resolve().parents[1]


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
