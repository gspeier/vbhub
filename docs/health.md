# Apple Health on the board

Each person's iPhone sends their own Activity numbers to the hub with a Shortcut. Apple doesn't
let any app read a friend's shared Activity, so the data has to come from each phone, with that
person's agreement.

What the board shows:
- **Rings screen** (in the rotation): one red/green/blue bar per ring, per person, against their
  goals, with the numbers and today's latest workout. Skipped on days nobody has sent anything.
- **A new workout** of 10 minutes or more: a confetti celebration with their streak (only if the
  Shortcut sends workout details; see the optional step below).
- **All three rings closed:** a celebration, once a day.

```
TODAY   MOVE EXER STND
DAD     ███  ████ ██
         450   30    6
MOM     ████ ██   ███
         520   15    9
DAD: WALKING 2.1 MI 40M
```

Each bar has four tiles; each tile is a quarter of the goal.

## How it stays private
- Only people with a `health` entry in `family.json` appear on the board.
- Each phone has **its own** key. The hub files the numbers under the key's owner and ignores
  whatever name the Shortcut sends, so one phone can't post someone else's numbers.
- A Health key can do nothing else: no posting messages, no panel, no settings.
- Through Cloudflare, phones use a **service token** that only opens `/events/health`. Delete a
  person's token in Cloudflare and their phone stops reaching the hub at once.

You need about 10 minutes in Cloudflare (once), then about 10 minutes on each phone.

## 1. Cloudflare: one service token per person
**Access controls → Service credentials → Service Tokens → Create Service Token** (older menus:
Access → Service Auth → Service Tokens). Search the dashboard for "Service Tokens" if neither matches.
- Name: `health-dad` (then make another, `health-jordan`)
- Duration: **Non-expiring**

Cloudflare shows a **Client ID** and a **Client Secret**. The secret is shown only once: copy both
into a note on that person's phone (you'll paste them into their Shortcut in step 4), not into chat
or email. The Client ID also goes in `family.json` in step 3.

## 2. Cloudflare: a small Access app just for Health data
**Access controls → Applications → Create new application → Self-hosted and private → Add
public hostname**, same as the family app in [cloudflare.md](cloudflare.md), with these differences:
- Name: `Board health`
- Hostname: `board` + `example.com`, **path** `events/health`
- **Policy:** name `Health phones`, action **Service Auth** (not Allow), Include →
  **Service Token** → pick both tokens from step 1. Nothing else.

Because this app covers a more specific path, Cloudflare uses it instead of the family app for
`/events/health` only. Everything else keeps the family sign-in.

Save, open the app again, and copy its **Application Audience (AUD) Tag**. Add it to
`/opt/vbhub/.env`:
```
VBHUB_CF_HEALTH_AUD=<this app's AUD tag>
```
Then restart: `sudo systemctl restart vbhub`.

## 3. family.json: who, their token, and their goals
On the Pi, edit `/opt/vbhub/family.json` and add a `health` entry to each person:
```json
{"email": "...", "name": "DAD", "role": "admin",
 "health": {"service_token": "<DAD's Client ID>",
            "goals": {"move": 600, "exercise": 30, "stand": 12}}},
{"email": "...", "name": "Mom", "role": "admin",
 "health": {"service_token": "<Jordan's Client ID>",
            "goals": {"move": 500, "exercise": 30, "stand": 12}}}
```
- `service_token` is the **Client ID** (it ends in `.access`), never the secret.
- `goals` are the person's Move calories, Exercise minutes and Stand hours from the Fitness app.
  Shortcuts can't read them, so they live here. Leave any out to use `VBHUB_HEALTH_GOALS`
  (default 500, 30, 12).
- Optional `"key"`: for a phone that only ever posts on home Wi-Fi without Cloudflare. Make one with
  `openssl rand -hex 24` (16 characters minimum). Not needed if you use service tokens.

The hub picks up `family.json` changes without a restart.

## 4. The Shortcut (on each phone)
Build it on the phone whose data it sends. Shortcuts app → **+** → name it **Board rings**. Add
these actions in order. Apple's wording varies a little between iOS versions.

1. **Find Health Samples** where *Type* is **Active Energy** and *Start Date* is **today**.
   Then **Calculate Statistics** → **Sum**. Then **Set Variable** `move`.
2. The same with **Exercise Minutes** → **Set Variable** `exercise`.
3. *(Optional)* The same with **Stand Hours** if your phone lists it, using **Count** instead of
   Sum → **Set Variable** `stand`. Stand data is the least consistent in Shortcuts. If the number
   doesn't match the Fitness app, delete this step and the stand bar stays blank.
4. **Get Contents of URL**
   - URL: `https://board.example.com/events/health`
   - Method: **POST**
   - Headers: `CF-Access-Client-Id` = the Client ID, `CF-Access-Client-Secret` = the Client Secret
   - Request Body: **JSON**, with Text fields `move`, `exercise`, `stand`, set to the variables above.

Leave out any field you skipped.

**Optional: workout details.** Apple's own Shortcuts actions can't read workouts (Find Health
Samples has no Workouts type). A third-party app that adds a workouts action, such as Toolbox Pro's
**Get Workouts**, can: take today's latest workout and add Text fields `workout_type`,
`workout_minutes`, `workout_distance` and `workout_end` to the JSON. Durations can be minutes,
seconds or `0:42:10`; blanks are ignored. Without these fields the board shows rings only.

**Run it once by hand.** The first time, iPhone asks to allow Health access and to connect to
`board.example.com`. Allow both. Then on the panel, press **Show now** next to *Activity rings*.

**Sharing the Shortcut with the other phone:** the Client ID and secret are inside it. Before
sharing, open the Shortcut's settings (ⓘ) → **Import Questions** and add both header values. The
other phone is then asked for its *own* ID and secret on import, and yours don't travel with it.

## 5. When it runs
Health data is locked while the phone is locked, so pick triggers that fire while it's in use.
One automation can watch several apps:

Shortcuts → **Automation** → **+** → **App** → choose **Fitness**, **Health**, **Peloton** and
**Withings** (whichever you use) → **Is Opened** and **Is Closed** → **Run Immediately**, Notify
off → **Run Shortcut → Board rings**. Opening catches you checking your rings; closing catches a
workout app right after a session. On newer iOS the trigger can sit at the top of the Shortcut
itself: set the apps there (replace the default Messages) and leave Automation on.

Other triggers that work: **Wi-Fi → joins your home network** (can miss if the phone is in a
pocket), or **Time of Day** (only if the phone is unlocked at that moment).

Sending the same numbers again is harmless: totals only go up during a day, and each workout is
celebrated once.

## Troubleshooting
| What you see | Fix |
|---|---|
| The Shortcut gets a Cloudflare sign-in page back | The Health app's path isn't `events/health`, or its policy isn't **Service Auth** with this token |
| `this service token isn't set up for anyone's Health data` | The Client ID in `family.json` doesn't match, or `VBHUB_CF_HEALTH_AUD` is missing or wrong in `.env` (restart after fixing) |
| `isn't set up for Cloudflare Access yet` | `VBHUB_CF_TEAM_DOMAIN` / `VBHUB_CF_AUD` are missing; see [cloudflare.md](cloudflare.md) |
| A ring is always 0 | Insert **Get Details of Health Sample → Value** before **Calculate Statistics** for that ring |
| Nothing on the rings screen | It only shows today's numbers for people in `family.json` with a `health` entry |

**Remove someone:** delete their service token in Cloudflare (instant) and their `health` entry
in `family.json`. **Lost phone:** same, then make a new token for the new phone.
