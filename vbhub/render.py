"""Turn text into a board grid (list of rows of character codes) and back."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import charset
from .charset import (BLANK, SPECIAL_TOKENS, COLOR_CODES, COLOR_NAMES, CODE_TO_CHAR, COLS, ROWS,
                      VALID_CODES, char_to_code, normalize)

Grid = list[list[int]]
TOKEN_RE = re.compile(r"\{([a-zA-Z]+)\}")
ALIGNS = ("left", "center", "right")
VALIGNS = ("top", "middle", "bottom")


class RenderError(ValueError):
    pass


@dataclass
class RenderResult:
    grid: Grid
    warnings: list[str] = field(default_factory=list)
    overflow: bool = False


def blank_grid(rows: int = ROWS, cols: int = COLS) -> Grid:
    return [[BLANK] * cols for _ in range(rows)]


def _chars(s: str, warnings: list[str]) -> list[int]:
    out = []
    for ch in s:
        code = char_to_code(ch)
        if code is None:
            warnings.append(f"unsupported character {ch!r} shown as blank")
            code = BLANK
        out.append(code)
    return out


def tokenize_line(line: str, warnings: list[str]) -> list[int]:
    """One line of text -> list of codes. {red}, {blue}, ... become color tiles."""
    cells: list[int] = []
    pos = 0
    for m in TOKEN_RE.finditer(line):
        cells += _chars(line[pos:m.start()], warnings)
        name = m.group(1).lower()
        if name in COLOR_CODES:
            cells.append(charset.tile(name))
        elif name in SPECIAL_TOKENS:
            cells.append(SPECIAL_TOKENS[name])
        else:
            cells += _chars(m.group(0), warnings)
        pos = m.end()
    cells += _chars(line[pos:], warnings)
    return cells


def wrap_cells(cells: list[int], width: int) -> list[list[int]]:
    words, cur_word = [], []
    for c in cells:
        if c == BLANK:
            if cur_word:
                words.append(cur_word)
                cur_word = []
        else:
            cur_word.append(c)
    if cur_word:
        words.append(cur_word)

    lines: list[list[int]] = []
    cur: list[int] = []
    for w in words:
        while len(w) > width:  # hard-split words longer than a row
            if cur:
                lines.append(cur)
                cur = []
            lines.append(w[:width])
            w = w[width:]
        if not w:
            continue
        if not cur:
            cur = list(w)
        elif len(cur) + 1 + len(w) <= width:
            cur += [BLANK] + w
        else:
            lines.append(cur)
            cur = list(w)
    if cur:
        lines.append(cur)
    return lines or [[]]


def _place(cells: list[int], width: int, align: str) -> list[int]:
    pad = width - len(cells)
    left = 0 if align == "left" else pad if align == "right" else pad // 2
    return [BLANK] * left + cells + [BLANK] * (pad - left)


def _assemble(lines, aligns, rows, cols, valign) -> Grid:
    top = 0 if valign == "top" else rows - len(lines) if valign == "bottom" else (rows - len(lines)) // 2
    grid = blank_grid(rows, cols)
    for i, (cells, align) in enumerate(zip(lines, aligns)):
        grid[top + i] = _place(cells, cols, align)
    return grid


def _dedupe(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def _check_aligns(align: str, valign: str) -> None:
    if align not in ALIGNS:
        raise RenderError(f"align must be one of {ALIGNS}")
    if valign not in VALIGNS:
        raise RenderError(f"valign must be one of {VALIGNS}")


def render_text(text: str, align: str = "center", valign: str = "middle",
                rows: int = ROWS, cols: int = COLS, strict: bool = False) -> RenderResult:
    """Word-wrap free text onto the board. Newlines force a line break."""
    _check_aligns(align, valign)
    warnings: list[str] = []
    lines: list[list[int]] = []
    for raw in normalize(text).split("\n"):
        lines += wrap_cells(tokenize_line(raw, warnings), cols)
    overflow = len(lines) > rows
    if overflow:
        if strict:
            raise RenderError(f"text needs {len(lines)} rows; the board has {rows}")
        warnings.append(f"text needed {len(lines)} rows; truncated to {rows}")
        lines = lines[:rows]
    grid = _assemble(lines, [align] * len(lines), rows, cols, valign)
    return RenderResult(grid, _dedupe(warnings), overflow)


def render_lines(lines: list, align: str = "center", valign: str = "middle",
                 rows: int = ROWS, cols: int = COLS, strict: bool = False) -> RenderResult:
    """One string per row, no wrapping. Items may be "text" or ("text", "left")."""
    _check_aligns(align, valign)
    warnings: list[str] = []
    cells_list, aligns = [], []
    for item in lines:
        text, a = (item, align) if isinstance(item, str) else (item[0], item[1])
        cells = tokenize_line(normalize(text), warnings)
        if len(cells) > cols:
            if strict:
                raise RenderError(f"line too long ({len(cells)} > {cols}): {text!r}")
            warnings.append(f"line truncated to {cols} columns: {text!r}")
            cells = cells[:cols]
        cells_list.append(cells)
        aligns.append(a)
    overflow = len(cells_list) > rows
    if overflow:
        if strict:
            raise RenderError(f"{len(cells_list)} lines; the board has {rows} rows")
        warnings.append(f"{len(cells_list)} lines; truncated to {rows}")
        cells_list, aligns = cells_list[:rows], aligns[:rows]
    return RenderResult(_assemble(cells_list, aligns, rows, cols, valign), _dedupe(warnings), overflow)


def cell_len(s: str) -> int:
    return len(tokenize_line(normalize(s), []))


def lr(left: str, right: str, width: int = COLS) -> str:
    """One row with `left` flush left and `right` flush right (tokens count as one cell)."""
    pad = max(1, width - cell_len(left) - cell_len(right))
    return left + " " * pad + right


def validate_grid(grid, rows: int = ROWS, cols: int = COLS) -> Grid:
    if not isinstance(grid, list) or len(grid) != rows:
        raise RenderError(f"grid must have {rows} rows")
    for r, row in enumerate(grid):
        if not isinstance(row, list) or len(row) != cols:
            raise RenderError(f"row {r} must have {cols} columns")
        for c, v in enumerate(row):
            if not isinstance(v, int) or v not in VALID_CODES:
                raise RenderError(f"invalid character code {v!r} at row {r}, col {c}")
    return [list(row) for row in grid]


_ANSI = {63: 196, 64: 208, 65: 226, 66: 46, 67: 27, 68: 129, 69: 231, 70: 16, 71: 250}


def to_ascii(grid: Grid, ansi: bool = False) -> str:
    """Framed text preview. Color tiles show as blocks (ANSI-colored if ansi=True)."""
    cols = len(grid[0]) if grid else COLS
    out = ["+" + "-" * cols + "+"]
    for row in grid:
        s = []
        for code in row:
            if code in COLOR_NAMES:
                s.append(f"\x1b[38;5;{_ANSI[code]}m█\x1b[0m" if ansi else "█")
            elif code == 62 and charset.HEART_BOARD:
                s.append("♥")
            else:
                s.append(CODE_TO_CHAR.get(code, "?"))
        out.append("|" + "".join(s) + "|")
    out.append("+" + "-" * cols + "+")
    return "\n".join(out)


def grid_to_text(grid: Grid) -> str:
    """Compact one-line summary, e.g. for history listings."""
    rows = []
    for row in grid:
        s = "".join("■" if c in COLOR_NAMES else CODE_TO_CHAR.get(c, "?") for c in row).strip()
        if s:
            rows.append(s)
    return " | ".join(rows)


# ---- big digits (3 wide x 5 tall, drawn with color tiles) -------------------
_FONT = {
    "0": ["###", "#.#", "#.#", "#.#", "###"], "1": [".#.", "##.", ".#.", ".#.", "###"],
    "2": ["###", "..#", "###", "#..", "###"], "3": ["###", "..#", "###", "..#", "###"],
    "4": ["#.#", "#.#", "###", "..#", "..#"], "5": ["###", "#..", "###", "..#", "###"],
    "6": ["###", "#..", "###", "#.#", "###"], "7": ["###", "..#", "..#", "..#", "..#"],
    "8": ["###", "#.#", "###", "#.#", "###"], "9": ["###", "#.#", "###", "..#", "###"],
}


def big_number(n: int, color: int) -> list[list[int]]:
    """5 rows tall; each digit 3 columns with a 1-column gap."""
    rows: list[list[int]] = [[] for _ in range(5)]
    for i, d in enumerate(str(n)):
        for r in range(5):
            if i:
                rows[r].append(BLANK)
            rows[r] += [color if ch == "#" else BLANK for ch in _FONT[d][r]]
    return rows


def countdown_grid(name: str, days: int, color: str = "orange", footer: str | None = None) -> Grid:
    """Big-digit countdown. `footer` (e.g. "2 YRS 4 MOS 3 DAYS") takes the bottom row."""
    code = charset.tile(color, "orange")
    if days <= 0:
        bar = [code] * COLS
        middle = render_text(f"{name}\nIS TODAY!", rows=4).grid
        return [bar] + middle + [bar]
    body_rows = ROWS - 1 if footer else ROWS
    if days > 999:
        grid = render_text(f"{days} DAYS UNTIL {name}", rows=body_rows).grid
    else:
        big = big_number(days, code)
        w = len(big[0])
        label = render_text(f"{'DAY' if days == 1 else 'DAYS'} UNTIL {name}", align="left",
                            valign="middle", rows=body_rows, cols=COLS - w - 1).grid
        grid = blank_grid()
        for r in range(body_rows):
            if r < 5:
                grid[r][0:w] = big[r]
            grid[r][w + 1:] = label[r]
    if footer:
        grid = grid[:body_rows] + render_text(footer, rows=1).grid
    return grid
