# vbhub — a single-owner hub for your Vestaboard

One service on a Raspberry Pi owns the board. Everything else talks to it: the `vb` CLI,
the phone-friendly control panel, Home Assistant, iPhone and Mac Shortcuts, and the
built-in content sources. The hub decides what goes up, when, and with what effects.

```
 panel · CLI · HA · Shortcuts ──HTTP──▶  vbhub ──▶ board
                                            ├─ scheduler: priority, holds, rate limit, effects
                                            ├─ rotation: time-of-day playlists of everyday content
                                            ├─ watchers: live games, smoker alerts (cut in when needed)
                                            ├─ quiet hours
                                            └─ monitor: phone alerts when something breaks
```

## Contents
Setup · Control panel · Family posting from anywhere · How the board decides · Rotation · Quiet hours · Content sources ·
Monitoring · Updates and backups · CLI · Home Assistant and Shortcuts · API · Adding a source

---

## Setup

**Before the board arrives:** request a Local API enablement token at vestaboard.com/local-api
(not instant). Everything runs against a virtual board until then.

**Get the code onto the Pi.** Everything runs on the Pi; nothing is installed on your computer.
Clone the repo to `/opt/vbhub` (or your fork, if you'll change things):
**[docs/git-setup.md](docs/git-setup.md)**. `.gitignore` keeps `.env`, `family.json`, the
database and backups out of git.

**On the Pi:**
```bash
cd /opt/vbhub && sudo ./scripts/install.sh      # venv, services, nightly backup timer, `vb` command
nano .env                                       # settings (see .env.example; every option is commented)
sudo systemctl restart vbhub
```
Then open **http://raspberrypi.local:8080/** on your phone and add it to your home screen.

**Connect the board (once):** `vb enable --host <board-ip> --token <enablement-token>`, paste
the three printed lines into `.env`, restart. Give the board a DHCP reservation on your router.

**Newer boards** show a ❤️ where older ones show °. If yours does, set `VBHUB_HEART_BOARD=true`
(° is dropped, so weather reads `28` not `28♥`; `{heart}` gives you a heart on purpose).

**White or black board:** `VBHUB_BOARD_COLOR=white` (the default; ours is white) or `black`. On a
white board, white and black tiles swap: every design that uses white as its contrasting tile
(checkerboards, stripes, borders, the neutral stock tile) shows black instead, and `{white}` typed in a
message comes out black. The panel and posting page draw the board in its real color.

## Control panel
The hub serves a control panel at `/`. It shows the board live, lets anyone write a message
and see it on the board as a draft before sending, shows what's coming up, turns sources
on and off, puts any source up on demand ("Show now"), sets how often the screen changes, pauses
the rotation, and controls quiet hours. It flags anything that's broken. With `VBHUB_TOKEN` set, each phone asks for
the token once.

## Family posting from anywhere
Family members post from any phone, on Wi-Fi or not, through a simple page at `/post`:
type a message, see it on a picture of the board with their name in their color, and send.
It installs to the home screen like an app, with no App Store involved.

Access goes through **Cloudflare Tunnel + Access** (free for a family; you need a domain):
nothing on your router is opened, everyone signs in with a one-time email code, and the hub
verifies Cloudflare's signature on every request so nobody can post as someone else.
Step-by-step setup: **[docs/cloudflare.md](docs/cloudflare.md)**.

`family.json` (start from `family.example.json`) lists who can sign in:
- **admin**: the full control panel (you, and a partner if they want it)
- **poster**: the posting page only; no settings, quiet hours or sources

House rules for posters (edit under `limits`):
- Posts are signed on the bottom row (a tile in their color, then `-ALEX`), so a message gets 5 rows.
- Normal priority; they stay up 10 minutes.
- 4 an hour, at least 2 minutes apart. A new post replaces your own waiting one.
- Waiting posts can be taken back.
- During quiet hours, posts wait for morning.
- Optional blocked words.

Pause someone with `"paused": true`. Edits apply without a restart.

## How the board decides what to show
| Priority | Used by |
|---|---|
| 100 urgent | your urgent messages, `#alert` calendar events, Home Assistant alerts (also shows during quiet hours) |
| 90–95 | your messages (default high), touchdowns, home runs, wins, "brisket is ready" |
| 70 | live Eagles game, last 15 min before kickoff |
| 40–50 | game-day morning effect, losses, workouts, family posts |
| 10 low | the rotation |

- At most one write per `VBHUB_MIN_INTERVAL` seconds (default 15; the flaps need time).
- A message can **hold** the board for a while; only equal or higher priority replaces it early.
  A hold can set a **floor** instead, so a touchdown celebration lets the live scoreboard follow
  it but keeps facts and weather out.
- **Transitions** (board firmware v4.0+): how the flaps change, named as in the Vestaboard app:
  **Classic** (all at once), **Wave** (left to right), **Drift** (right to left), **Curtain** (outside in),
  plus Row and Diagonal, which the app doesn't offer. The app's transition setting doesn't apply to
  messages sent over the Local API, so the hub sends its own with every message: set
  `VBHUB_TRANSITION=wave` and `VBHUB_TRANSITION_SPEED=gentle|fast` for everyday messages, and give some
  sources their own with `VBHUB_TRANSITION_FOR=family=curtain,weather=classic`. Choose one for a single
  message in the control panel's composer, with `vb send -t drift "Hi"`, or `"transition"` in the API.
  The big moments (touchdowns, the morning summary, alerts) keep their own quick transitions.
  `VBHUB_TRANSITIONS=false` turns them all off; if the board rejects them, the hub falls back to Classic.
- **Effects**: short multi-frame sequences for big moments. A routine update never erases a
  celebration that hasn't played yet.
- **Animations for the big moments only**: slot machine (kickoff, the smoker's "ready"),
  fireworks (touchdowns, home runs), confetti (wins, birthdays, milestones), typewriter (BBC top
  story) and dissolve (northern lights, tonight's sky). The hub sends a few frames about 2.5
  seconds apart, then the message. Local connection only; the cloud API's one-message-per-15-seconds
  limit means it skips straight to the message there. Try one: `vb send "HELLO" --animation confetti`,
  or `vb preview "HELLO" --animation fireworks` to see the frames without the board.
- Identical screens are never rewritten; failed writes retry.

## Rotation
Everyday content rotates on a **time-of-day playlist**, a new screen every 2½ minutes. Change that
in the control panel under **What rotates** ("New screen every … minutes"), or with
`vb rotation every 5`; it takes effect right away and survives restarts (`vb rotation every default`
goes back). A source with nothing to show (no cook going, no trip coming up) is skipped.
Defaults:

<!-- rotation table: made by python -m vbhub.docs -->
| Block | Sources (in order; a source listed twice comes round twice) |
|---|---|
| Weekend morning 07:00-10:00 (sat, sun) | Morning summary, Birthdays & holidays, Weather, Weather alerts, Sun & moon, Quote of the day, Eagles, Morning summary, Today's calendar, Italian word of the day, On this day, Activity rings, Trip, Fun facts, Art, Birthdays this month, 5-day forecast, BBC News, Dad joke, Good news, Air quality, Snow season, Home, Sensors |
| Weekend 10:00-22:00 (sat, sun) | Eagles, Birthdays & holidays, Weather, Weather alerts, Yankees, Smoker, Trivia, Fun facts, On this day, Activity rings, Today's calendar, Art, Countdowns, Quote of the day, Italian word of the day, Trip, Weather, Trivia, Northern lights, Birthdays this month, Birthdays next month, 5-day forecast, Delta One deals, Business class deals, BBC News, Coming up in the sky, Metro-North, Teams, Playoffs, Dad joke, New music, Tour dates, Movies, Overhead now, Lake temperature, Science, Good news, Teams, Home, Sensors, Earthquakes |
| Morning 06:00-09:00 | Morning summary, Birthdays & holidays, Quote of the day, Today's calendar, Weather, Weather alerts, Morning summary, Italian word of the day, Trip, Countdowns, Eagles, Markets, Sun & moon, Birthdays this month, 5-day forecast, BBC News, Air quality, Snow season, Gas prices, Good news, Dad joke, Home, Sensors |
| Day 09:00-17:00 | Weather, Weather alerts, Birthdays & holidays, BBC News, Fun facts, Trivia, On this day, Markets, Trip, Art, Quote of the day, Activity rings, Italian word of the day, Countdowns, Yankees, Trivia, Fun facts, On this day, Eagles, Sun & moon, Birthdays this month, Birthdays next month, 5-day forecast, Delta One deals, Business class deals, BBC News, Coming up in the sky, Metro-North, Teams, Air quality, Lake temperature, Snow season, Earthquakes, Gas prices, New music, Tour dates, Overhead now, Good news, Science, Playoffs, Sensors |
| Evening 17:00-22:00 | Eagles, Birthdays & holidays, Northern lights, Yankees, Smoker, Weather, Weather alerts, Trivia, Activity rings, Today's calendar, Fun facts, Art, On this day, Countdowns, Trip, Trivia, Sun & moon, Activity rings, Northern lights, Birthdays this month, 5-day forecast, Delta One deals, Business class deals, BBC News, Coming up in the sky, Metro-North, Teams, Playoffs, Teams, Air quality, Earthquakes, New music, Movies, Dad joke, Overhead now, Home, Sensors, Good news, Science |
| Any other time | Weather, Birthdays & holidays, Fun facts, Quote of the day, On this day, Countdowns, Today's calendar, Italian word of the day, Art, Birthdays this month, Birthdays next month, 5-day forecast, BBC News, Coming up in the sky, Teams, Playoffs, Air quality, Lake temperature, Earthquakes, New music, Tour dates, Movies, Dad joke, Good news, Science |
<!-- end of rotation table -->

Weather alerts and northern lights only show when there's something to show; a trivia question is
followed right away by its answer.

Customize with `rotation.json` (same shape as `DEFAULT` in `vbhub/rotation.py`): blocks with
`from`/`to`, optional `days`, and a `plugins` list (repeat a name to show it more often). `from` and
`to` can follow the sun at home instead of the clock: `"sunrise"`, `"sunset"`, or either with minutes
added or taken away, like `{"from": "sunset-30", "to": "22:00"}` for a block that starts half an hour
before dark all year. Sunrise and sunset are worked out on the Pi, so this needs no internet. A block
with a typo is skipped (and logged) rather than stopping the rotation.

## Quiet hours
`VBHUB_QUIET_HOURS=22:00-07:00` (blank turns it off). When quiet starts, the board **settles**
on tomorrow's calendar (`VBHUB_QUIET_SETTLE`: `calendar`, `blank`, `none`, or `text:GOOD NIGHT`)
and stays still. During quiet hours only these get through: urgent messages, sources in
`VBHUB_QUIET_ALLOW` (default `cli,web,plugin:nfl`, so your own messages and late Eagles games),
and the settle screen. Everything else waits for morning or expires. Messages from people and
other systems (family posts, Home Assistant, scripts) wait as the newest one from each sender, so the
morning shows "GARAGE CLOSED", not a backlog of every change overnight, and they're saved, so a
power cut or an update at 2 a.m. doesn't lose them. Anything that waited more than a day is dropped.
The panel and `vb quiet on|off|auto` can go quiet early or stay awake for one night.

## Content sources
Turn sources on in `VBHUB_PLUGINS`. Each has its settings in `.env.example`.

**morning** — the day at a glance on one screen, filled in priority order: greeting and date,
weather now and high/low, today's first events, a game today or last night's result, and the
nearest countdown (trip, an Eagles game this week, or a `#countdown` event). Lower lines drop
off on busy days; a game or countdown always beats a third calendar row. It borrows data from
the other sources you have on, so it adds no extra API calls, and skips any that fail. When
quiet hours end (or at `VBHUB_MORNING_AT` if they're off) it goes up with a wave and holds for
15 minutes; limit that to certain days with `VBHUB_MORNING_DAYS`. "Show now" works any time
(it says good afternoon or good evening as appropriate).

```
█ GOOD MORNING   DEC 1
18° LT SNOW       24/9
9:30A DENTIST
4P ALEX PRACTICE
█ EAGLES WON 24-17
EUROPE TRIP    17 DAYS
```

**occasions** — birthdays, anniversaries, holidays and alerts, from tags on family-calendar events:

| Tag | What the board does |
|---|---|
| `#birthday` | On the day: confetti and "HAPPY BIRTHDAY ALEX!" (all day in the rotation, and once with an effect after the morning summary). The week before: a countdown. A year in the description (`born 2008`) adds "ALEX TURNS 18". |
| `#anniversary` | Same idea: "HAPPY 25TH ANNIVERSARY" when the description has the year (`married 2001`). |
| `#holiday` | A themed screen on the day ("MERRY CHRISTMAS!" in red and green; Halloween, Thanksgiving, July 4th, New Year and others get their own colors) and a countdown the week before. |
| `#alert` | Shows the event as an urgent message at its start time; `#alert30` means 30 minutes before. All-day `#alert` events show when quiet hours end. Alerts get through quiet hours. |

**Holidays come automatically** from Google's public US holidays calendar, with no tags needed:
Christmas, Thanksgiving, July 4th, Halloween, New Year's, Valentine's Day, Memorial Day and the rest,
including observances like Groundhog Day. Drop any you don't want with `VBHUB_HOLIDAYS_EXCLUDE`
(comma-separated, matches part of the name, so `Daylight Saving` drops both "starts" and "ends").
A `#holiday` event on the family calendar takes precedence over Google's on the same day, so you can
customize the wording. Solemn days (Memorial Day, Good Friday) show without "Happy". Set
`VBHUB_HOLIDAYS_ICS_URL` blank to turn this off, or to another Google holiday calendar's address.

Make birthdays and anniversaries all-day events that repeat yearly, on the **family** calendar
(Google's built-in Birthdays calendar has no secret address, so the hub can't read it). Birthdays,
anniversaries and holidays also lead the morning summary that day. The calendar feed is cached
for 10 minutes and Google can lag edits, so add alerts well ahead of time. Set `VBHUB_ALERT_PUSH=true`
to also send alerts to your phone.

All calendar tags in one place: `#trip`, `#stay`, `#flight` (trip mode), `#countdown`, `#milestone`,
`#birthday`, `#anniversary`, `#holiday`, `#alert`/`#alertNN`, and `#private` (never shown).

**weather** — Open-Meteo, no key. Now, hi/lo, wind, precipitation, temperature-colored bar. Home
shows every other turn; in between, each place in `VBHUB_WEATHER_PLACES` (Duluth, as
`Duluth|46.7867|-92.1005`; separate several with `;`) and wherever the family calendar says you're
traveling: the current stop of a trip under way, or the first stop of one starting within a week.
Trip places get a blue tile before the name.

**nws** — weather alerts from the National Weather Service (free; US places only, so nothing while
you're in Europe). A new *warning* at home (winter storm, blizzard, extreme cold...) interrupts the
board once and goes to your phone; tornado, blizzard and other life-safety warnings get through
quiet hours (`VBHUB_NWS_URGENT`). Every active warning, watch and advisory for home, Duluth and US trip
places shows in the rotation until it ends.

```
█ WEATHER ALERTS
WINTER STORM WARNING
MINNEAPOLIS TIL FRI 6P
WINTER WX ADVISORY
DULUTH         TIL FRI 6A
```

**aurora** — northern lights for home and Duluth, from NOAA's Kp forecast (free). Duluth needs about Kp 5,
the Twin Cities about Kp 6 (worked out from latitude; override with `VBHUB_AURORA_KP=Duluth:4`). On
nights in range, an AURORA TONIGHT screen joins the evening rotation, with tonight's cloud cover for
each place. When it's actually happening after dark, a phone alert and a board alert, once a night
per place (during quiet hours only if `plugin:aurora` is in `VBHUB_QUIET_ALLOW`).

```
█ AURORA TONIGHT  KP 6
DULUTH             LIKELY
  CLEAR SKIES
MINNEAPOLIS   POSSIBLE
  CLOUDY
BEST 10P-2A LOOK NORTH
```

**word** — an Italian word or travel phrase of the day, with how to say it: 109 of them, heavy on
restaurants, trains and piazzas, the same one all day and none repeated until all have shown.

```
█ █ █ PAROLA DEL GIORNO

    DOV'E IL BAGNO?
  (DO-VEH EEL BAN-YO)
WHERE'S THE BATHROOM?
```

**trivia** — a question from the Open Trivia Database (free), then the answer on the next screen
(about 2½ minutes to think). Easy and medium only, no repeats, and only questions short
enough for the board. `VBHUB_TRIVIA_CATEGORY` picks a category (opentdb.com lists the numbers).

**sky** — sunrise, sunset, hours of daylight and how much that changed since yesterday (it starts
growing again after December 21), and the moon phase. On full-moon nights, a moon instead, with its
traditional name (the Cold Moon in December). The morning summary gets a sunrise/sunset line when
there's room. Moon phases are calculated on the Pi, accurate to a few minutes.

```
█ SUN & MOON     DEC 3       ███
SUNRISE          7:38A      █████  FULL MOON
SUNSET           4:32P     ███████ TONIGHT
DAYLIGHT        8H 49M     ███████
VS YESTERDAY   -1M 14S      █████  THE COLD
MOON   WANING CRESCENT       ███   MOON
```

**art** — color patterns for idle moments, no text: stripes, waves, checks, confetti, frames,
chevrons, snowfall and gradients in the colors of the season (Christmas, New Year's, deep winter,
Valentine's, St. Patrick's, spring, July 4th, summer, fall, Halloween, Thanksgiving). A new pattern
each time. `VBHUB_ART_THEME` pins one palette.

**calendar / countdown** — Google Calendar's *secret address in iCal format* (Settings → the
calendar → Integrate calendar). Tag events `#countdown` for big-digit countdowns, `#private`
to keep them off the board. Treat the address like a password.

**Milestones** are the big ones, like retirement: one all-day event tagged `#milestone`
("Retirement #milestone" on the day). They join the countdown rotation 1000 days out
(`VBHUB_MILESTONE_DAYS`), in violet, with the time to go spelled out underneath:

```
███ ███ ███
█ █ █   █ █ DAYS UNTIL
███ ███ █ █ RETIREMENT
█ █   █ █ █
███ ███ ███
 2 YRS 3 MOS 29 DAYS
```

Round numbers get a moment with an effect after the morning summary and a line in it: 1000 days,
every hundred, 2 years, 1 year, 50, 30, 10 and 1 day, and the day itself.

**facts** — favorite-things facts (Taylor Swift, Radiohead, Prince, the Eagles and the Yankees) from
`facts.json`; edit freely, re-read every time. If you keep your own `facts.json` in the hub's folder,
new bundled facts don't reach it; copy the ones you want from `vbhub/plugins/data/facts.json`.

**quote** — an inspiring quote of the day: the same one all day, a new one each morning, cycling
through all 40 before any repeats. Use your own list with a `quotes.json` in the hub's folder (same
shape as `vbhub/plugins/data/quotes.json`).

**onthisday** — from Wikipedia's free "On this day" feed. Two screens take turns: a moment from
history for today's date (a different one each time it comes around), and **born today**, listing the
five best-known people born on this date, ranked by how many people read their Wikipedia page last
month. Grim events (wars, disasters, deaths) are skipped; change the word list with
`VBHUB_ONTHISDAY_SKIP`.

```
█ ON THIS DAY    DEC 2      █ BORN TODAY     DEC 2
 IN 1804, NAPOLEON IS       BRITNEY SPEARS    1981
CROWNED EMPEROR OF THE      LUCY LIU          1968
 FRENCH IN NOTRE-DAME       ...
```

**health** — Apple Health activity rings and workout celebrations, sent by a Shortcut on each
person's iPhone (Apple doesn't let apps read a friend's shared Activity, so each phone sends its own).
In the rotation, a rings screen shows red, green and blue bars for Move, Exercise and Stand against each
person's goals, with the numbers and today's latest workout; it's skipped on days nobody has sent
anything. A new workout gets a confetti celebration with the streak, and closing all three rings gets
one too. Only people with a `health` entry in `family.json` appear, and each phone has its own key
(through Cloudflare, a service token), so it can only send that one person's numbers.
Setup, including the Shortcut: **[docs/health.md](docs/health.md)**. Test with
`vb event health person=Mom move=420 exercise=35 stand=9`.

```
TODAY   MOVE EXER STND
DAD     ███  ████ ██
         450   30    6
MOM     ████ ██   ███
         520   15    9
DAD: WALKING 2.1 MI 40M
```

**nfl** (Eagles by default; any team via `VBHUB_NFL_TEAM/RIVALS/LABEL`) — ESPN's public API
(unofficial). Off days rotate a countdown, NFC East standings, and "This week" for every
division team. Game day: GAME DAY screen with a checkerboard effect, then it owns the board
for the last 15 minutes. Live: score, clock, down and distance, possession, red zone; it
holds the board. Touchdown, field goal, and 2-point effects for the Eagles only. Win: green →
E-A-G-L-E-S → checkerboard. Loss: quiet final.

**mlb** (Yankees by default) — MLB's Stats API (public, not officially supported). Countdown
(including to Opening Day), AL East standings, today's division scores, and a live board with
bases, outs and count. Runs, home runs (with the batter's name) and grand slams get effects;
wins get the call you set in `VBHUB_MLB_WIN_CALL`. With 162 games, `VBHUB_MLB_LIVE=rotate`
(default) puts the live score in the rotation and only big moments interrupt; `hold` makes it
own the board like the Eagles; `off` keeps just finals and standings.

**stocks** — Finnhub (free key at finnhub.io): up to 5 symbols with green/red change tiles
and market status. Skipped on weekends unless `VBHUB_STOCKS_WEEKENDS=true`. Add your holdings as
`VBHUB_PORTFOLIO=AAPL:50,MSFT:20,...` (symbol:shares, up to 20) for a **my portfolio** screen:
today's change for the whole portfolio as a percentage (weighted by value), how many are up and down,
and the best and worst mover, followed by pages of your holdings' prices. The share counts stay in
`.env` on the Pi and the board never shows dollar amounts. No brokerage login is involved.

**smoker** — FireBoard thermometers (any number), MEATER, or anything that POSTs to `/events/smoker`.
For FireBoard, run `./scripts/setup-fireboard.sh` once: it signs in to get an API key (your password
isn't stored) and shows how each FireBoard's channels are read. Then name things in the FireBoard app:
the FireBoard itself ("Yoder", "Kitchen") is the title on the board, a channel called **Pit** (or
Ambient, Grill, Smoker, Oven) is pit temperature, and **Brisket 203** is a probe called BRISKET with a
203° target (alarm temperatures set in the app count as targets too). Rename probes between cooks
and the board follows within a minute. The FireBoard Spark (instant-read) is ignored by default
(`VBHUB_FIREBOARD_IGNORE`). Each FireBoard that's
reporting is its own cook, and the board alternates if both are going; idle ones are skipped. You get
pit and probe temps with a progress bar, a "BRISKET IS READY!" effect at target, and a pit
too-hot/too-cold alert after three bad readings (`VBHUB_SMOKER_PIT_LOW/HIGH`, or per FireBoard with
`VBHUB_SMOKER_PIT_RANGES=Yoder:200-300,Kitchen:300-450`). It stays within FireBoard's API limit of
17 calls per 5 minutes: one call a minute while cooking, covering every FireBoard.

**trip** — read from the family Google Calendar (the same secret address as `calendar`), so
whoever edits the shared calendar updates the board.
- **The trip:** one event tagged `#trip` spanning the dates, e.g. "Europe trip #trip", Dec 17–27.
- **Stops** inside those dates: an event tagged `#stay` ("Paris #stay"), an *all-day* event with a
  location ("Milan, Italy"), or a Gmail hotel booking ("Stay at Hotel X" with its address).
  Overlapping stays are trimmed so you "leave" when the next stop begins. Timed events with an
  address (dinners, tours) are not stops, and `#private` events are skipped as always.
- **Flights** from the day before to the day after: tagged `#flight`, or a flight number with a
  route ("DL 170 MSP-CDG"), or Gmail's automatic "Flight to Paris (AF 64)". The departure time is
  shown in the departure city's time zone.

- **Overlapping trips** (say, a kid away while you're on another trip): add a "who" tag to each
  trip's title, like `Chicago #trip #alex`, and the same tag to its stops and flights
  (`Chicago #stay #alex`, `AA 1234 MSP-ORD #alex`). Untagged stops and flights go to the trips
  without a who tag. Every trip that's under way or counting down rotates through the trip screen,
  labeled by name when more than one is under way, and each gets its own line in the morning summary.

Within 60 days (`VBHUB_TRIP_COUNTDOWN_DAYS`): countdown and the route with dates. During the trip:
where you are, local time there vs home, weather there, day N of M, and what's next; the flight on
travel days. A trip with no stops entered yet still gets its countdown. If the whole family is
traveling, this mostly entertains whoever is at the house, but the panel shows the board from
anywhere you can reach the Pi.

**teams** — any team ESPN covers: NHL, NBA, college football and basketball, soccer
(`VBHUB_TEAMS=hockey/nhl:MIN:green,...`). Each team's screen has its record, standing, last result
and next game; during a game it's the live score. A goal or touchdown interrupts with fireworks
and a win with confetti (basketball only interrupts for the win). `VBHUB_TABLES=soccer/eng.1` adds
league tables. **playoffs** — who's left and who plays when, only while a league is in its
postseason; series sports show the series, and college football shows only the CFP games.

**air** — the US AQI at home (Open-Meteo, no key). In the rotation from Moderate up, so clean-air
days don't take a turn; interrupts once a day at Unhealthy (`VBHUB_AIR_ALERT`).
**lake** — Lake Superior's surface temperature (NOAA GLERL's lake-wide average, year round) against
normal for the date, with the week's change. **snowfall** — the snow season so far vs normal and
last year, from the NWS daily climate report (`VBHUB_SNOW_STATION=MSP`), October through April.
**quakes** — significant earthquakes worldwide this week (USGS); M7+ or a tsunami alert interrupts.
**gas** — the week's average price for regular (EIA, free key), for the areas you list, with the
change from last week.

**releases** — new and announced albums, EPs and singles from `VBHUB_MUSIC_ARTISTS` (MusicBrainz,
no key); a new announcement interrupts once. **tours** — each artist's upcoming shows anywhere
Ticketmaster sells (North America, the UK and Ireland, most of Europe, Australia, New Zealand), and
"TOUR NEWS" when new dates appear (free Ticketmaster key). **movies** — what's opening this week
and what's popular in theaters (free TMDB key). **dadjoke** — the setup, then the punchline on the
next screen (icanhazdadjoke, no key).

**planes** — the nearest plane over the house: flight, route and altitude (OpenSky positions,
adsbdb routes, no key); skipped when the sky is empty. **homeassistant** — a HOME screen of the
entities you list, and an interrupt when one changes into a state you name
(`VBHUB_HA_ALERTS=cover.garage_door=open:GARAGE IS OPEN`). **goodnews** and **science** — a
headline from the Good News Network and from ScienceDaily, never the same one twice.

**ruuvi** — your Ruuvi sensors, read straight from the Ruuvi Gateway on your home network (its
`/history` page), so nothing goes through the cloud. Set `VBHUB_RUUVI_HOST` to the Gateway's address,
and if you turned on a bearer token in the Gateway's Access Settings, put it in `VBHUB_RUUVI_TOKEN`.
**Gateway somewhere else** (a cabin, another home)? Run `bash scripts/setup-ruuvi-cloud.sh` once instead:
it signs in to Ruuvi Cloud with the email you use in Ruuvi Station (Ruuvi emails a short code), sets
`VBHUB_RUUVI_SOURCE=cloud`, and lists your sensors. The board then reads Ruuvi Cloud every 5 minutes and
uses the names you gave the sensors in the app.
Name the sensors with `VBHUB_RUUVI_SENSORS=INSIDE=9C2C,GARAGE=1A2B,FREEZER=4F11`: the four characters
are the end of each sensor's default name in the Ruuvi Station app ("Ruuvi 9C2C"), and the screen
lists them in that order (five a page). Left blank, every sensor the Gateway hears shows under its
default name, which is a handy way to find the codes. Alerts: `VBHUB_RUUVI_ALERTS=FREEZER>10,GARAGE<32,BASEMENT>60%`
(temperatures in your weather units; `%` means humidity). A sensor out of range on two checks in a
row (a minute apart) gets a red tile on the screen, interrupts the board once and goes to your phone,
and you hear when it's back. A sensor not heard from for an hour (`VBHUB_RUUVI_SILENT_MINUTES`) gets
one phone alert. The morning summary gets a line for the first one or two sensors when there's room
(`VBHUB_RUUVI_MORNING` picks others). During quiet hours, phone alerts still arrive; the board waits
for morning unless you add `plugin:ruuvi` to `VBHUB_QUIET_ALLOW`.

```
█ SENSORS
INSIDE           68° 35%
GARAGE           31° 62%
█FREEZER         14°
BASEMENT    NO SIGNAL
```

**flights** — Delta One fares 1 to 9 months out (when Delta One sales are; close-in business fares
are the highest), from Google Flights through SerpApi (free key), on
three pages: **Asia** (Tokyo, Seoul, Shanghai, Manila), **Europe** (London, Paris, Amsterdam, Dublin,
Lisbon, Barcelona) and **the islands** (Maui, Honolulu, Kona; Delta doesn't fly to Fiji or Tahiti).
Change the cities with `VBHUB_FLIGHTS_ASIA`, `_EUROPE` and `_ISLANDS`; leave one blank to drop its
page. For each city it finds the three cheapest dates for a 7-night stay, at least a week apart,
then checks the actual flights on each and keeps the cheapest itinerary where every flight over three
hours is Delta One (Delta-operated and lie-flat); Delta's domestic First recliners, on most Hawaii
flights, are left out. Checking several dates matters because Google's cheapest calendar date is often
a partner flight. Each page lists its region's five cheapest cities, then the best deal of all, with
its route, dates and price level, back to back. Checks are spaced to stay inside your SerpApi plan
(every seven days for the thirteen cities on the free plan; `VBHUB_FLIGHTS_DATES_CHECKED=1` checks
every four days but finds fewer deals).
`VBHUB_FLIGHTS_DELTA_ONE=all` keeps only itineraries that are Delta One end to end, mostly nonstops.

**business** — the four cheapest business-class round trips from home to anywhere long-haul, on any
airline, from Google Travel Explore (the same SerpApi key). One screen: city, airline code, departure
date and round-trip price for a one-week stay in the next six months. It searches Europe, Asia and
South America (`VBHUB_BUSINESS_REGIONS`; add africa or oceania), one search each, and skips the US,
Canada, Mexico, Central America and the Caribbean. It takes 30 searches a month from your SerpApi plan
(`VBHUB_BUSINESS_SEARCHES`), checking every three days, and the Delta One deals get the rest (every
eight days instead of seven on the free plan).

```
█ BUSINESS FROM MSP
LISBON  TP MAR 3 $2140
DUBLIN  EI FEB 9 $2310
BOGOTA  AV APR 2 $2480
TOKYO   NH MAY 6 $3950
ANY AIRLINE   7 NIGHTS
```

## Monitoring
The hub checks the board every 5 minutes and tracks every source. After 3 failures in a row
(`VBHUB_ALERT_AFTER_FAILURES`) it sends a phone alert, and another when it recovers.
- **ntfy** (simplest): install the ntfy app, subscribe to a long random topic, set
  `VBHUB_NOTIFY_NTFY=https://ntfy.sh/<that-topic>`. Anyone who guesses the topic can read it,
  so make it unguessable.
- **Webhook**: `VBHUB_NOTIFY_WEBHOOK` gets `{"title","message"}` (e.g. a Home Assistant automation).

Smoker-ready and pit alerts use the same channels. Problems also show in the panel and `vb plugins`.

## Updates and backups
```bash
sudo /opt/vbhub/scripts/update.sh                       # on the Pi
ssh pi@raspberrypi.local sudo /opt/vbhub/scripts/update.sh     # from any computer, over SSH
```
It backs up, then lists the new commits and asks before installing them; with `VBHUB_UPDATE_TRUST`
set to your GitHub commit email, it refuses commits from anyone else. Then it pulls, reinstalls,
restarts, and checks `/health`. If the hub doesn't come back
healthy within 20 seconds, it rolls back to the previous version automatically.

The board's history (what went up, when) is kept for 90 days (`VBHUB_HISTORY_DAYS`).

Backups run nightly at 3:30 (`vbhub-backup.timer`) and before every update. Each one holds
everything needed to rebuild the Pi from a blank SD card: the hub's settings and data, the Pi's own
settings (Cloudflare tunnel, SSH and deploy keys, Wi-Fi, Google Drive connection, installed packages),
and `restore.sh`, which puts it all back with one command. The newest 30 are kept in `backups/`
(`VBHUB_BACKUP_KEEP`, 0 = all), readable only by you since they contain keys. Run one anytime with
`.venv/bin/vbhub-backup`.

**Off-Pi copies on Google Drive**, encrypted on the Pi before upload and kept forever: run
`./scripts/setup-gdrive.sh` once. Setup, checking and restoring:
**[docs/backups.md](docs/backups.md)**. The panel flags it if uploads stop working.

## CLI
```bash
vb "Dinner at 7"                         # high priority, held 30 min
vb send "Back in 10" --hold 10m -p urgent
vb send -l "{green} LINE ONE" -l "LINE TWO" --align left
vb send -t curtain --speed fast "Dinner's ready"   # transition: classic|wave|drift|curtain|row|diagonal
vb preview "Will this fit?"              # local render, no hub needed
vb status · vb queue · vb history -n 20 · vb release · vb clear · vb blank
vb show nfl                              # put a source up now
vb plugins [--enable X | --disable X]
vb rotation [pause|resume|next]
vb rotation every 5                      # a new screen every 5 minutes ("default" to undo)
vb quiet [on|off|auto]
vb event health person=Mom move=420 exercise=30 workout_type=Yoga workout_minutes=30
```
Color tiles: `{red} {orange} {yellow} {green} {blue} {violet} {white} {black} {filled} {heart}`.

## Home Assistant and Shortcuts
**Apple Shortcut** (iPhone or Mac; nothing to install): *Ask for Input* → *Get Contents of URL*
(POST `http://raspberrypi.local:8080/message`, header `Authorization: Bearer <token>`, JSON `text`).
The `vb` command runs on the Pi; use it there or over `ssh pi@raspberrypi.local`.

**Home Assistant:**
```yaml
rest_command:
  vestaboard:
    url: "http://raspberrypi.local:8080/message"
    method: POST
    headers: { authorization: !secret vbhub_auth }     # "Bearer <token>"
    content_type: "application/json"
    payload: >
      {{ {"text": text, "priority": priority | default("high"),
          "hold_seconds": hold | default(1800), "source": "home-assistant"} | to_json }}
```

**Activity rings and workouts:** each person's iPhone runs a Shortcut that sends their own Apple
Health numbers; step by step in **[docs/health.md](docs/health.md)**.

## API
| Method | Path | Purpose |
|---|---|---|
| POST | `/message` · `/preview` | `{text \| lines \| grid, priority, hold_seconds, ttl_seconds, key, align, valign, animation, transition, transition_speed}` |
| POST | `/events/{plugin}` | push data (`health`, `smoker`) |
| GET | `/status` · `/queue` · `/history` | board state |
| DELETE | `/queue` · `/queue/{id}` | clear / cancel |
| POST | `/release` · `/blank` | end hold · blank the board |
| GET/POST | `/plugins` · `/plugins/{n}/enable\|disable\|show` | sources |
| GET/POST | `/rotation` · `/rotation/pause\|resume\|next` · `/rotation/dwell` `{minutes}` | rotation |
| GET/POST | `/quiet` `{mode: auto\|quiet\|awake}` | quiet hours |
| GET | `/health` (no auth) · `/health/detail` | monitoring |
| GET/POST/DELETE | `/family/me` · `/family/preview` · `/family/post` · `/family/post/{id}` | family posting (any signed-in member) |

Settings endpoints need an admin (the local token on your network, or an admin signed in
through Cloudflare). Interactive docs at `/docs`.

## Adding a source
```python
from ..options import Opt
from .base import Plugin, Screens

class MyPlugin(Plugin):
    name = "mine"
    title = "My source"                       # what the control panel calls it
    about = "One line for .env.example"
    options = [Opt("mine_city", "Duluth", "Which city to show")]   # VBHUB_MINE_CITY, typed and checked

    async def build(self):          # rotation content: str, list of rows, 6x22 grid, Message, Screens, or None
        data = await self.fetch_json("https://...", ttl=600)
        return Screens(["PAGE ONE"], ["PAGE TWO"])     # pages that belong together play back to back
    async def watch(self):          # optional: return a Message when something can't wait
        ...
```
Register it in `vbhub/plugins/__init__.py`, add it to `VBHUB_PLUGINS` and a rotation block, then run
`python -m vbhub.docs` to add its settings to `.env.example` (the tests fail until you do). Use
`self.now()` for the time, `self.next_turn()` to take turns between screens, and the helpers in
`vbhub/fmt.py` for dates and times, so every screen writes them the same way.

**Settings with a typo** don't stop the hub: a source whose setting can't be read stays off and shows
red in the control panel with the setting's name and what's wrong; the rest of the board carries on.

## Keeping secrets safe
`.env` holds the calendar's secret address and your API keys; `family.json` holds family emails.
What the hub does for you:
- **Requires a token on your network.** `install.sh` generates a random `VBHUB_TOKEN`; the hub
  warns at startup if it's ever blank. Tokens are compared in constant time.
- **Refuses DNS rebinding.** Local requests must name the hub by IP, `localhost`, or a `.local` name
  (add others to `VBHUB_ALLOWED_HOSTS`), so a malicious web page can't reach it through your browser.
- **Refuses cross-site writes.** Changes coming from another site's page are rejected.
- **Strict browser policy.** The panel and post page run no inline scripts and can't be framed;
  a content security policy blocks injected scripts even if a bug ever let text through.
- **Input limits.** Request bodies, messages, lines, and event payloads are capped; source names
  are validated so nobody can make a post look like it came from a family member or a plugin.
- **Verified Cloudflare identity.** Signatures, audience, issuer and expiry are checked on every
  request (patched PyJWT ≥ 2.15.1); a flood of fake key IDs can't trigger more than one key
  download a minute.
- **Never echoes secrets.** Logs, the control panel, and phone alerts reduce any URL to its host
  (`https://calendar.google.com/…`) and blank out `token=`/`key=` values. The HTTP library's
  per-request logging, which would print the full calendar address, is turned off.
- **Locked-down files.** `install.sh` makes `.env` and `family.json` readable only by the hub's user;
  backups are created the same way. `.gitignore` keeps both out of your repo.
- **Sandboxed service.** systemd runs the hub with write access to its own folder only, no
  privilege escalation, and no access to home directories, devices, or kernel settings.
- **Narrow keys.** The calendar address can only read that one calendar, and Cloudflare Access
  never gives the hub a password.

**Security checks:** `./scripts/audit.sh` checks every dependency against known-vulnerability
databases (pip-audit) and scans the code for risky patterns (bandit). `update.sh` runs it after
every update and tells you if something turns up. Run it monthly too; new advisories appear
for old versions. The test suite includes the attacks from the original review
(`tests/test_security.py`) so they stay fixed.

What's on you (15 minutes, once):
- Change the Pi's default password and use SSH keys (`ssh-copy-id`), then turn off password logins.
- `sudo apt install unattended-upgrades` so security updates install themselves.
- Never forward SSH or port 8080 on your router; use Tailscale or the Cloudflare link instead.
- Treat backup files like the `.env` they contain. The Google Drive copies are encrypted on the Pi
  first; keep the encryption password in your password manager.
- If you think the calendar address leaked, Google Calendar → Settings → Family → Integrate calendar →
  **Reset**, then paste the new address into `.env`. Same idea for Finnhub (regenerate the key)
  and the hub token.

## Tests
`pip install -e ".[dev]" && pytest`

**Golden screens** (a safety net for refactoring): `VBHUB_GOLDEN=record pytest` writes down every
screen the tests produce; after a change, `VBHUB_GOLDEN=check pytest` fails any test whose screens
came out different, with a diff. See `tests/golden.py`.
