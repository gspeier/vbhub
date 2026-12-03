"""Vestaboard character codes (Flagship board, 6 rows x 22 columns)."""
import unicodedata

ROWS, COLS = 6, 22
BLANK = 0

COLOR_CODES = {
    "red": 63, "orange": 64, "yellow": 65, "green": 66, "blue": 67,
    "violet": 68, "purple": 68, "white": 69, "black": 70,
    "filled": 71,  # white on a black board, black on a white board
}

_CHARS: dict[str, int] = {" ": BLANK}
for _i, _c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ", start=1):
    _CHARS[_c] = _i
for _i, _c in enumerate("1234567890", start=27):
    _CHARS[_c] = _i
_CHARS.update({
    "!": 37, "@": 38, "#": 39, "$": 40, "(": 41, ")": 42, "-": 44, "+": 46,
    "&": 47, "=": 48, ";": 49, ":": 50, "'": 52, '"': 53, "%": 54, ",": 55,
    ".": 56, "/": 59, "?": 60,
    "°": 62,  # degree sign on Flagship (a heart on the Note)
})

# Characters people type that the board doesn't have, mapped to ones it does.
# (Written with chr() so the file has no backslash escapes, which some upload tools mangle.)
_ALIASES = {
    chr(0x2018): "'", chr(0x2019): "'", chr(0x201C): '"', chr(0x201D): '"',
    chr(0x2013): "-", chr(0x2014): "-", chr(0x2026): "...", chr(9): " ", chr(0xA0): " ",
}

SPECIAL_TOKENS = {"heart": 62}  # same bit as ° (newer Flagships show a heart there)
HEART_BOARD = False
WHITE_BOARD = False


def configure(heart_board: bool = False, white_board: bool = False) -> None:
    """Newer Flagships have a heart where older ones have °. On those, drop ° from text.
    On a white board, white and black tiles swap, so every design that uses "white" as the
    contrasting tile (stripes, checkerboards, borders) stays visible: it shows black instead."""
    global HEART_BOARD, WHITE_BOARD
    HEART_BOARD, WHITE_BOARD = heart_board, white_board


def tile(name: str, default: str = "white") -> int:
    """The code for a named color tile on this board (white and black swap on a white board)."""
    name = name.lower()
    if WHITE_BOARD and name in ("white", "black"):
        name = "black" if name == "white" else "white"
    if name in COLOR_CODES:
        return COLOR_CODES[name]
    return tile(default, "orange") if default in COLOR_CODES else COLOR_CODES["orange"]

CODE_TO_CHAR = {v: k for k, v in _CHARS.items()}
COLOR_NAMES = {v: k for k, v in COLOR_CODES.items() if k != "purple"}
VALID_CODES = set(_CHARS.values()) | set(COLOR_CODES.values())


def _fold(ch: str) -> str:
    """An accented letter the board lacks becomes the plain one (e with an accent -> e)."""
    if ch.upper() in _CHARS or ch in "{}\n":
        return ch
    plain = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c))
    return plain if plain and all(c.upper() in _CHARS for c in plain) else ch


def normalize(text: str) -> str:
    for src, dst in _ALIASES.items():
        text = text.replace(src, dst)
    text = "".join(_fold(c) for c in text)
    if HEART_BOARD:
        text = text.replace("°", "")
    return text


def char_to_code(ch: str) -> int | None:
    return _CHARS.get(ch.upper())
