import pytest

from vbhub.render import RenderError, grid_to_text, render_lines, render_text, to_ascii, validate_grid


def test_happy_birthday_codes():
    r = render_text("Happy Birthday!", valign="top")
    assert r.grid[0] == [0, 0, 0, 8, 1, 16, 16, 25, 0, 2, 9, 18, 20, 8, 4, 1, 25, 37, 0, 0, 0, 0]


def test_wraps_and_centers():
    r = render_text("the quick brown fox jumps over the lazy dog")
    assert len(r.grid) == 6 and all(len(row) == 22 for row in r.grid)
    assert "THE QUICK BROWN FOX" in grid_to_text(r.grid)


def test_overflow_truncates_or_raises():
    long = " ".join(["WORD"] * 60)
    assert render_text(long).overflow
    with pytest.raises(RenderError):
        render_text(long, strict=True)


def test_color_tokens_and_unsupported_chars():
    r = render_lines(["{red}{green} OK", "emoji 🎉"])
    assert 63 in r.grid[2] and 66 in r.grid[2]
    assert any("unsupported" in w for w in r.warnings)


def test_degree_and_smart_quotes():
    r = render_lines(["72° “hi” it’s"])
    assert 62 in r.grid[2] and 53 in r.grid[2] and 52 in r.grid[2]


def test_validate_grid():
    with pytest.raises(RenderError):
        validate_grid([[0] * 22] * 5)
    with pytest.raises(RenderError):
        validate_grid([[999] * 22] * 6)
    assert validate_grid([[0] * 22] * 6)


def test_ascii_preview_shape():
    lines = to_ascii(render_text("HI").grid).splitlines()
    assert len(lines) == 8 and all(len(l) == 24 for l in lines)


def test_white_board_swaps_white_and_black_tiles():
    from vbhub import charset, effects
    from vbhub.render import countdown_grid, render_lines
    charset.configure(white_board=True)
    try:
        assert render_lines(["{white}{black}{red}"]).grid[2][9:12] == [70, 69, 63]   # white shows as black
        assert effects.checker("green", "white")[0][:2] == [66, 70]
        assert charset.tile("violet") == 68 and charset.tile("nope", "orange") == 64
        assert countdown_grid("X", 0, "white")[0][0] == 70
    finally:
        charset.configure()
    assert render_lines(["{white}"]).grid[2][10] == 69                                 # black board: as typed


def test_board_color_setting(monkeypatch):
    from vbhub.config import Settings
    assert Settings.from_env(None).board_color == "white"
    monkeypatch.setenv("VBHUB_BOARD_COLOR", "Black")
    assert Settings.from_env(None).board_color == "black"


def test_accents_fold_to_plain_letters():
    from vbhub.render import render_text
    r = render_text("CAFÉ IN SÃO PAULO, ZÜRICH")
    assert not r.warnings
    assert r.grid == render_text("CAFE IN SAO PAULO, ZURICH").grid


def test_board_text_filter_ships_with_both_pages():
    from pathlib import Path
    web = Path(__file__).resolve().parents[1] / "vbhub" / "web"
    js = (web / "board.js").read_text()
    assert chr(92) + "u" not in js                             # literal characters only (no escapes)
    for page in ("index.html", "post.html"):
        assert "/static/board.js" in (web / page).read_text()
