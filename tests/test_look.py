"""Checks for N3 (stage 4): the look's options in Settings: the accent colour (at once), the text size, the spacing
and the corners (after "Restart now"); every accent keeps the contrast rules in light and dark mode."""
import itertools

import pytest

from app import db
from app.config import DEFAULTS
from app.ui.theme import theme
from tests.test_settings_page import field, make_window, on_disk
from tests.test_theme import TEXT_PAIRS, VARIABLES
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)


@pytest.mark.parametrize("mode", theme.MODES)
@pytest.mark.parametrize("accent", theme.LOOK_CHOICES["accent"])
def test_every_accent_is_readable(mode, accent):
    values = theme.values_for(VARIABLES, mode, {"accent": accent})
    for text, background in TEXT_PAIRS:
        ratio = theme.contrast(values[text], values[background])
        assert ratio >= 4.5, f"{accent}, {mode}: {text} on {background} = {ratio:.2f}"
    if accent != theme.DEFAULT_LOOK["accent"]:
        assert values["accent"] != theme.values_for(VARIABLES, mode)["accent"]


def test_every_look_has_all_its_values():
    for mode, *choices in itertools.product(theme.MODES, *theme.LOOK_CHOICES.values()):
        look = dict(zip(theme.LOOK_CHOICES, choices))
        stylesheet = theme.build_stylesheet(RULES_ONLY, theme.mode_values(VARIABLES, mode, look=look))
        assert "@" not in theme.COMMENT.sub("", stylesheet), look


RULES_ONLY = theme.read_theme(theme.THEME_FILE.read_text(encoding="utf-8"))[1]


def test_the_sizes_follow_the_look():
    plain = theme.values_for(VARIABLES, "light")
    small = theme.values_for(VARIABLES, "light", {"text_size": "small", "spacing": "compact", "corners": "less"})
    large = theme.values_for(VARIABLES, "light", {"text_size": "large"})
    assert (plain["font-size"], small["font-size"], large["font-size"]) == ("10pt", "9pt", "12pt")
    assert small["font-size-heading"] == "20pt" and large["font-size-heading"] == "25pt"
    assert int(small["space-lg"][:-2]) < int(plain["space-lg"][:-2])
    assert int(small["radius-card"][:-2]) < int(plain["radius-card"][:-2])
    # The radius of a pill stays at most half a button's height (Qt draws square corners above it).
    assert int(small["radius-pill"][:-2]) <= int(small["button-min-height"][:-2]) + 2 * 8 + 2
    # A wrong value in config.json counts as the default; DEFAULTS has the same defaults as the theme.
    assert theme.look_of({"accent": "gold", "spacing": 3}) == theme.DEFAULT_LOOK == DEFAULTS["look"]


def test_the_accent_changes_at_once_and_the_sizes_ask_for_a_restart(qapp, tmp_path, monkeypatch):
    look = theme.Theme("light")
    look.apply(qapp)
    monkeypatch.setattr(theme, "_current", look)
    conn = db.connect(":memory:")
    window = make_window(conn, tmp_path)
    page = window.settings_page
    accent = field(page, "accent")
    accent.setCurrentIndex(accent.findData("blue"))
    assert window.config["look"]["accent"] == "blue" == on_disk(window)["look"]["accent"]
    assert theme.current().value("accent") == theme.values_for(VARIABLES, "light", {"accent": "blue"})["accent"]
    assert not page.restart_needed
    size = field(page, "text_size")
    size.setCurrentIndex(size.findData("large"))
    assert on_disk(window)["look"]["text_size"] == "large" and page.restart_needed
    assert theme.current().value("font-size") == "10pt"     # until the restart
    window.close()
