"""Nightly backup: settings, your editable files, and a consistent snapshot of the database.
Optionally copies each backup to Google Drive (or any rclone remote), encrypted.

  vbhub-backup [--dest backups] [--keep 30] [--no-upload]

Local copies on the Pi: VBHUB_BACKUP_KEEP=30 keeps the newest 30 (0 = keep forever).

Off-Pi copies (see docs/backups.md):
  VBHUB_BACKUP_REMOTE=vbhub-crypt:     rclone remote to copy to ("" = local only)
  VBHUB_BACKUP_REMOTE_KEEP_DAYS=0      0 = keep forever (default); N = delete copies older than N days
  VBHUB_RCLONE=rclone                  path to the rclone program

The result of the last upload is written to <dest>/last-upload.json; the hub reads it and
flags "backup" in the panel if uploads fail or stop happening.

Each archive also carries the Pi's own settings (system/, gathered as root by
scripts/collect-system.sh just before the nightly run) and scripts/restore.sh, so one archive
rebuilds a freshly flashed Pi (docs/backups.md > Restoring onto a new Pi).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sqlite3
# subprocess runs rclone with a fixed argument list and no shell
import subprocess  # nosec B404
import sys
import tarfile
import tempfile
import time
from pathlib import Path

FILES = [".env", "facts.json", "rotation.json", "family.json"]
STATUS = "last-upload.json"
SYSTEM_DIR = ".system"                 # inside the backup folder; written by scripts/collect-system.sh
SYSTEM_FILES = ["system-files.tar", "packages.txt", "crontab-user.txt", "crontab-root.txt", "info.txt"]
RESTORE_SCRIPT = "scripts/restore.sh"


NAME_DATE = re.compile(r"vbhub-(\d{8})-(\d{6})")


def backup_time(path: Path) -> float:
    m = NAME_DATE.search(path.name)
    if m:
        return dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").timestamp()
    return path.stat().st_mtime


def prune(dest: Path, keep: int) -> list[Path]:
    """Keep the newest `keep` local backups and delete the rest (0 = keep forever)."""
    if keep <= 0:
        return []
    files = sorted(dest.glob("vbhub-*.tar.gz"), key=backup_time)
    old = files[:-keep]
    for f in old:
        f.unlink()
    return old


def backup(root: Path, dest: Path, db: str, keep: int = 30) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    os.chmod(dest, 0o700)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out = dest / f"vbhub-{stamp}.tar.gz"
    n = 2
    while out.exists():                       # two backups in the same second (e.g. update right after cron)
        out = dest / f"vbhub-{stamp}-{n}.tar.gz"
        n += 1
    with tempfile.TemporaryDirectory() as tmp, tarfile.open(out, "w:gz") as tar:
        for name in FILES:
            p = root / name
            if p.exists():
                tar.add(p, arcname=name)
        db_path = root / db
        if db_path.exists():
            snap = Path(tmp) / Path(db).name
            src, dst = sqlite3.connect(db_path), sqlite3.connect(snap)
            with dst:
                src.backup(dst)   # consistent even while the hub is writing
            src.close(); dst.close()
            tar.add(snap, arcname=Path(db).name)
        for name in SYSTEM_FILES:
            p = dest / SYSTEM_DIR / name
            if p.exists():
                tar.add(p, arcname=f"system/{name}")
        if (root / RESTORE_SCRIPT).exists():
            tar.add(root / RESTORE_SCRIPT, arcname="restore.sh")
    os.chmod(out, 0o600)          # it contains your API keys
    prune(dest, keep)
    return out


def _run(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600, check=False)  # nosec B603
    if r.returncode != 0:
        tail = (r.stderr or r.stdout).strip().splitlines()[-3:]
        raise RuntimeError(f"rclone exited {r.returncode}: {' | '.join(tail)}")


def upload(archive: Path, remote: str, keep_days: int, rclone: str = "rclone") -> None:
    """Copy one backup to the remote, then delete remote copies older than keep_days."""
    target = remote if remote.endswith((":", "/")) else remote + "/"
    _run([rclone, "copy", str(archive.resolve()), target])
    if keep_days > 0:
        _run([rclone, "delete", target, "--min-age", f"{keep_days}d", "--include", "vbhub-*.tar.gz"])


def system_snapshot_time(dest: Path) -> float | None:
    """When the Pi's settings were last gathered (None = never: the backup service predates it)."""
    info = dest / SYSTEM_DIR / "info.txt"
    return info.stat().st_mtime if info.exists() else None


def write_status(dest: Path, ok: bool, remote: str, archive: Path | None, error: str | None) -> None:
    status_path = dest / STATUS
    prev = {}
    if status_path.exists():
        try:
            prev = json.loads(status_path.read_text())
        except ValueError:
            prev = {}
    now = time.time()
    status = {"ok": ok, "at": now, "remote": remote, "file": archive.name if archive else None,
              "error": error, "last_ok_at": now if ok else prev.get("last_ok_at"),
              "system_at": system_snapshot_time(dest)}
    status_path.write_text(json.dumps(status))
    os.chmod(status_path, 0o600)


def main(argv=None) -> None:
    from dotenv import load_dotenv
    load_dotenv(".env", override=False)
    ap = argparse.ArgumentParser(prog="vbhub-backup")
    ap.add_argument("--dest", default=os.environ.get("VBHUB_BACKUP_DIR", "backups"))
    ap.add_argument("--keep", type=int, default=int(os.environ.get("VBHUB_BACKUP_KEEP", 30)))
    ap.add_argument("--no-upload", action="store_true", help="local backup only")
    args = ap.parse_args(argv)
    dest = Path(args.dest)
    out = backup(Path.cwd(), dest, os.environ.get("VBHUB_DB_PATH", "vbhub.db"), args.keep)
    print(f"backed up to {out}")
    sys_at = system_snapshot_time(dest)
    if sys_at is None or time.time() - sys_at > 3 * 86400:
        print("note: the Pi's system settings aren't in this backup (run sudo ./scripts/install.sh once)")

    remote = (os.environ.get("VBHUB_BACKUP_REMOTE") or "").strip()
    if not remote or args.no_upload:
        return
    try:
        upload(out, remote, int(os.environ.get("VBHUB_BACKUP_REMOTE_KEEP_DAYS", 0)),
               os.environ.get("VBHUB_RCLONE", "rclone"))
    except FileNotFoundError:
        write_status(dest, False, remote, out, "rclone isn't installed (see docs/backups.md)")
        sys.exit("upload failed: rclone isn't installed (see docs/backups.md)")
    except Exception as e:  # noqa: BLE001
        write_status(dest, False, remote, out, str(e)[:300])
        sys.exit(f"upload to {remote} failed: {e}")
    write_status(dest, True, remote, out, None)
    print(f"copied to {remote}")


if __name__ == "__main__":
    main()
