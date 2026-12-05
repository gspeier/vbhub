"""Italian word of the day."""
import datetime as dt
import json

from vbhub import charset
from vbhub.config import Settings
from vbhub.plugins.word import DATA, WordPlugin, word_grid
from vbhub.render import grid_to_text


# --------------------------------------------------------------------- word -----
def test_italian_words_all_fit_and_rotate_daily():
    raw = json.loads((DATA / "words-italian.json").read_text())["words"]
    w = WordPlugin(Settings(), None)
    words = w.words()
    assert len(words) == len(raw) >= 100
    assert len({w.word_for(dt.date(2027, 1, 1) + dt.timedelta(days=i))["word"] for i in range(len(words))}) == len(words)
    text = grid_to_text(word_grid({"word": "Caffè", "say": "kaf-FEH", "means": "espresso"}, "italian"))
    assert "PAROLA DEL GIORNO" in text and "CAFFE" in text and "(KAF-FEH)" in text


def test_flag_white_stripe_is_the_boards_own_white():
    charset.configure(white_board=True)
    try:
        grid = word_grid({"word": "CIAO", "say": "CHOW", "means": "HI"}, "italian")
        row = grid[0]
        i = row.index(66)
        assert row[i:i + 3] == [66, 0, 63]                     # green, blank (white board), red
    finally:
        charset.configure()
    row = word_grid({"word": "CIAO", "say": "CHOW", "means": "HI"}, "italian")[0]
    i = row.index(66)
    assert row[i:i + 3] == [66, 69, 63]                        # black board: a real white tile
