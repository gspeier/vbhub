"""`vb` command-line client. Talks to the hub over HTTP (runs on the Pi).

  vb "Hello world"                     send text (shorthand for `vb send`)
  vb send "Dinner at 7" -p high --hold 45m
  vb send -l "LINE ONE" -l "LINE TWO" --align left
  vb send --file layout.json           raw 6x22 grid of character codes
  echo "from a pipe" | vb send -
  vb preview "Will this fit?"          render locally, no hub needed
  vb status | queue | history -n 10 | clear | cancel <id> | release | blank
  vb event health person=Jordan minutes=42 type=Running
  vb enable --host 192.168.1.50 --token <enablement-token>
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv

from .render import RenderError, render_lines, render_text, to_ascii

COMMANDS = {"quiet", "rotation", "show", "plugins", "event", "send", "preview", "status", "queue", "history", "clear", "cancel", "release", "blank", "enable"}


def parse_duration(s: str) -> float:
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([smhd]?)\s*", s.lower())
    if not m:
        raise argparse.ArgumentTypeError(f"bad duration {s!r} (try 90s, 30m, 2h)")
    return float(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]


def _client(args) -> httpx.Client:
    headers = {"Authorization": f"Bearer {args.token}"} if args.token else {}
    return httpx.Client(base_url=args.url, headers=headers, timeout=10)


def _show(grid, warnings=()):
    print(to_ascii(grid, ansi=sys.stdout.isatty()))
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)


def _body(args) -> dict:
    body: dict = {"align": args.align, "valign": args.valign, "strict": args.strict}
    if args.file:
        body["grid"] = json.loads(Path(args.file).read_text())
    elif args.line:
        body["lines"] = args.line
    else:
        text = " ".join(args.text)
        if text == "-" or (not text and not sys.stdin.isatty()):
            text = sys.stdin.read().rstrip("\n")
        if not text:
            sys.exit("nothing to send (give text, -l lines, --file, or pipe stdin)")
        body["text"] = text.replace("\\n", "\n")
    return body


def cmd_send(args):
    body = _body(args)
    body.update(priority=args.priority, source="cli")
    if args.hold is not None:
        body["hold_seconds"] = args.hold
    if args.ttl is not None:
        body["ttl_seconds"] = args.ttl
    if args.key:
        body["key"] = args.key
    if args.animation:
        body["animation"] = args.animation
    if args.transition:
        body["transition"] = args.transition
    if args.speed:
        body["transition_speed"] = args.speed
    with _client(args) as c:
        r = c.post("/message", json=body)
    if r.status_code >= 400:
        sys.exit(f"error {r.status_code}: {r.text}")
    d = r.json()
    _show(d["grid"], d["warnings"])
    pos = d.get("position")
    print(f"queued {d['id']}" + (f" (position {pos})" if pos else " (sent)"))


def cmd_preview(args):
    body = _body(args)
    try:
        if "grid" in body:
            from .render import validate_grid
            grid, warnings = validate_grid(body["grid"]), []
        elif "lines" in body:
            r = render_lines(body["lines"], args.align, args.valign, strict=args.strict)
            grid, warnings = r.grid, r.warnings
        else:
            r = render_text(body["text"], args.align, args.valign, strict=args.strict)
            grid, warnings = r.grid, r.warnings
    except RenderError as e:
        sys.exit(f"error: {e}")
    if args.animation:
        from .animations import frames_for
        for i, frame in enumerate(frames_for(args.animation, grid), 1):
            print(f"frame {i}:")
            _show(frame)
        print("then:")
    _show(grid, warnings)


def _get(args, path, method="GET"):
    with _client(args) as c:
        r = c.request(method, path)
    if r.status_code >= 400:
        sys.exit(f"error {r.status_code}: {r.text}")
    return r.json()


def cmd_status(args):
    s = _get(args, "/status")
    print(f"driver: {s['driver']}   held: {s['held']}   next write in: {s['next_write_possible_in']:.0f}s")
    if s.get("last_error"):
        print(f"last error: {s['last_error']}")
    if s["current"]:
        cur = s["current"]
        print(f"showing {cur['id']} from {cur['source']} (p{cur['priority']}):")
        print(to_ascii(cur["grid"], ansi=sys.stdout.isatty()))
    else:
        print("nothing written yet")
    _print_queue(s["pending"])


def _print_queue(items):
    if not items:
        print("queue: empty")
        return
    print("queue:")
    for m in items:
        print(f"  {m['id']}  p{m['priority']:<3} {m['source']:<16} {m['summary'][:60]}")


def cmd_queue(args):
    _print_queue(_get(args, "/queue"))


def cmd_history(args):
    import datetime as dt
    for h in _get(args, f"/history?limit={args.n}"):
        t = dt.datetime.fromtimestamp(h["written_at"]).strftime("%m-%d %H:%M")
        print(f"{t}  {h['id']}  p{h['priority']:<3} {h['source']:<16} {h['summary'][:60]}")


def cmd_event(args):
    payload = {}
    for kv in args.fields:
        k, _, v = kv.partition("=")
        payload[k] = v
    with _client(args) as c:
        r = c.post(f"/events/{args.plugin}", json=payload)
    if r.status_code >= 400:
        sys.exit(f"error {r.status_code}: {r.text}")
    d = r.json()
    if not d.get("queued"):
        print("nothing to show (below threshold or already celebrated)")
        return
    print(d["preview"])
    print(f"queued {d['id']}")


def cmd_quiet(args):
    with _client(args) as c:
        r = c.post("/quiet", json={"mode": {"on": "quiet", "off": "awake", "auto": "auto"}[args.mode]}) if args.mode else c.get("/quiet")
    q = r.json()
    print(f"quiet hours {q['window'] or 'off'}; quiet now: {q['active']}" + (f" (override until next change)" if q.get("override") is not None else ""))


def cmd_rotation(args):
    path = {"pause": "/rotation/pause", "resume": "/rotation/resume", "next": "/rotation/next"}.get(args.action)
    with _client(args) as c:
        if args.action == "every":
            if not args.minutes:
                sys.exit("how often? e.g. vb rotation every 5   (minutes, or 'default')")
            minutes = None if args.minutes == "default" else float(args.minutes)
            r = c.post("/rotation/dwell", json={"minutes": minutes})
        else:
            r = c.post(path) if path else c.get("/rotation")
    if r.status_code >= 400:
        sys.exit(f"error: {r.json().get('detail')}")
    d = r.json()
    if args.action == "next":
        print(f"showing {d['shown']}" if d.get("shown") else "nothing to show")
    else:
        every = f"{d['dwell_seconds'] / 60:g} min"
        print(f"{'paused' if d['paused'] else 'running'}, a new screen every {every}; "
              f"{d['block']} list: {', '.join(d['playlist'])}")


def cmd_show(args):
    with _client(args) as c:
        r = c.post(f"/plugins/{args.plugin}/show")
    d = r.json()
    if r.status_code >= 400:
        sys.exit(f"error: {d.get('detail')}")
    print(d["preview"] if d.get("shown") else d.get("reason"))


def cmd_plugins(args):
    with _client(args) as c:
        if args.enable or args.disable:
            c.post(f"/plugins/{args.enable or args.disable}/{'enable' if args.enable else 'disable'}")
        items = c.get("/plugins").json()
    for p in items:
        h = p.get("health") or {}
        state = "on " if p["enabled"] else "off"
        bad = f"  FAILING: {h.get('last_error')}" if h and not h.get("ok", True) else ""
        print(f"  {state} {p['name']:<10}{' rotation' if p['rotation'] else ''}{' live' if p['watch'] else ''}{' events' if p['events'] else ''}{bad}")


def cmd_enable(args):
    from .drivers import enable_local_api
    key = asyncio.run(enable_local_api(args.host, args.enablement_token))
    print("Local API enabled. Put these in the hub's .env:\n")
    print(f"VBHUB_DRIVER=local\nVBHUB_LOCAL_HOST={args.host}\nVBHUB_LOCAL_API_KEY={key}")
    print("\nSave the key somewhere safe; you may not be able to generate it again.")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vb", description="Vestaboard hub client")
    p.add_argument("--url", default=os.environ.get("VBHUB_URL", "http://localhost:8080"))
    p.add_argument("--token", default=os.environ.get("VBHUB_TOKEN"))
    sub = p.add_subparsers(dest="cmd", required=True)

    def content_args(sp):
        sp.add_argument("text", nargs="*", help='text to show; use "\\n" for a line break, "-" for stdin')
        sp.add_argument("-l", "--line", action="append", help="one row per -l (no wrapping)")
        sp.add_argument("-f", "--file", help="JSON file containing a 6x22 grid of codes")
        sp.add_argument("--align", choices=["left", "center", "right"], default="center")
        sp.add_argument("--valign", choices=["top", "middle", "bottom"], default="middle")
        sp.add_argument("--strict", action="store_true", help="fail instead of truncating")
        sp.add_argument("--animation", choices=["slot_machine", "confetti", "fireworks", "typewriter", "dissolve"],
                        help="play an animation first (local connection only)")

    s = sub.add_parser("send", help="send a message")
    content_args(s)
    s.add_argument("-p", "--priority", default="high", help="low|normal|high|urgent or 0-100 (default high)")
    s.add_argument("--hold", type=parse_duration, help="keep it up this long (e.g. 30m); default from hub")
    s.add_argument("--ttl", type=parse_duration, help="drop from queue if not shown within this time")
    s.add_argument("-t", "--transition", choices=["classic", "wave", "drift", "curtain", "row", "diagonal"],
                   help="how the board changes for this message (default: VBHUB_TRANSITION)")
    s.add_argument("--speed", choices=["gentle", "fast"], help="transition speed (default: VBHUB_TRANSITION_SPEED)")
    s.add_argument("--key", help="replace any queued message with the same key")
    s.set_defaults(func=cmd_send)

    s = sub.add_parser("preview", help="render locally without sending")
    content_args(s)
    s.set_defaults(func=cmd_preview)

    sub.add_parser("status", help="what's on the board + queue").set_defaults(func=cmd_status)
    sub.add_parser("queue", help="pending messages").set_defaults(func=cmd_queue)
    s = sub.add_parser("history", help="recent writes")
    s.add_argument("-n", type=int, default=10)
    s.set_defaults(func=cmd_history)
    sub.add_parser("clear", help="drop all pending").set_defaults(
        func=lambda a: print(f"cleared {_get(a, '/queue', 'DELETE')['cleared']}"))
    s = sub.add_parser("cancel", help="drop one pending message")
    s.add_argument("id")
    s.set_defaults(func=lambda a: print(_get(a, f"/queue/{a.id}", "DELETE")))
    sub.add_parser("release", help="end the current hold now").set_defaults(
        func=lambda a: print(_get(a, "/release", "POST")))
    sub.add_parser("blank", help="clear the board").set_defaults(
        func=lambda a: print(f"queued {_get(a, '/blank', 'POST')['id']}"))

    s = sub.add_parser("event", help="send an event to a push plugin, e.g. vb event health person=Jordan minutes=30")
    s.add_argument("plugin")
    s.add_argument("fields", nargs="*", help="key=value pairs")
    s.set_defaults(func=cmd_event)

    s = sub.add_parser("quiet", help="quiet hours: vb quiet [on|off|auto]")
    s.add_argument("mode", nargs="?", choices=["on", "off", "auto"])
    s.set_defaults(func=cmd_quiet)
    s = sub.add_parser("rotation", help="vb rotation [pause|resume|next|every MINUTES]")
    s.add_argument("action", nargs="?", choices=["pause", "resume", "next", "every"])
    s.add_argument("minutes", nargs="?", help="with every: minutes per screen, or 'default'")
    s.set_defaults(func=cmd_rotation)
    s = sub.add_parser("show", help="put a plugin's screen up now, e.g. vb show nfl")
    s.add_argument("plugin")
    s.set_defaults(func=cmd_show)
    s = sub.add_parser("plugins", help="list plugins; --enable/--disable NAME")
    s.add_argument("--enable")
    s.add_argument("--disable")
    s.set_defaults(func=cmd_plugins)

    s = sub.add_parser("enable", help="one-time: exchange enablement token for a local API key")
    s.add_argument("--host", required=True, help="board IP or hostname")
    s.add_argument("--token", dest="enablement_token", required=True, help="enablement token from Vestaboard")
    s.set_defaults(func=cmd_enable)
    return p


def main(argv: list[str] | None = None) -> None:
    load_dotenv(Path.home() / ".config" / "vbhub" / "cli.env", override=False)
    load_dotenv(".env", override=False)
    argv = sys.argv[1:] if argv is None else argv
    # `vb "hello"` == `vb send "hello"`
    first_positional = next((a for a in argv if not a.startswith("-")), None)
    if argv and argv[0] not in ("-h", "--help") and first_positional not in COMMANDS:
        i = 0
        while i < len(argv) and argv[i] in ("--url", "--token"):
            i += 2
        argv = argv[:i] + ["send"] + argv[i:]
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except httpx.ConnectError:
        sys.exit(f"can't reach the hub at {args.url} (is vbhub running? set VBHUB_URL)")


if __name__ == "__main__":
    main()
