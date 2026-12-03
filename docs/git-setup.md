# Getting the code onto the Pi

Everything runs on the Raspberry Pi, in `/opt/vbhub`. Nothing needs to be installed on your
computer: at most you SSH into the Pi (`ssh pi@raspberrypi.local`, or whatever you named it).

## Just running it
```bash
sudo apt install -y git
sudo mkdir -p /opt/vbhub && sudo chown "$USER": /opt/vbhub
git clone https://github.com/gspeier/vbhub.git /opt/vbhub
cd /opt/vbhub && sudo ./scripts/install.sh
```
Then continue with the README's setup (editing `.env`, connecting the board). `scripts/update.sh`
pulls new versions from the same place.

## Making your own changes (a fork)
If you'll change the code, fork the repo on GitHub and clone your fork instead, so `update.sh`
pulls your version. To push from the Pi without putting a GitHub password or account-wide token on
it, give the Pi a **deploy key**: an SSH key that works for that one repo only.

```bash
ssh-keygen -t ed25519 -f ~/.ssh/vbhub_deploy -N "" -C "vbhub on $(hostname)"
cat ~/.ssh/vbhub_deploy.pub
cat >> ~/.ssh/config <<'CFG'
Host github.com
  IdentityFile ~/.ssh/vbhub_deploy
  IdentitiesOnly yes
CFG
```
Copy the line the second command printed. On GitHub: **your fork → Settings → Deploy keys → Add
deploy key**, paste it, and check **Allow write access**. Then point the Pi's copy at your fork:
```bash
cd /opt/vbhub
git remote set-url origin git@github.com:<you>/vbhub.git
git push -u origin main          # type "yes" to accept GitHub's fingerprint the first time
```

Day to day:
```bash
cd /opt/vbhub
git add . && git commit -m "Describe the change" && git push
sudo systemctl restart vbhub
```

## What never goes in git
`.gitignore` keeps `.env`, `family.json`, the database and `backups/` out of the repo: they hold
your tokens, family emails and keys. Check `git status` before every commit; anything committed
stays in the repo's history.

If the Pi's SD card ever dies, GitHub has the code; restore `.env` and `family.json` from a backup
you copied off the Pi (see README > Updates and backups and [backups.md](backups.md)).
