"""Docs made from the code, so they can't drift from it:

  .env.example         every setting, from the declarations (options.py and each plugin's `options`)
  README's rotation    the default playlists, from rotation.DEFAULT and each plugin's title

    python -m vbhub.docs          rewrite both
    python -m vbhub.docs --check  exit 1 if either is out of date (the tests run this)
"""
from __future__ import annotations

import sys
import textwrap
from pathlib import Path

from .options import CORE, PER_PLUGIN, Opt

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env.example"
README = ROOT / "README.md"
TABLE_START = "<!-- rotation table: made by python -m vbhub.docs -->"
TABLE_END = "<!-- end of rotation table -->"
WIDTH = 100

HEADER = """\
# vbhub settings. Copy to .env and fill in what you use; anything left out takes the default shown.
# This file is made from the code (python -m vbhub.docs), so every setting here is one the hub reads.
# Lines starting with "# VBHUB_" are less common settings, shown with their defaults.
"""


def _comment(text: str) -> list[str]:
    return ["# " + line for line in textwrap.wrap(text, WIDTH - 2)] if text else []


def _option(o: Opt) -> list[str]:
    value = "" if o.kind == "secret" else o.shown()
    line = f"{o.env}={value}"
    return _comment(o.help) + [f"# {line}" if o.advanced else line]


def env_example() -> str:
    from .plugins import REGISTRY
    out = [HEADER]
    for g in CORE:
        out.append(f"# ---------- {g.title} ----------")
        for o in g.options:
            out += _option(o)
        out.append("")
    out.append("# ---------- Content sources ----------")
    out += _comment("Each source below is turned on by listing it in VBHUB_PLUGINS. Every source also takes "
                    "VBHUB_<SOURCE>_" + ", _".join(p.upper() for p in PER_PLUGIN)
                    + " (how often it checks for news; the priority and hold of what it's sent).")
    out.append("")
    seen: set[str] = set()
    for name, cls in REGISTRY.items():
        mine = [o for o in cls.options if o.name not in seen]
        seen.update(o.name for o in mine)
        out.append(f"# ---- {name}: {cls.title or name} ----")
        out += _comment(cls.about)
        for o in mine:
            out += _option(o)
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def rotation_table() -> str:
    from .plugins import REGISTRY
    from .rotation import DEFAULT

    def title(n: str) -> str:
        cls = REGISTRY.get(n)
        return (cls.title if cls and cls.title else n).replace("|", "/")

    rows = ["| Block | Sources (in order; a source listed twice comes round twice) |", "|---|---|"]
    for b in DEFAULT["blocks"]:
        rows.append(f"| {b.get('name', '').capitalize()} {b['from']}-{b['to']}"
                    f"{' (' + ', '.join(b['days']) + ')' if b.get('days') else ''} | "
                    + ", ".join(title(n) for n in b["plugins"]) + " |")
    rows.append("| Any other time | " + ", ".join(title(n) for n in DEFAULT["default"]) + " |")
    return "\n".join(rows)


def readme_with_table(text: str) -> str:
    start, end = text.index(TABLE_START) + len(TABLE_START), text.index(TABLE_END)
    return text[:start] + "\n" + rotation_table() + "\n" + text[end:]


def main(argv: list[str] | None = None) -> int:
    check = "--check" in (argv if argv is not None else sys.argv[1:])
    want = {ENV_FILE: env_example(), README: readme_with_table(README.read_text())}
    stale = [p.name for p, text in want.items() if p.read_text() != text]
    if check:
        if stale:
            print("out of date (run python -m vbhub.docs): " + ", ".join(stale))
            return 1
        return 0
    for p, text in want.items():
        p.write_text(text)
    print("wrote " + ", ".join(p.name for p in want))
    return 0


if __name__ == "__main__":
    sys.exit(main())
