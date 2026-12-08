"""Checks for part D1, "the app reacts": the movements and their one switch, the small "done"
message, the coloured bar of the chosen item, the hand cursor, pressed cards, the row under the
mouse. No test waits for a movement: the tests run with the movements off (conftest.py), and the
tests of the movements themselves move the time by hand (setCurrentTime)."""
import re
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QPushButton,
    QStyle,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from app import analysis, analysis_store, db, i18n, scanner, study_store
from app.ai.fake import FakeProvider
from app.config import DEFAULTS
from app.ui import motion, study_control
from app.ui.main_window import PAGE_FILES, PAGES, MainWindow, done_text
from app.ui.theme import theme
from app.ui.two_panes import PaneList
from app.ui.widgets import Bar, Card, CheckMark, NavButton, ProgressRing, RowDelegate, RowHover, progress_bar
from tools import make_samples

UI_FOLDER = Path(__file__).resolve().parent.parent / "app" / "ui"
HAND = Qt.CursorShape.PointingHandCursor
ANSWER = {
    "documents": [{"source": 1, "document_type": "cours", "display_title_fr": "Cours 1 - Les limites",
                   "display_title_translated": "Lecture 1 - Limits"}],
    "sections": [
        {"source": 1, "title_fr": "Les limites", "title_translated": "Limits", "start_page": 1, "end_page": 1,
         "est_minutes": 40, "difficulty": 3, "keywords_en": ["limit"], "keywords_fr": ["limite"]},
        {"source": 1, "title_fr": "La continuité", "title_translated": "Continuity", "start_page": 2,
         "end_page": 2, "est_minutes": 30, "difficulty": 2, "keywords_en": ["continuity"], "keywords_fr": ["continuité"]},
    ],
    "deadlines": [], "grading_rules": [], "activities": [],
}


@pytest.fixture
def lecture(tmp_path, monkeypatch):
    """Analyse with one lecture (2 sections: 40 and 30 minutes). Returns (conn, Etudes, file id)."""
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    monkeypatch.setattr(study_control, "ask_first", lambda *arguments: False)  # no study pack
    (tmp_path / "Analyse").mkdir()
    make_samples.make_pdf(tmp_path / "Analyse" / "C1.pdf")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    row = analysis_store.file_rows(conn)[0]
    analysis_store.save_answer(conn, analysis_store.to_analyze(row), analysis.check_answer(ANSWER), FakeProvider(),
                               "fake")
    return conn, tmp_path, row["id"]


@pytest.fixture
def moving():
    """The movements switched ON for one test (they are off in all the others)."""
    motion.set_enabled(True)
    motion.restart()
    yield
    motion.set_enabled(False)
    motion.restart()


def finish(animation) -> None:
    """Jump to the end of a movement, without waiting."""
    animation.setCurrentTime(animation.duration())


# ----- the movements and their switch -----

def test_the_movements_are_off_in_the_tests(qapp):
    assert not motion.enabled()
    values, ended = [], []
    assert motion.animate(None, 0, 10, values.append, done=lambda: ended.append(True)) is None
    assert values == [10] and ended == [True]  # the last state at once
    for name in ("motion-fade", "motion-fill", "motion-pop", "toast-time"):
        assert theme.size(name) > 0
    assert DEFAULTS["movements"] is True  # in the app they are on, until config.json says false


def test_a_movement_goes_from_its_start_to_its_end(qapp, moving):
    owner = QWidget()
    values, ended = [], []
    animation = motion.animate(owner, 0, 100, values.append, done=lambda: ended.append(True))
    assert values == [0.0]  # the first picture shows the start
    assert animation.duration() == theme.size("motion-fill")
    animation.setCurrentTime(animation.duration() // 2)
    assert 0 < values[-1] < 100 and not ended
    finish(animation)
    assert values[-1] == 100 and ended == [True]
    motion.stop(animation)  # stopping a finished movement is fine
    motion.stop(None)
    assert motion.animate(owner, 5, 5, values.append) is None  # nothing to move


def test_a_ring_fills_from_zero_then_from_what_it_showed(qapp, moving):
    ring = ProgressRing(40, 0, "40%", name="ring:test")
    ring.show()
    assert ring.percent == 40 and ring.shown == 0  # it appears empty, and fills up
    finish(ring.movement)
    assert ring.shown == 40
    # Built again while you look at the page (a refresh): it moves on from 40, no jump back to 0.
    again = ProgressRing(57, 0, "57%", name="ring:test")
    again.show()
    assert again.shown == 40
    finish(again.movement)
    assert again.shown == 57
    same = ProgressRing(57, 0, "57%", name="ring:test")
    same.show()
    assert same.shown == 57 and same.movement is None  # nothing changed: nothing moves
    motion.restart()  # a page was opened
    opened = ProgressRing(57, 0, "57%", name="ring:test")
    opened.show()
    assert opened.shown == 0
    assert not opened.grab().isNull()  # it paints in the middle of its movement
    plain = ProgressRing(30, 0, "30%")  # no name: no movement
    plain.show()
    assert plain.shown == 30


def test_a_bar_moves_to_its_value(qapp, moving):
    bar = progress_bar(60, 3, name="lecture:test")
    assert isinstance(bar, Bar) and bar.target == 60 and bar.property("subject") == "3"
    bar.show()
    assert bar.value() == 0
    finish(bar.movement)
    assert bar.value() == 60
    bar.set_target(80)  # a bar that stays on the page gets a new value
    assert bar.value() == 60 and bar.target == 80
    finish(bar.movement)
    assert bar.value() == 80
    bar.jump(10)
    assert bar.value() == 10 and bar.target == 10
    hidden = progress_bar(0)
    hidden.set_target(130)  # nobody looks at it: at once (and never over 100)
    assert hidden.value() == 100


def test_the_check_mark_pops_once(qapp, moving):
    mark = CheckMark(pop=True)
    mark.show()
    assert mark.level == pytest.approx(0.3)  # it starts small
    mark.movement.setCurrentTime(round(0.7 * mark.movement.duration()))
    assert mark.level > 1.0  # a little too big on the way: the "pop"
    assert not mark.grab().isNull()
    finish(mark.movement)
    assert mark.level == pytest.approx(1.0)
    mark.hide()
    mark.show()
    assert mark.level == pytest.approx(1.0)  # only once
    quiet = CheckMark()
    quiet.show()
    assert quiet.level == 1.0 and quiet.movement is None


def test_a_page_fades_in(qapp, moving, tmp_path):
    window = MainWindow(db.connect(":memory:"), tmp_path)
    window.show()  # in memory (offscreen): nothing on the real screen
    window.show_page(PAGE_FILES)
    assert window.pages.currentIndex() == PAGES.index(PAGE_FILES)  # the page changed at once
    fades = [child for child in window.pages.children() if isinstance(child, motion._Fade)]
    assert len(fades) == 1
    fade = fades[0]
    # A picture of the old page lies over the new one, and clicks go through it.
    assert fade.level == 1.0 and fade.geometry() == window.pages.rect()
    assert fade.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    fade.animation.setCurrentTime(fade.animation.duration() // 2)
    assert 0 < fade.level < 1 and not window.pages.grab().isNull()
    finish(fade.animation)
    assert fade.isHidden()
    window.show_page(PAGE_FILES)  # the same page again: no fade
    assert not [child for child in window.pages.children() if isinstance(child, motion._Fade) and not child.isHidden()]
    window.close()


def test_a_hidden_window_changes_its_page_without_a_fade(qapp, moving, tmp_path):
    window = MainWindow(db.connect(":memory:"), tmp_path)  # never shown (the app starts in the tray)
    window.show_page(PAGE_FILES)
    assert window.pages.currentIndex() == PAGES.index(PAGE_FILES)
    assert not [child for child in window.pages.children() if isinstance(child, motion._Fade)]


# ----- the small "done" message -----

def test_the_done_message_after_your_progress_clicks(qapp, lecture):
    conn, etudes, file_id = lecture
    window = MainWindow(conn, etudes)
    first, second = study_store.sections_of(conn, file_id)
    toast = window.toast
    # A part of the window that never takes the keyboard or a click.
    assert toast.isHidden() and not toast.isWindow()
    assert toast.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert toast.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    window.progress.mark_studied(first["id"], True)
    assert toast.text() == "Section studied · 1 of 2 · about 30 min left in this lecture"
    assert not toast.isHidden() and toast.level == 1.0
    assert toast.timer.isActive() and toast.timer.interval() == theme.size("toast-time")
    window.progress.add_time(first["id"], 15)
    assert toast.text() == "15 min added · 15 min on this section"
    window.progress.set_hard(second["id"], True)
    assert toast.text() == "Marked as a hard part"
    window.progress.set_hard(second["id"], False)  # taking it back says nothing new
    assert toast.text() == "Marked as a hard part"
    window.progress.mark_studied(second["id"], True)
    assert toast.text() == "Section studied · 2 of 2 · lecture finished"
    window.progress.mark_studied(second["id"], False)
    assert toast.text() == "Section studied · 2 of 2 · lecture finished"
    toast.fade_away()  # what its clock does after a few seconds
    assert toast.isHidden() and not toast.timer.isActive()

    # "Mark as studied" in the timer window says it too.
    window.progress.timer.start(first["id"], first["title_fr"], "Analyse", 0)
    window.progress.timer.mark_studied()
    assert toast.text() == "Section studied · 1 of 2 · about 30 min left in this lecture"
    window.progress.timer.stop()


def test_the_done_message_sits_at_the_bottom_of_the_pages(qapp, lecture):
    conn, etudes, _ = lecture
    window = MainWindow(conn, etudes)
    window.resize(1100, 720)
    window.show()
    window.show_done("Saved")
    toast, pages = window.toast, window.pages.geometry()

    def card_bottom() -> int:
        """39: the message's card (its frame holds room for the card's shadow around it)."""
        return toast.geometry().top() + toast.card.geometry().bottom()

    assert toast.parentWidget() is window.pages.parentWidget()
    assert abs(toast.geometry().center().x() - pages.center().x()) <= 1  # in the middle
    assert card_bottom() == pages.bottom() - theme.size("toast-margin")
    assert pages.contains(toast.geometry())  # never over the sidebar
    window.resize(900, 600)  # the window changes size: the message follows
    qapp.processEvents()
    pages = window.pages.geometry()
    assert abs(toast.geometry().center().x() - pages.center().x()) <= 1
    assert card_bottom() == pages.bottom() - theme.size("toast-margin")
    # A very long text goes on to a second line instead of leaving the window.
    one_line = toast.height()
    window.show_done("A very long message that says many things about what was just done. " * 4)
    assert pages.contains(toast.geometry()) and toast.height() > one_line
    window.close()


def test_the_done_message_in_arabic_and_for_other_documents(lecture, monkeypatch):
    conn, _, file_id = lecture
    first = study_store.sections_of(conn, file_id)[0]
    conn.execute("UPDATE files SET document_type = 'tp' WHERE id = ?", (file_id,))
    assert done_text(conn, "studied", first["id"]) == "Section studied · 0 of 2 · about 1 h 10 min left in this document"
    assert done_text(conn, "studied", 999999) == "Section studied"  # the section is gone
    assert done_text(conn, "something else", first["id"]) == ""
    monkeypatch.setattr(i18n, "LANGUAGE", "ar")
    arabic = done_text(conn, "studied", first["id"])
    assert arabic.startswith(i18n.RIGHT_TO_LEFT_MARK) and "القسم مدروس" in arabic and "المستند" in arabic


def test_the_check_mark_of_a_studied_section(qapp, lecture):
    conn, etudes, file_id = lecture
    window = MainWindow(conn, etudes)
    first = study_store.sections_of(conn, file_id)[0]
    window.show_document(file_id)
    page = window.lecture_page
    page.list.items[f"section:{first['id']}"].click()
    assert page.findChild(CheckMark, "studied_check") is None
    page.findChild(QPushButton, "mark_studied").click()
    marks = [mark for mark in page.findChildren(CheckMark, "studied_check") if not mark.isHidden()]
    assert len(marks) == 1 and page.just_studied == 0


# ----- under the mouse -----

def bar_pixel(widget, x: int) -> str:
    """The colour of one pixel in the middle of a widget's height."""
    return widget.grab().toImage().pixelColor(x, widget.height() // 2).name()


def test_the_chosen_item_has_a_coloured_bar(qapp):
    accent = theme.color("accent").name()
    inside = theme.size("chosen-bar-inset") + 1  # a pixel inside the bar
    button = NavButton("Subjects")
    button.resize(200, 40)
    assert button.cursor().shape() == HAND and button.isCheckable()
    assert bar_pixel(button, inside) != accent
    button.setChecked(True)
    assert bar_pixel(button, inside) == accent
    # Arabic: the bar is on the right, where reading starts.
    button.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    assert bar_pixel(button, inside) != accent
    assert bar_pixel(button, button.width() - inside - 1) == accent

    panes = PaneList()
    panes.add_item("a", "A01", "3")
    panes.add_item("b", "A02")
    panes.choose("b")
    for item in panes.items.values():
        item.resize(240, 36)
        assert item.cursor().shape() == HAND
    assert bar_pixel(panes.items["b"], inside) == accent
    assert bar_pixel(panes.items["a"], inside) != accent


def test_buttons_are_never_made_without_the_hand_cursor():
    # Like "no colour codes in Python files": outside widgets.py, a button is made with
    # push_button() / icon_button() / primary_button(), and a check box, a radio button, a tool
    # button or a drop-down list inside hand(...).
    found = []
    for path in UI_FOLDER.rglob("*.py"):
        if path.name == "widgets.py":
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            code = line.split("#")[0]
            if re.search(r"(?<![\w.])QPushButton\(", code) or re.search(
                    r"(?<!hand\()(?<![\w.])Q(CheckBox|RadioButton|ToolButton|ComboBox)\(", code):
                found.append(f"{path.name}:{number}")
    assert found == []


def test_everything_you_can_click_shows_the_hand(qapp, lecture):
    conn, etudes, file_id = lecture
    window = MainWindow(conn, etudes)
    first = study_store.sections_of(conn, file_id)[0]
    window.show_subject("Analyse")
    window.show_document(file_id)
    window.lecture_page.list.items[f"section:{first['id']}"].click()
    seen = 0
    for kind in (QPushButton, QCheckBox, QComboBox):
        for widget in window.findChildren(kind):
            assert widget.cursor().shape() == HAND, (kind.__name__, widget.objectName(), getattr(widget, "text", str)())
            seen += 1
    assert seen > 20
    assert Card(clickable=True).cursor().shape() == HAND
    assert Card().cursor().shape() != HAND


def mouse(widget, kind: QEvent.Type, inside: bool = True) -> None:
    """Send a left mouse press or release to a widget."""
    point = QPointF(widget.rect().center()) if inside else QPointF(-20, -20)
    event = QMouseEvent(kind, point, QPointF(widget.mapToGlobal(point.toPoint())), Qt.MouseButton.LeftButton,
                        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(widget, event)


def test_a_card_you_can_click_looks_pressed(qapp):
    box = Card(clickable=True)
    box.resize(200, 100)
    clicks = []
    box.clicked.connect(lambda: clicks.append(True))
    mouse(box, QEvent.Type.MouseButtonPress)
    assert box.property("pressed") == "true" and not clicks  # theme.qss: [pressed="true"]
    mouse(box, QEvent.Type.MouseButtonRelease)
    assert box.property("pressed") == "false" and clicks == [True]
    mouse(box, QEvent.Type.MouseButtonPress)
    mouse(box, QEvent.Type.MouseButtonRelease, inside=False)  # released somewhere else: no click
    assert box.property("pressed") == "false" and clicks == [True]
    plain = Card()
    mouse(plain, QEvent.Type.MouseButtonPress)
    assert plain.property("pressed") is None


def test_the_row_under_the_mouse_of_a_table(qapp):
    table = QTableWidget(3, 2)
    for row in range(3):
        for column in range(2):
            table.setItem(row, column, QTableWidgetItem(f"{row}.{column}"))
    hover = RowHover(table)
    delegate = table.itemDelegate()
    assert isinstance(delegate, RowDelegate) and table.property("hover_rows") == "true"

    def under_mouse(row: int, column: int) -> bool:
        option = QStyleOptionViewItem()
        table.initViewItemOption(option)  # what the table gives a cell before it is drawn
        delegate.initStyleOption(option, table.model().index(row, column))
        return bool(option.state & QStyle.StateFlag.State_MouseOver)

    assert not under_mouse(1, 0)
    hover.set_row(1)
    # Every cell of the row, and only that row.
    assert under_mouse(1, 0) and under_mouse(1, 1) and not under_mouse(0, 0) and not under_mouse(2, 1)
    QApplication.sendEvent(table.viewport(), QEvent(QEvent.Type.Leave))  # the mouse leaves the table
    assert table.property("hover_row") == -1 and not under_mouse(1, 0)
