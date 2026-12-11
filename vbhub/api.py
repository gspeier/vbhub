"""REST API + control panel. Every client (CLI, panel, Mac, Home Assistant) goes through here."""
from __future__ import annotations

import asyncio
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import httpx
from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from . import __version__, charset, effects, options
from .access import AccessDenied, Gatekeeper, Identity
from .family import FamilyBoard, PostRefused
from .config import Settings
from .drivers import build_driver
from .fmt import USER_AGENT
from .monitor import Health, Monitor, Notifier
from .plugins import REGISTRY, run_watch, to_message
from .quiet import QuietHours
from .render import RenderError, blank_grid, render_lines, render_text, to_ascii, validate_grid
from .rotation import Rotator
from .options import SettingError
from .scheduler import PRIORITIES, Message, Scheduler, parse_priority
from .store import Store

log = logging.getLogger("vbhub.api")
WEB = Path(__file__).parent / "web"
PANEL = WEB / "index.html"
STATIC = {"board.js": "text/javascript", "panel.js": "text/javascript", "post.js": "text/javascript", "icon.svg": "image/svg+xml", "icon-192.png": "image/png",
          "icon-512.png": "image/png", "apple-touch-icon.png": "image/png",
          "manifest.webmanifest": "application/manifest+json", "post.webmanifest": "application/manifest+json"}


SOURCE_PATTERN = r"^[a-z0-9][a-z0-9:_-]{0,39}$"
RESERVED_SOURCES = ("family:", "plugin:", "event:", "quiet:", "web:")
MAX_BODY = 64 * 1024

CSP = ("default-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data:; "
       "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


class SecurityMiddleware(BaseHTTPMiddleware):
    """Body-size cap, cross-site request refusal, and protective response headers."""

    async def dispatch(self, request, call_next):
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            try:
                size = int(request.headers.get("content-length") or 0)
            except ValueError:
                size = MAX_BODY + 1
            if size > MAX_BODY:
                return JSONResponse({"detail": "request too large"}, status_code=413)
            origin = request.headers.get("origin")
            if origin and origin != "null":
                from urllib.parse import urlsplit
                if urlsplit(origin).netloc.lower() != (request.headers.get("host") or "").lower():
                    return JSONResponse({"detail": "cross-site request refused"}, status_code=403)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers.setdefault("Content-Security-Policy", CSP)
            response.headers.setdefault("Cache-Control", "no-store")
        return response


class MessageIn(BaseModel):
    text: str | None = Field(default=None, max_length=1000)
    lines: list[str] | None = Field(default=None, max_length=6)
    grid: list[list[int]] | None = Field(default=None, max_length=6)
    align: Literal["left", "center", "right"] = "center"
    valign: Literal["top", "middle", "bottom"] = "middle"
    priority: int | str = "normal"
    hold_seconds: float | None = None   # None -> server default for manual messages
    ttl_seconds: float | None = None
    key: str | None = Field(default=None, max_length=60)
    source: str = Field(default="api", pattern=SOURCE_PATTERN)
    strict: bool = False
    animation: Literal["slot_machine", "confetti", "fireworks", "typewriter", "dissolve"] | None = None
    transition: Literal["classic", "wave", "drift", "curtain", "row", "diagonal"] | None = None   # None = the default
    transition_speed: Literal["gentle", "fast"] | None = None


class FamilyPostIn(BaseModel):
    text: str = Field(max_length=300)
    align: Literal["left", "center", "right"] = "center"


class DwellIn(BaseModel):
    minutes: float | None = Field(default=None, gt=0, le=240)   # None = back to the default


class QuietIn(BaseModel):
    mode: Literal["auto", "quiet", "awake"]


def asset_version() -> str:
    """Fingerprint of the page files. Changes whenever an install changes the pages."""
    import hashlib
    h = hashlib.sha256()
    for name in sorted(list(STATIC) + ["index.html", "post.html"]):
        path = WEB / name
        if path.exists():
            h.update(name.encode() + path.read_bytes())
    return h.hexdigest()[:10]


def versioned(html: str, version: str) -> str:
    """Point the page at /static/x?v=<version> so browsers fetch new files after an update."""
    html = re.sub(r'(/static/[\w.-]+)(?=["\'])', rf"\1?v={version}", html)
    return html.replace('<html lang="en">', f'<html lang="en" data-v="{version}">', 1)


def _render(body: MessageIn):
    if body.source.startswith(RESERVED_SOURCES):
        raise HTTPException(422, "that source name is reserved for the hub's own posts")
    if body.lines and any(len(x) > 100 for x in body.lines):
        raise HTTPException(422, "each line must be 100 characters or fewer")
    given = [x is not None for x in (body.text, body.lines, body.grid)]
    if sum(given) != 1:
        raise HTTPException(422, "provide exactly one of: text, lines, grid")
    try:
        if body.text is not None:
            r = render_text(body.text, body.align, body.valign, strict=body.strict)
            return r.grid, r.warnings
        if body.lines is not None:
            r = render_lines(body.lines, body.align, body.valign, strict=body.strict)
            return r.grid, r.warnings
        return validate_grid(body.grid), []
    except RenderError as e:
        raise HTTPException(422, str(e)) from None


def create_app(settings: Settings | None = None, driver=None, store: Store | None = None,
               background: bool = True, run_plugins: bool | None = None,
               http: httpx.AsyncClient | None = None) -> FastAPI:
    if run_plugins is not None:   # backward-compatible name
        background = run_plugins
    settings = settings or Settings.from_env()
    charset.configure(settings.heart_board, settings.board_color == "white")
    driver = driver or build_driver(settings)
    store = store if store is not None else Store(settings.db_path, settings.get("history_days"))
    http = http or httpx.AsyncClient(headers={"User-Agent": USER_AGENT})

    scheduler = Scheduler(driver, store, min_interval=settings.min_interval)
    quiet = QuietHours.from_settings(settings)
    scheduler.quiet = quiet
    scheduler.restore()            # messages that were waiting when the hub last stopped
    health = Health(fail_threshold=settings.get("alert_after_failures"))
    notifier = Notifier(settings, http)
    remote = settings.get("backup_remote")
    backup_status = Path(settings.get("backup_dir")) / "last-upload.json" if remote else None
    monitor = Monitor(health, notifier, driver, scheduler, interval=settings.get("monitor_interval"),
                      backup_status=backup_status)

    # A source whose settings can't be read stays off and shows red in the panel, with the reason;
    # everything else carries on. (Before, one typo in .env stopped the whole hub.)
    plugins, broken = {}, {}
    for name in settings.plugins:
        cls = REGISTRY.get(name)
        if not cls:
            log.error("unknown plugin %r (available: %s)", name, ", ".join(REGISTRY))
            broken[name] = f"there's no source called {name!r}; check VBHUB_PLUGINS"
            continue
        bad = options.problems([o.name for o in cls.options])
        try:
            if bad:
                raise SettingError("; ".join(bad))
            plugins[name] = cls(settings, http, store)
        except Exception as e:  # noqa: BLE001
            broken[name] = str(e) if isinstance(e, SettingError) else f"{type(e).__name__}: {e}"
            log.error("plugin %s is off: %s", name, broken[name])
            continue
        plugins[name].notifier = notifier
    for name, why in broken.items():
        health.broken(name, why)
    if settings.problems:
        health.broken("settings", "; ".join(settings.problems))
    for p in plugins.values():
        p.peers = {n: plugins[n] for n in p.uses if n in plugins}
    rotator = Rotator(settings, scheduler, plugins, quiet, store, health)
    gate = Gatekeeper(settings, http)
    if "health" in plugins:
        plugins["health"].family = gate.family          # whose rings to show, and their goals
    family = FamilyBoard(scheduler, store, gate.family, quiet)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        tasks = [asyncio.create_task(scheduler.run(), name="scheduler")]
        if background:
            tasks.append(asyncio.create_task(rotator.run(), name="rotation"))
            tasks.append(asyncio.create_task(monitor.run(), name="monitor"))
            for name, p in plugins.items():
                if p.has_watch:
                    tasks.append(asyncio.create_task(run_watch(p, scheduler, health), name=f"watch:{name}"))
        try:
            yield
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    app = FastAPI(title="vbhub", version=__version__, lifespan=lifespan)
    app.add_middleware(SecurityMiddleware)
    if not settings.token:
        log.warning("VBHUB_TOKEN is not set: anyone on your network can control the board. "
                    "Set one in .env (install.sh generates one for you).")
    app.state.__dict__.update(scheduler=scheduler, driver=driver, rotator=rotator, quiet=quiet,
                              health=health, plugins=plugins, monitor=monitor)

    async def anyone(request: Request, authorization: str | None = Header(default=None)) -> Identity:
        try:
            return await gate.identify(request.headers, authorization)
        except AccessDenied as e:
            raise HTTPException(e.status, str(e)) from None

    async def who(person: Identity = Depends(anyone)) -> Identity:
        if person.role == "health":
            raise HTTPException(403, "this key can only send Health data")
        return person

    async def admin(person: Identity = Depends(who)) -> Identity:
        if not person.is_admin:
            raise HTTPException(403, "this account can post to the board but not change settings")
        return person

    guarded = [Depends(admin)]

    # ---- panel & health ----------------------------------------------------
    version = asset_version()

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def panel():
        return versioned(PANEL.read_text(), version)

    @app.get("/post", response_class=HTMLResponse, include_in_schema=False)
    async def post_page():
        return versioned((WEB / "post.html").read_text(), version)

    @app.get("/static/{name}", include_in_schema=False)
    async def static(name: str):
        if name not in STATIC:
            raise HTTPException(404)
        # Safe to cache for a long time: the pages ask for ?v=<version>, which changes on every update.
        return FileResponse(WEB / name, media_type=STATIC[name], headers={"Cache-Control": "public, max-age=604800"})

    # ---- family posting (any signed-in family member) ---------------------
    def _refused(e: PostRefused):
        return HTTPException(e.status, str(e))

    @app.get("/family/me")
    async def family_me(person: Identity = Depends(who)):
        return {**family.me(person), "asset_version": version, "board_color": settings.board_color,
                "heart_board": settings.heart_board}

    @app.post("/family/preview")
    async def family_preview(body: FamilyPostIn, person: Identity = Depends(who)):
        try:
            grid, warnings = family.preview(person, body.text, body.align)
        except PostRefused as e:
            raise _refused(e) from None
        return {"grid": grid, "warnings": warnings}

    @app.post("/family/post")
    async def family_post(body: FamilyPostIn, person: Identity = Depends(who)):
        try:
            msg = family.post(person, body.text, body.align)
        except PostRefused as e:
            raise _refused(e) from None
        return {"id": msg.id, **family.status_of(msg)}

    @app.delete("/family/post/{msg_id}")
    async def family_cancel(msg_id: str, person: Identity = Depends(who)):
        if not family.cancel(person, msg_id):
            raise HTTPException(404, "no waiting post of yours with that id")
        return {"cancelled": msg_id}

    @app.get("/health")
    async def health_check():
        return {"ok": True, "driver": driver.name, "problems": health.problems}

    @app.get("/health/detail", dependencies=guarded)
    async def health_detail():
        return {"problems": health.problems, "components": health.summary(),
                "notifications": notifier.enabled}

    # ---- messages ----------------------------------------------------------
    @app.post("/preview", dependencies=guarded)
    async def preview(body: MessageIn):
        grid, warnings = _render(body)
        return {"grid": grid, "preview": to_ascii(grid), "warnings": warnings}

    @app.post("/message", dependencies=guarded)
    async def post_message(body: MessageIn):
        grid, warnings = _render(body)
        try:
            priority = parse_priority(body.priority)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        hold = settings.default_hold if body.hold_seconds is None else body.hold_seconds
        msg = scheduler.submit(Message(grid=grid, priority=priority, hold_seconds=hold,
                                       ttl_seconds=body.ttl_seconds, key=body.key, source=body.source,
                                       animation=body.animation,
                                       transition=effects.style(body.transition, body.transition_speed)))
        waiting = quiet.active() and not quiet.allows(msg)
        return {"id": msg.id, "position": scheduler.position(msg.id), "warnings": warnings,
                "grid": grid, "preview": to_ascii(grid), "waiting_for_quiet_hours": waiting}

    @app.post("/blank", dependencies=guarded)
    async def blank():
        msg = scheduler.submit(Message(grid=blank_grid(), priority=PRIORITIES["high"], source="api:blank",
                                       hold_seconds=settings.default_hold, summary="(blank)"))
        return {"id": msg.id}

    @app.post("/events/health")
    async def health_event(payload: dict = Body(default_factory=dict), person: Identity = Depends(anyone)):
        """Apple Health numbers. A Health key or service token can post only for its own person,
        whatever name the Shortcut sends; admins (the CLI, the home token) can post for anyone."""
        if person.role == "health":
            payload = {**payload, "person": person.name}
        elif not person.is_admin:
            raise HTTPException(403, "this account can't send Health data")
        return await event("health", payload)

    @app.post("/events/{name}", dependencies=guarded)
    async def event(name: str, payload: dict = Body(default_factory=dict)):
        if len(str(payload)) > 8000:
            raise HTTPException(413, "event payload too large")
        plugin = plugins.get(name)
        if not plugin or not plugin.accepts_events:
            raise HTTPException(404, f"no enabled plugin {name!r} accepts events")
        try:
            out = await plugin.handle_event(payload)
        except (ValueError, KeyError, TypeError) as e:
            raise HTTPException(422, f"bad payload: {e}") from None
        if out is None:
            return {"queued": False}
        if isinstance(out, Message):
            msg = to_message(out, name)
        else:
            msg = to_message(out, name, priority=plugin.event_priority)
            msg.hold_seconds = plugin.event_hold
        msg.key, msg.source = msg.key or f"event:{name}", f"event:{name}"
        scheduler.submit(msg)
        return {"queued": True, "id": msg.id, "position": scheduler.position(msg.id), "preview": to_ascii(msg.grid)}

    # ---- board state -------------------------------------------------------
    @app.get("/status")
    async def status(person: Identity = Depends(admin)):
        s = scheduler.status()
        if s["current"]:
            s["current"]["preview"] = to_ascii(s["current"]["grid"])
        s["rotation"] = rotator.status()
        s["problems"] = health.problems
        s["heart_board"] = settings.heart_board
        s["board_color"] = settings.board_color
        s["asset_version"] = version
        s["titles"] = {n: p.title or n for n, p in plugins.items()}
        s["transition"] = {"style": settings.get("transition"), "speed": settings.get("transition_speed"),
                           "on": bool(settings.get("transitions"))}
        s["you"] = {"name": person.name, "via": person.via}
        return s

    @app.get("/queue", dependencies=guarded)
    async def queue():
        return [m.to_dict() for m in scheduler.pending()]

    @app.delete("/queue/{msg_id}", dependencies=guarded)
    async def cancel(msg_id: str):
        if not scheduler.cancel(msg_id):
            raise HTTPException(404, "no such pending message")
        return {"cancelled": msg_id}

    @app.delete("/queue", dependencies=guarded)
    async def clear():
        return {"cleared": scheduler.clear()}

    @app.post("/release", dependencies=guarded)
    async def release():
        scheduler.release_hold()
        return {"released": True}

    @app.get("/history", dependencies=guarded)
    async def history(limit: int = 20):
        return await asyncio.to_thread(store.history, max(1, min(limit, 500)))

    # ---- plugins & rotation -----------------------------------------------
    @app.get("/plugins", dependencies=guarded)
    async def list_plugins():
        comps = health.summary()
        on = [{"name": n, "title": p.title or n, "rotation": p.rotation, "watch": p.has_watch,
               "events": p.accepts_events, "enabled": rotator.is_enabled(n), "health": comps.get(n)}
              for n, p in plugins.items()]
        off = [{"name": n, "title": getattr(REGISTRY.get(n), "title", "") or n, "rotation": False, "watch": False,
                "events": False, "enabled": False, "health": comps.get(n), "off_because": why}
               for n, why in broken.items()]
        return on + off

    def _plugin(name: str):
        if name not in plugins:
            raise HTTPException(404, f"plugin {name!r} isn't enabled in VBHUB_PLUGINS")
        return plugins[name]

    @app.post("/plugins/{name}/enable", dependencies=guarded)
    async def enable(name: str):
        _plugin(name)
        rotator.set_enabled(name, True)
        return {"name": name, "enabled": True}

    @app.post("/plugins/{name}/disable", dependencies=guarded)
    async def disable(name: str):
        _plugin(name)
        rotator.set_enabled(name, False)
        return {"name": name, "enabled": False}

    @app.post("/plugins/{name}/show", dependencies=guarded)
    async def show(name: str):
        if not _plugin(name).rotation:
            raise HTTPException(422, f"{name} has no screen to show")
        msg = await rotator.show_now(name)
        if msg is None:
            return {"shown": False, "reason": f"{name} has nothing to show right now"}
        return {"shown": True, "id": msg.id, "preview": to_ascii(msg.grid)}

    @app.get("/rotation", dependencies=guarded)
    async def rotation():
        return rotator.status()

    @app.post("/rotation/pause", dependencies=guarded)
    async def pause():
        rotator.set_paused(True)
        return rotator.status()

    @app.post("/rotation/resume", dependencies=guarded)
    async def resume():
        rotator.set_paused(False)
        return rotator.status()

    @app.post("/rotation/dwell", dependencies=guarded)
    async def set_dwell(body: DwellIn):
        if body.minutes is not None and body.minutes * 60 < settings.min_interval:
            raise HTTPException(422, f"the board can change at most every {settings.min_interval:g} seconds "
                                     f"(VBHUB_MIN_INTERVAL); choose {settings.min_interval / 60:g} minutes or more")
        rotator.set_dwell(body.minutes * 60 if body.minutes is not None else None)
        return rotator.status()

    @app.post("/rotation/next", dependencies=guarded)
    async def next_item():
        name = await rotator.step()
        return {"shown": name}

    # ---- quiet hours -------------------------------------------------------
    @app.get("/quiet", dependencies=guarded)
    async def quiet_status():
        return quiet.status()

    @app.post("/quiet", dependencies=guarded)
    async def quiet_set(body: QuietIn):
        quiet.set_override({"auto": None, "quiet": True, "awake": False}[body.mode])
        scheduler._wake.set()
        return quiet.status()

    return app
