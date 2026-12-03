"""Off-Pi backups (rclone) and page auto-refresh."""
import json
import os
import re
import stat
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from vbhub import backup as bk
from vbhub.api import create_app
from vbhub.config import Settings
from vbhub.drivers import VirtualDriver
from vbhub.monitor import Health, Monitor, Notifier
from vbhub.scheduler import Scheduler
from vbhub.store import Store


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


def make_monitor(path):
    h = Health(fail_threshold=1)
    return Monitor(h, Notifier.__new__(Notifier), None, Scheduler(VirtualDriver(echo=False)), backup_status=path), h


def test_monitor_flags_failed_and_stale_uploads(tmp_path):
    f = tmp_path / "last-upload.json"
    m, h = make_monitor(f)
    m.check_backup()
    assert "backup" not in h.components                                    # nothing yet: no news
    f.write_text(json.dumps({"ok": True, "last_ok_at": time.time()}))
    m.check_backup(); assert h.components["backup"].ok
    f.write_text(json.dumps({"ok": False, "error": "token expired", "last_ok_at": time.time()}))
    m.check_backup(); assert "token expired" in h.components["backup"].last_error
    m2, h2 = make_monitor(f)
    f.write_text(json.dumps({"ok": True, "last_ok_at": time.time() - 3 * 86400}))
    m2.check_backup(); assert "no successful upload in 72 hours" in h2.components["backup"].last_error


# ------------------------------------------------------------------ auto-refresh ----
def test_pages_are_versioned(monkeypatch):
    monkeypatch.setenv("VBHUB_QUIET_HOURS", "")
    s = Settings(driver="virtual", plugins=[])
    with TestClient(create_app(s, driver=VirtualDriver(echo=False), store=Store(":memory:"), background=False)) as c:
        html = c.get("/").text
        v = re.search(r'data-v="([0-9a-f]{10})"', html).group(1)
        assert f'/static/panel.js?v={v}"' in html and f'/static/manifest.webmanifest?v={v}"' in html
        assert f'/static/post.js?v={v}"' in c.get("/post").text
        assert c.get("/status").json()["asset_version"] == v
        assert c.get("/family/me").json()["asset_version"] == v
        r = c.get(f"/static/panel.js?v={v}")
        assert r.status_code == 200 and "max-age=604800" in r.headers["cache-control"]
        assert "no-store" in c.get("/").headers["cache-control"]                # the page itself is never cached


def test_version_changes_when_pages_change(tmp_path, monkeypatch):
    import vbhub.api as api
    for name in list(api.STATIC) + ["index.html", "post.html"]:
        src = api.WEB / name
        if src.exists():
            (tmp_path / name).write_bytes(src.read_bytes())
    monkeypatch.setattr(api, "WEB", tmp_path)
    before = api.asset_version()
    (tmp_path / "panel.js").write_text((tmp_path / "panel.js").read_text() + "\n// changed\n")
    assert api.asset_version() != before
