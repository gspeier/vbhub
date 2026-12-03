# Backups, including Google Drive

## What happens
- **When:** every night at 3:30, and before every update (`scripts/update.sh`).
- **What:** everything needed to rebuild the Pi from a blank SD card:
  - the hub: `.env` (settings and secrets), `family.json`, `facts.json`, `rotation.json`, and a
    consistent snapshot of the database;
  - the Pi itself: the Cloudflare tunnel, rclone's Google Drive settings, your SSH keys (including the
    GitHub deploy key), the Pi's SSH host keys and SSH settings, hostname, timezone, Wi-Fi, automatic
    updates, crontabs, and the list of packages you installed;
  - `restore.sh`, the script that puts it all back.

  The code itself comes from GitHub. The panel flags **backup** if the Pi's settings stop being
  included (for example, after a fresh install that skipped `install.sh`).
- **Where:** `/opt/vbhub/backups/` on the Pi (the newest 30 copies, `VBHUB_BACKUP_KEEP`; 0 keeps all),
  and, once set up, a copy on Google Drive kept forever (`VBHUB_BACKUP_REMOTE_KEEP_DAYS=0`; a number of days prunes
  instead).
- **Privacy:** each backup is **encrypted on the Pi before it's uploaded**. Google only ever sees
  scrambled files with scrambled names, in a folder called `vbhub-backups`. rclone, the upload tool,
  is given Google's narrowest access level ("drive.file"): it can only see files it created itself,
  not the rest of your Drive.

## One-time setup (about 5 minutes)
```bash
cd /opt/vbhub && ./scripts/setup-gdrive.sh
```
Google's sign-in needs a browser. On the Pi's desktop it opens there. **Over SSH**, the script pauses
and asks you to open a second terminal on your Mac and run `ssh -L 53682:127.0.0.1:53682 pi@raspberrypi.local`
(this installs nothing on the Mac), then open the sign-in link it prints in the Mac's browser.
It will:
1. Install rclone.
2. Open Google sign-in. Sign in with the Google account that should hold the backups and allow
   access. On a Google Workspace domain, if it says "Access blocked", allow it at admin.google.com →
   Security → Access and data control → API controls.
3. Create an encryption password and show it once. **Save it in your password manager before
   pressing Enter.** Without it, the copies on Drive can't be opened if the Pi or its SD card dies.
4. Turn on uploads in `.env` (`VBHUB_BACKUP_REMOTE=vbhub-crypt:`), run a first backup, and list it.

## Checking on it
- The panel's System section flags **backup** if the last upload failed or none has succeeded in
  about two days. (Phone alerts cover it too, once ntfy is set up.)
- `rclone ls vbhub-crypt:` lists the copies on Drive, with their real names.
- `cat /opt/vbhub/backups/last-upload.json` shows the last attempt and any error.
- Run one by hand anytime: `cd /opt/vbhub && .venv/bin/vbhub-backup`

If Google access ever stops working (for example, you removed rclone under your Google account's
security settings), reconnect with `rclone config reconnect gdrive:` (over SSH, start the same tunnel
first). The same command switches the backups to a different Google account.

## Restoring onto a new Pi
About 20–30 minutes, most of it waiting. You need: a blank SD card, the encryption password from
your password manager, and a computer with SSH. Keep this page handy: it's in the repo
(docs/backups.md), so you can read it even when the Pi is dead.

**1. Flash the card.** Raspberry Pi Imager → Raspberry Pi OS Lite (64-bit). In its settings
(the gear / "Edit settings"): hostname **raspberrypi**, username **pi** with any password, your Wi-Fi, and
**enable SSH with password authentication** (your keys come back in step 4). Boot the Pi.

**2. Log in from the Mac.** The Mac remembers the old Pi's key, so clear it first:
```bash
ssh-keygen -R raspberrypi.local
ssh pi@raspberrypi.local
```

**3. Connect to the backups on Google Drive** (on the Pi). If your copy of the code is a private
repo, its key is inside the backup, so this step uses rclone directly instead of `setup-gdrive.sh`:
```bash
sudo apt-get update && sudo apt-get install -y rclone
rclone config create gdrive drive scope=drive.file
```
Google sign-in needs a browser: in a **second Mac terminal** run `ssh -L 53682:127.0.0.1:53682 pi@raspberrypi.local`,
then open the `http://127.0.0.1:53682/auth...` link rclone prints, in the Mac's browser. Sign in with the
Google account that holds the backups. Then add the encryption layer, pasting the password from
your password manager when asked (it isn't shown, and doesn't land in your shell history):
```bash
read -r -s -p "Encryption password: " P; echo
rclone config create vbhub-crypt crypt remote=gdrive:vbhub-backups filename_encryption=standard password="$P" --obscure >/dev/null; unset P
rclone lsf vbhub-crypt: | sort | tail -3          # the newest backups, with readable names
```
If that list is empty or shows errors, the password or the Google account is wrong; delete the
remote (`rclone config delete vbhub-crypt`) and repeat the second command.

**4. Restore.** Use the newest file from the list:
```bash
B=$(rclone lsf vbhub-crypt: | sort | tail -1); echo "$B"
rclone copy "vbhub-crypt:$B" ~/
cd ~ && tar -xzf "$B" restore.sh && sudo bash restore.sh "$B"
```
It puts back the Pi's settings, reinstalls your packages, clones the code from GitHub, restores the
hub's files, installs the services, starts the Cloudflare tunnel, and checks the hub is healthy.
Each step prints what it's doing. It's safe to run again if something interrupts it.

**5. Reboot and check.**
```bash
sudo reboot
```
The old SSH host key comes back with the restore, so the Mac warns once more: run
`ssh-keygen -R raspberrypi.local` again, then `ssh pi@raspberrypi.local` (your key works, no password).
Open the panel at http://raspberrypi.local:8080/ and https://board.example.com/, and check the next
morning that `rclone ls vbhub-crypt:` shows a new backup.

**Restoring only the hub's files** (same Pi, say after a bad edit): stop the hub, extract just what
you need, and start it again:
```bash
sudo systemctl stop vbhub
tar -xzf backups/vbhub-YYYYMMDD-HHMMSS.tar.gz -C /opt/vbhub .env family.json
sudo systemctl start vbhub
```

## Turning it off
Blank `VBHUB_BACKUP_REMOTE=` in `.env` and restart. Local backups continue. To delete the copies,
remove the `vbhub-backups` folder in Google Drive.
