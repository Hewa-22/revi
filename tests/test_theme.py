"""Checks for the theme (Stage 5): every variable filled, no Qt style errors, readable colours,
subject colours, fonts, icons, live light/dark switch, and no colours in Python files."""
import re
from pathlib import Path

import pytest
from PySide6.QtCore import qInstallMessageHandler
from PySide6.QtGui import QFont, QFontMetrics

from app import db
from app.ui.theme import theme
from app.ui.widgets import BADGE_ICONS, Card

APP_FOLDER = Path(__file__).resolve().parent.parent / "app"
VARIABLES, RULES = theme.read_theme(theme.THEME_FILE.read_text(encoding="utf-8"))

# Text colour on background colour: each pair must be readable (at least 4.5:1).
TEXT_PAIRS = [
    ("text", "background"), ("text", "surface"), ("text", "surface-raised"), ("text", "surface-sunken"),
    ("text", "accent-soft"), ("text-muted", "background"), ("text-muted", "surface"),
    ("text-muted", "surface-sunken"), ("on-accent", "accent-strong"), ("on-accent", "accent-strong-hover"),
    ("error", "surface"), ("error", "background"),
    ("accent-strong", "accent-soft"),  # the selected item of the sidebar
    # Part D1: under the mouse, pressed, and the small "done" message.
    ("text", "hover"), ("text-muted", "hover"), ("text", "button-hover"), ("text", "button-pressed"),
    ("on-accent", "accent-strong-pressed"), ("toast-fg", "toast-bg"),
    # N4 (stage 6): the month's tags (a late one, a ticked one) and its shaded days.
    ("surface", "error"), ("text-muted", "date-done-bg"), ("text", "month-shade"), ("text-muted", "month-shade"),
] + [(f"badge-{key}-fg", f"badge-{key}-bg") for key in BADGE_ICONS]


@pytest.mark.parametrize("mode", theme.MODES)
def test_every_variable_has_a_value(mode):
    values = theme.mode_values(VARIABLES, mode)
    stylesheet = theme.build_stylesheet(RULES, values)  # raises ThemeError if one is missing
    assert "@" not in theme.COMMENT.sub("", stylesheet)


def test_light_and_dark_define_the_same_names():
    light = {name[6:] for name in VARIABLES if name.startswith("light.")}
    dark = {name[5:] for name in VARIABLES if name.startswith("dark.")}
    assert light == dark


@pytest.mark.parametrize("mode", theme.MODES)
@pytest.mark.parametrize("text, background", TEXT_PAIRS)
def test_text_is_readable(mode, text, background):
    values = theme.values_for(VARIABLES, mode)
    ratio = theme.contrast(values[text], values[background])
    assert ratio >= 4.5, f"{mode}: {text} on {background} = {ratio:.2f}"


@pytest.mark.parametrize("mode", theme.MODES)
def test_subject_colours(mode):
    values = theme.values_for(VARIABLES, mode)
    colours = [values[f"subject{number}"] for number in range(db.SUBJECT_COLORS)]
    assert f"subject{db.SUBJECT_COLORS}" not in values  # the palette has exactly SUBJECT_COLORS
    assert len(set(colours)) == db.SUBJECT_COLORS       # all different
    for colour in colours:
        # Stripes and dots are shapes: 3:1 is enough for them.
        assert theme.contrast(colour, values["surface"]) >= 3, colour


def test_qt_reports_no_style_errors(qapp):
    from app.ui.deleted_dialog import DeletedDialog
    from app.ui.main_window import MainWindow

    messages = []
    previous = qInstallMessageHandler(lambda _kind, _context, text: messages.append(text))
    try:
        for setting in ("light", "dark"):
            current = theme.Theme(setting)
            current.apply(qapp)
            window = MainWindow(db.connect(":memory:"), Path("."))
            dialog = DeletedDialog(window.conn, Path("."))
            for widget in (window, dialog):
                widget.grab()  # polishes and paints every child widget
    finally:
        qInstallMessageHandler(previous)
        qapp.setStyleSheet("")
    problems = [text for text in messages if "style" in text.lower() or "parse" in text.lower()]
    assert problems == []


def test_live_switch_to_dark_updates_the_app(qapp):
    current = theme.Theme("light")
    current.apply(qapp)
    box = Card()
    current.changed.connect(box.update_shadow)
    assert box.shadow.isEnabled()
    switched = []
    current.changed.connect(lambda: switched.append(current.mode))
    current.set_setting("dark")
    try:
        assert switched == ["dark"]
        assert theme.values_for(VARIABLES, "dark")["background"] in qapp.styleSheet()
        assert qapp.palette().window().color().name() == theme.values_for(VARIABLES, "dark")["background"]
    finally:
        current.set_setting("light")
        qapp.setStyleSheet("")


def test_bundled_fonts_cover_french_and_arabic(qapp):
    theme.load_fonts()
    assert all(QFontMetrics(QFont("Inter")).inFontUcs4(ord(c)) for c in "éèêàçœÉÀ«»–")
    assert all(QFontMetrics(QFont("Noto Sans Arabic")).inFontUcs4(ord(c)) for c in "مساعدالدراسة")
    assert theme.Theme("light", "en").font().family() == "Inter"
    assert theme.Theme("light", "ar").font().family() == "Noto Sans Arabic"


def test_icons_are_tinted(qapp):
    used = set(BADGE_ICONS.values()) | {"plus", "refresh-cw", "external-link", "sparkles", "circle-stop",
                                         "folder-open", "search", "file-text", "eye", "pencil", "list",
                                         "layout-grid", "log-out", "book-open", "chevron-down"}
    for name in used:
        assert (theme.ICON_FOLDER / f"{name}.svg").exists(), name
    image = theme.tinted_pixmap("check", theme.Theme("light").color("accent"), 48).toImage()
    colours = {image.pixelColor(x, y).name() for x in range(48) for y in range(48) if image.pixelColor(x, y).alpha() == 255}
    assert colours == {theme.values_for(VARIABLES, "light")["accent"]}


def test_no_colour_codes_in_python_files():
    # Only theme.qss contains colours.
    found = []
    for path in APP_FOLDER.rglob("*.py"):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if re.search(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b", line):
                found.append(f"{path.name}:{number}")
    assert found == []


def test_subjects_get_different_colours():
    conn = db.connect(":memory:")
    for name in ("Analyse", "Physique", "Chimie"):
        conn.execute("INSERT INTO subjects (name) VALUES (?)", (name,))
    db.assign_colors(conn)
    colours = [row["color"] for row in db.list_subjects(conn)]
    assert sorted(colours) == [0, 1, 2]
    # Analyse moves from colour 0 to 7: colour 0 is free again, so it is the next suggestion.
    db.set_subject_color(conn, "Analyse", 7)
    assert db.suggest_color(conn) == 0


def test_badges_follow_the_reading_direction(qapp):
    # Review fix: in Arabic the badges were drawn on the left of their cell.
    from PySide6.QtCore import QRect

    from app.ui.widgets import badge_layout

    cell = QRect(100, 0, 200, 30)
    pill, icon, _text = badge_layout(cell, 60, 20, rtl=False)
    assert pill.left() < cell.center().x() and icon.left() < pill.center().x()
    pill, icon, _text = badge_layout(cell, 60, 20, rtl=True)
    assert pill.right() > cell.center().x() and icon.right() > pill.center().x()
    assert pill.right() <= cell.right()


def test_comments_never_count_as_variables_and_fonts_are_a_list(qapp):
    rules = "/* write to me@example.ch */ QLabel { color: @text; }"
    assert theme.build_stylesheet(rules, {"text": "#000000"}).strip() == "QLabel { color: #000000; }"
    assert theme.Theme("light", "en").font().families()[:2] == ["Inter", "Noto Sans Arabic"]
    assert theme.Theme("light", "ar").font().families()[:2] == ["Noto Sans Arabic", "Inter"]


def test_refreshing_does_not_pile_up_icons(qapp):
    # Review fix: every refresh rebuilt the subject cards and added icon entries forever.
    from app.ui.main_window import MainWindow

    conn = db.connect(":memory:")
    conn.execute("INSERT INTO subjects (name, color) VALUES ('Analyse', 0)")
    window = MainWindow(conn, Path("."))
    before = len(theme.current()._icon_users)
    for _ in range(300):
        window.refresh()
        qapp.processEvents()
    assert len(theme.current()._icon_users) <= max(before, 200) + 2


def test_the_fonts_are_in_the_theme_rules():
    # Review fix: on Windows the file table was in Segoe UI (Windows gives tables a font of their
    # own); only a rule of the theme file wins over it.
    english = theme.build_stylesheet(RULES, theme.mode_values(VARIABLES, "light", "en"))
    arabic = theme.build_stylesheet(RULES, theme.mode_values(VARIABLES, "light", "ar"))
    assert 'font-family: "Inter", "Noto Sans Arabic", "Segoe UI Variable";' in english
    assert 'font-family: "Noto Sans Arabic", "Inter", "Segoe UI Variable";' in arabic
