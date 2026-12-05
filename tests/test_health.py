"""Apple Health: keys and service tokens, rings, workouts, streaks and celebrations."""
import asyncio
import datetime as dt
import json
import time

import jwt
import pytest
from fastapi.testclient import TestClient
from test_family import AUD, KEY, TEAM, cf_http, token

from vbhub.api import create_app
from vbhub.config import Settings
from vbhub.drivers import VirtualDriver
from vbhub.plugins.health import (
    HealthPlugin,
    clean_type,
    distance_of,
    minutes_of,
    rings_rows,
)
from vbhub.render import grid_to_text, render_lines, to_ascii
from vbhub.store import Store


def test_health_streaks_and_dedupe():
    s = Settings(plugins=["health"])
    p = HealthPlugin(s, None, Store(":memory:"))
    ev = lambda **kw: asyncio.run(p.handle_event({"person": "Jordan", **kw}))
    assert ev(minutes="5", date="2026-11-29") is None                 # below threshold
    first = ev(minutes="42 min", type="HKWorkoutActivityTypeRunning", date="2026-11-30")
    assert "42 MIN RUNNING" in grid_to_text(render_lines(first).grid)
    assert ev(minutes=42, date="2026-11-30") is None                  # already celebrated
    more = ev(minutes=60, date="2026-11-30")                          # more today: celebrate again
    assert "STREAK" not in grid_to_text(render_lines(more).grid)
    nxt = ev(minutes=30, type="Yoga", date="2026-12-01")
    assert "2 DAY STREAK" in grid_to_text(render_lines(nxt).grid)
    assert ev(minutes=20, date="2026-12-05") is not None              # gap resets streak
    assert clean_type("TraditionalStrengthTraining") == "TRADITIONAL STRENGTH TRAINING"


def test_health_event_endpoint():
    s = Settings(driver="virtual", min_interval=0.01, plugins=["health"])
    d = VirtualDriver(echo=False)
    with TestClient(create_app(s, driver=d, store=Store(":memory:"))) as c:
        r = c.post("/events/health", json={"person": "Jordan", "minutes": 35, "type": "Cycling"})
        assert r.status_code == 200 and r.json()["queued"]
        assert c.post("/events/health", json={"minutes": 35}).status_code == 422
        assert c.post("/events/weather", json={}).status_code == 404
        time.sleep(0.2)
        assert "JORDAN" in grid_to_text(d.grid) or "JORDAN" in to_ascii(d.grid)


HEALTH_AUD = "health-aud-456"


MER_KEY = "mer-health-key-0123456789abcdef"


DAD_KEY = "dad-health-key-0123456789abcdef"


def service_token(client_id, aud=HEALTH_AUD):
    now = int(time.time())
    return jwt.encode({"common_name": client_id, "aud": [aud], "iss": f"https://{TEAM}", "iat": now,
                       "exp": now + 3600, "email": ""}, KEY, algorithm="RS256", headers={"kid": "k1"})


@pytest.fixture
def hub(tmp_path, monkeypatch):
    (tmp_path / "family.json").write_text(json.dumps({"people": [
        {"email": "dad@example.com", "name": "DAD", "role": "admin",
         "health": {"key": DAD_KEY, "service_token": "dad-id.access", "goals": {"move": 600}}},
        {"email": "mer@example.com", "name": "Mom", "role": "admin",
         "health": {"key": MER_KEY, "service_token": "MER-ID.access"}},
        {"email": "alex@example.com", "name": "Alex"},
    ]}))
    monkeypatch.setenv("VBHUB_FAMILY_FILE", str(tmp_path / "family.json"))
    monkeypatch.setenv("VBHUB_CF_TEAM_DOMAIN", TEAM)
    monkeypatch.setenv("VBHUB_CF_AUD", AUD)
    monkeypatch.setenv("VBHUB_CF_HEALTH_AUD", HEALTH_AUD)
    monkeypatch.setenv("VBHUB_QUIET_HOURS", "")
    s = Settings(driver="virtual", min_interval=0.01, token="local-secret-token-123", plugins=["health"])
    app = create_app(s, driver=VirtualDriver(echo=False), store=Store(":memory:"), background=False, http=cf_http([]))
    with TestClient(app) as c:
        yield c, app.state.plugins["health"]


def test_health_key_posts_only_its_own_data(hub):
    c, plugin = hub
    r = c.post("/events/health", headers={"Authorization": f"Bearer {MER_KEY}"},
               json={"person": "DAD", "move": 420, "exercise": 12, "stand": 7})      # tries to post as DAD
    assert r.status_code == 200
    people = {p["name"]: p for p in plugin.today_people()}
    assert set(people) == {"MOM"} and people["MOM"]["move"] == 420                   # filed under Mom
    for method, path in [("get", "/status"), ("get", "/family/me"), ("post", "/message")]:
        assert getattr(c, method)(path, headers={"Authorization": f"Bearer {MER_KEY}"}).status_code in (401, 403)
    assert c.post("/events/smoker", headers={"Authorization": f"Bearer {MER_KEY}"}, json={}).status_code in (401, 403)
    assert c.post("/events/health", headers={"Authorization": "Bearer wrong-key-0123456789abcd"},
                  json={"move": 1}).status_code == 401


def test_service_token_through_cloudflare(hub):
    c, plugin = hub
    cfh = lambda cid, aud=HEALTH_AUD: {"Cf-Access-Jwt-Assertion": service_token(cid, aud), "Cf-Ray": "x"}
    assert c.post("/events/health", headers=cfh("mer-id.access"), json={"exercise": 31}).status_code == 200
    assert plugin.today_people()[0]["name"] == "MOM"
    assert c.post("/events/health", headers=cfh("stranger.access"), json={"exercise": 5}).status_code == 403
    assert c.post("/events/health", headers=cfh("mer-id.access", AUD), json={"exercise": 5}).status_code == 403
    assert c.get("/family/me", headers=cfh("mer-id.access")).status_code == 403          # Health only
    # a person's sign-in that somehow came through the Health app isn't a family sign-in
    mixed = {"Cf-Access-Jwt-Assertion": token("dad@example.com", aud=HEALTH_AUD), "Cf-Ray": "x"}
    assert c.get("/status", headers=mixed).status_code == 403
    # family members signed in with email can't post Health data unless they're admins
    alex = {"Cf-Access-Jwt-Assertion": token("alex@example.com"), "Cf-Ray": "x"}
    assert c.post("/events/health", headers=alex, json={"move": 5}).status_code == 403


def test_admin_can_post_for_anyone_and_rings_never_shrink(hub):
    c, plugin = hub
    auth = {"Authorization": "Bearer local-secret-token-123"}
    c.post("/events/health", headers=auth, json={"person": "DAD", "move": 300, "exercise": 20})
    c.post("/events/health", headers=auth, json={"person": "DAD", "move": 250, "stand": 4})   # late, smaller send
    g = plugin.today_people()[0]
    assert (g["move"], g["exercise"], g["stand"]) == (300, 20, 4) and g["goals"]["move"] == 600


def test_new_workout_celebrates_once_with_streak(hub):
    _, plugin = hub
    ev = lambda **kw: asyncio.run(plugin.handle_event({"person": "MOM", **kw}))
    yday = (plugin.today() - dt.timedelta(days=1)).isoformat()
    ev(exercise=25, date=yday)
    first = ev(exercise=42, workout_type="HKWorkoutActivityTypeRunning", workout_minutes="0:42:10",
               workout_distance="5.12 mi", workout_end="6:15 PM")
    text = grid_to_text(render_lines(first).grid)
    assert "42 MIN RUNNING" in text and "2 DAY STREAK" in text
    assert ev(exercise=42, workout_type="Running", workout_minutes=42, workout_end="6:15 PM") is None   # same one
    assert ev(workout_type="Walking", workout_minutes=5, workout_end="7:00 PM") is None                # too short


def test_closing_all_rings_celebrates_once(hub):
    _, plugin = hub
    ev = lambda **kw: asyncio.run(plugin.handle_event({"person": "MOM", **kw}))
    assert ev(move=499, exercise=30, stand=12) is None
    done = ev(move=510)
    assert "ALL THREE RINGS" in grid_to_text(render_lines(done).grid)
    assert ev(move=700) is None


def test_rings_screen(hub):
    c, plugin = hub
    assert asyncio.run(plugin.build()) is None                       # nobody has sent anything today
    asyncio.run(plugin.handle_event({"person": "DAD", "move": 450, "exercise": 30, "stand": 6}))
    asyncio.run(plugin.handle_event({"person": "MOM", "move": 520, "exercise": 15,
                                     "workout_type": "Yoga", "workout_minutes": 15}))
    rows = to_ascii(asyncio.run(plugin.build())).splitlines()[1:-1]
    rows = [r[1:-1] for r in rows]
    assert rows[0].startswith("TODAY") and "MOVE EXER STND" in rows[0]
    assert rows[1].startswith("DAD") and rows[3].startswith("MOM")
    assert "450" in rows[2] and "520" in rows[4]
    assert "MOM: YOGA" in rows[5] and rows[5].rstrip().endswith("15M")
    grid = asyncio.run(plugin.build())
    assert grid[1][8:12] == [63, 63, 63, 0]                          # 450 of 600: three red tiles
    assert grid[1][13:17] == [66] * 4                                # exercise closed: four green


def test_parsing_helpers():
    assert minutes_of("0:42:10") == pytest.approx(42.17, 0.01)
    assert minutes_of("1 hr 5 min") == 65 and minutes_of("2520") == 42 and minutes_of(42) == 42
    assert minutes_of("2520 s") == 42 and minutes_of("") == 0
    assert distance_of("5.12 mi") == "5.1 MI" and distance_of("10.0 km") == "10 KM" and distance_of("") == ""
    rows = rings_rows([{"name": "AVERYLONGNAME", "goals": {"move": 1, "exercise": 1, "stand": 1},
                        "move": 1, "exercise": None, "stand": 0, "workout": None}])
    assert all(len(r.replace("{red}", "R").replace("{green}", "G").replace("{blue}", "B")) <= 22 for r in rows)
    one = rings_rows([{"name": "DOOD", "goals": {"move": 500, "exercise": 30, "stand": 12},
                       "move": 1178, "exercise": 97, "stand": 9, "workout": None}])
    assert one[3] == "        CALS MINS  HRS" and len(one) == 4      # units under the numbers
