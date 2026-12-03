# Posting from anywhere: Cloudflare Tunnel + Access

When you're done, family members open `https://board.example.com` from any phone, sign in with a
one-time email code, and post. Nothing on your router is opened: the Pi connects *out* to
Cloudflare. The Cloudflare pieces are free for a family; you need a domain (about $10/year).

Cloudflare renames dashboard menus from time to time. If a label below doesn't match, the
same setting is usually one level up or down.

## 1. A domain on Cloudflare
This guide uses **example.com**; use your own. Buying it through Cloudflare (Domain Registration,
sold at cost) is simplest. The board then lives at `https://board.example.com`. Keep auto-renew on:
if the domain lapses, family posting stops.

## 2. Turn on Zero Trust (free)
Go to **https://one.dash.cloudflare.com** (also in the main dashboard's sidebar as Zero Trust, or
search for it). Pick a team name; it becomes `<team>.cloudflareaccess.com` and can't be on your own
domain. Choose the **Free** plan. It may ask for a card; you won't be charged.

## 3. Create the tunnel and connect the Pi
**Networks → Connectors → Cloudflare Tunnels → Create a tunnel** (older menus: Networks → Tunnels).
Type **Cloudflared**, name `vbhub`, environment **Debian / arm64** (`uname -m` on the Pi says
`aarch64`). Run the two commands it shows on the Pi. The second contains the tunnel's token:
treat it like a password. The tunnel should show **Healthy** within a few seconds.

Then add the route (it's no longer part of the create flow): open the `vbhub` tunnel →
**Routes** → **Add route** → **Published application**:
- Subdomain `board`, domain `example.com`
- Service URL `http://localhost:8080`

Opening the board now shows "isn't set up for Cloudflare Access yet". That's the hub refusing
tunnel traffic until step 5, so it's never exposed in between.

## 4. Put a login in front of it (before telling anyone the link)
**First, add emailed codes as a login method.** New Zero Trust accounts default to signing in
with a *Cloudflare account*, which the kids don't have (and which hands over an Apple relay
address if your Cloudflare account uses Sign in with Apple). **Integrations → Identity providers
→ Add new identity provider → One-time PIN** (older menus: Settings → Authentication).

**Then the application:** **Access controls → Applications → Create new application → Self-hosted
and private → Add public hostname** (older menus: Access → Applications → Add an application →
Self-hosted). Search the dashboard for "Applications" if neither matches.
- Hostname: `board` + `example.com`, port blank
- **Policy:** name `Family`, action **Allow**, Include → **Emails** → every address in
  `family.json`. Nothing else in Include (not Everyone, not a login-method rule). Leave the
  optional MFA / justification / temporary-auth / RDP settings alone.
- **Login methods:** turn *off* "Accept all available identity providers", tick **One-time PIN**
  only (untick Cloudflare), and turn on **Instant authentication**.
- **Session duration:** 1 month.

Save, open the application again, and copy the **Application Audience (AUD) Tag** from its
overview / basic information (bottom of the settings page in some layouts).

## 5. Tell the hub
In `/opt/vbhub/.env`:
```
VBHUB_CF_TEAM_DOMAIN=<team>.cloudflareaccess.com
VBHUB_CF_AUD=<the AUD tag>
```
Copy `family.example.json` to `/opt/vbhub/family.json` and fill in names and emails. Admins
get the full control panel; everyone else gets the posting page. `sudo systemctl restart vbhub`.

The hub checks Cloudflare's signature on every request, so the email list is enforced twice:
by Cloudflare's policy and by `family.json`. Someone has to be in both to post. Until
`VBHUB_CF_*` is set, the hub refuses all traffic that arrives through the tunnel.

## 6. Test, then share
1. On your phone, turn Wi-Fi off and open `https://board.example.com`. You should get the email
   code prompt, then the control panel (you're an admin).
2. Have one kid try. They land on the posting page.
3. Send everyone the link `https://board.example.com/post` with these instructions:
   **iPhone:** open in Safari → Share → *Add to Home Screen*.
   **Android:** open in Chrome → ⋮ → *Add to Home screen* (or *Install app*).

Always use this link, even at home: it's how posts get signed with your name.

## If something's wrong
Open `https://board.example.com/family/me`; it says what the hub thinks (the panel and post page
now show the same reason).

| It says | Fix |
|---|---|
| isn't set up for Cloudflare Access yet | Add `VBHUB_CF_TEAM_DOMAIN` and `VBHUB_CF_AUD` to `.env`, restart |
| sign in through Cloudflare Access | The Access application doesn't cover this hostname |
| token rejected: Invalid audience | `VBHUB_CF_AUD` is wrong: copy it from the *application*, no quotes or spaces |
| unknown key / Invalid issuer | `VBHUB_CF_TEAM_DOMAIN` is wrong: exactly `<team>.cloudflareaccess.com` (Zero Trust → Settings shows it). `grep ^VBHUB_CF .env \| cat -A` reveals stray quotes, spaces or `^M` |
| `...@privaterelay.appleid.com` isn't on the family list | Signed in with a Cloudflare account or Safari's Hide My Email. Sign out at `/cdn-cgi/access/logout`, type your real address |
| isn't on the family list | Add that exact address to `family.json` (no restart needed) |

**No code arrives:** Cloudflare only emails addresses its policy allows, and shows the "check your
email" page either way. Check the policy's Include → Emails, then spam (sender
`noreply@notify.cloudflare.com`), then **Logs → Access** in Zero Trust.

## Day to day
- **Add someone:** add their email to the Access policy *and* to `family.json` (no restart needed).
- **Remove someone:** take them out of both. To pause someone without removing them, set
  `"paused": true` in `family.json`.
- **Change the rules:** edit `limits` in `family.json` (hold time, posts per hour, gap, blocked words).
- **See who posted what:** the panel's "Recently shown" list names the poster.
