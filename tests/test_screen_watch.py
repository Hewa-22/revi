"""Checks for K20: the app keeps its size. Qt's scale is compared with Windows'; Qt reads the screens again, then
the app starts again: quietly when nothing is open, else after a card. With pretend scales: nothing real is read,
nothing starts again."""
from datetime import datetime

from PySide6.QtWidgets import QPushButton

from app import db, popups, screens
from app.ui.screen_watch import ScreenWatch
from tests.test_popup_cards import cards, make_window
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

ONE = "\\\\.\\DISPLAY1"


def test_the_differences():
    assert screens.differences({ONE: 1.75}, {ONE: 1.75}) == []
    assert screens.differences({ONE: 1.0}, {ONE: 1.75}) == [ONE]
    assert screens.differences({ONE: 1.75}, {}) == [ONE] == screens.differences({}, {ONE: 1.75})
    assert screens.describe({ONE: 1.0}, {ONE: 1.75}) == "DISPLAY1: Qt 1.0, Windows 1.75"
    assert not screens.can_compare()   # the tests' offscreen platform: main.py's watch does nothing here


def watch_of(window, qt: dict, open_now: bool = False) -> tuple[ScreenWatch, list, list]:
    watch = ScreenWatch(window)
    watch.qt_scales = lambda: dict(qt)
    watch.windows_scales = lambda: {ONE: 1.75}
    reads, restarts = [], []
    watch.read_again = lambda: reads.append(True)
    watch.something_open = lambda: open_now
    watch.restart_requested.connect(restarts.append)
    return watch, reads, restarts


def test_qt_reads_again_then_the_app_starts_again_quietly(qapp, tmp_path):
    conn = db.connect(":memory:")
    window, _sounds = make_window(conn, tmp_path, datetime(2026, 11, 21, 10, 0))
    qt = {ONE: 1.0}
    watch, reads, restarts = watch_of(window, qt)
    watch.check()
    assert reads == [] and restarts == []
    watch.check()
    assert reads == [True] and restarts == []
    watch.check()
    assert restarts == [True]          # nothing was open: the new copy starts in the tray only
    # The screen off (no monitor): nothing to compare, nothing counted.
    watch, reads, restarts = watch_of(window, qt)
    watch.windows_scales = lambda: {}
    for _ in range(4):
        watch.check()
    assert reads == [] and restarts == []
    window.close()


def test_a_card_asks_when_something_is_open_and_leaves_when_the_scale_is_right(qapp, tmp_path):
    conn = db.connect(":memory:")
    window, sounds = make_window(conn, tmp_path, datetime(2026, 11, 21, 10, 0))
    qt = {ONE: 1.0}
    watch, reads, restarts = watch_of(window, qt, open_now=True)
    for _ in range(5):
        watch.check()
    assert restarts == [] and reads == [True] and sounds == []      # a card, once, without a sound
    card = cards(window)["screen"]
    assert len([message for message in popups.inbox(conn) if message.kind == "screen"]) == 1
    qt[ONE] = 1.75                                                  # Qt follows again
    watch.check()
    assert "screen" not in cards(window) and popups.get(conn, card.message.id).done_at is not None
    window.close()


def test_restart_now_on_the_card_and_no_second_quiet_start(qapp, tmp_path):
    conn = db.connect(":memory:")
    window, _sounds = make_window(conn, tmp_path, datetime(2026, 11, 21, 10, 0))
    watch, _reads, restarts = watch_of(window, {ONE: 1.0})
    watch.allow_quiet_restart = False   # a copy started again for this: it asks
    for _ in range(3):
        watch.check()
    assert restarts == []
    asked = []
    window.popups.restart_requested.connect(lambda: asked.append(True))
    card = cards(window)["screen"]
    card.findChild(QPushButton, "popup:restart").click()
    assert asked == [True] and popups.get(conn, card.message.id).done_at is not None
    window.close()
