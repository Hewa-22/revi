"""Checks for Stage 12b, the Today page: today's blocks (H4: a click shows the block's details,
"Show all" the next days' blocks), "Day off", "Where did you stop?", the dates (H4: each with its
"done" box), the reviews, the subject cards, and the "In the plan" switch of a subject page. The
page runs on a pretend moment: Monday 16 November 2026, 18:00."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
import shiboken6
from PySide6.QtCore import QEvent, QPointF, Qt, QThread
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QCheckBox, QFrame, QLabel, QPushButton, QWidget

from app import dates_store, db, i18n, planner, progress_store, study_store
from app.i18n import t
from app.ui.date_rows import long_date
from app.ui.main_window import PAGE_TODAY, MainWindow
from app.ui.plan_widgets import BlockTile
from app.ui.today_page import TodayPage
from app.ui.widgets import Card, ElidedLabel
from tests.test_planner import MONDAY, add_date, add_document, add_subject

EVENING = datetime(2026, 11, 16, 18, 0)


class Progress:
    """Records the focus timers asked for (no timer window opens in a test)."""

    def __init__(self):
        self.started = []

    def start_timer(self, row, section) -> None:
        self.started.append((row["id"], section["id"]))


class Practice:
    def __init__(self, reviews: int = 0, cards: set | None = None):
        self.reviews, self.cards = reviews, cards or set()

    def numbers(self):
        return SimpleNamespace(today=self.reviews)

    def files_with_cards(self, _subject_id: int) -> set:
        return self.cards


MADE: list[QWidget] = []   # the pages a test made: deleted after it


@pytest.fixture(autouse=True)
def delete_pages(qapp):
    """Delete the pages of each test right after it. Pages left alive until Python stops, with
    small functions connected to their signals, crashed the run at its very end (exit code
    0xC0000409, although every test passed)."""
    yield
    while MADE:
        page = MADE.pop()
        if shiboken6.isValid(page):
            # A window's check still running in its thread (R4's AI and tool checks) would be destroyed with it: Qt
            # then stops the whole test process ("QThread: Destroyed while thread is still running", round 2's runs).
            for thread in page.findChildren(QThread):
                thread.wait(5000)
            page.deleteLater()
            QApplication.sendPostedEvents(page, QEvent.Type.DeferredDelete)


def make_page(conn, reviews: int = 0, cards: set | None = None) -> tuple[TodayPage, list, Progress]:
    progress = Progress()
    page = TodayPage(conn, progress, Practice(reviews, cards))
    MADE.append(page)
    page.clock = lambda: EVENING
    messages = []
    page.done.connect(messages.append)
    page.refresh()
    return page, messages, progress


def visible(page: QWidget, kind, name: str = ""):
    """The widgets shown now (after a rebuild, the old ones are still there, hidden)."""
    return [widget for widget in page.findChildren(kind) if widget.isVisibleTo(page)
            and (not name or widget.objectName() == name)]


def tiles(page: TodayPage) -> list[str]:
    return [tile.objectName().split(":", 1)[1] for tile in visible(page, BlockTile)]


def texts(widget: QWidget) -> list[str]:
    """The texts shown, without the invisible direction mark a shortened line (ElidedLabel) starts with."""
    return [found.text().lstrip("‎‏") for found in widget.findChildren(QLabel) if found.isVisibleTo(widget)]


def press(widget: QWidget) -> None:
    """A click with the mouse: pressed, then released on the widget."""
    point = QPointF(widget.rect().center())
    for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
        QApplication.sendEvent(widget, QMouseEvent(kind, point, QPointF(widget.mapToGlobal(point.toPoint())),
                                                   Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                                   Qt.KeyboardModifier.NoModifier))


def settle(page: QWidget) -> None:
    for widget in page.findChildren(QWidget):
        if shiboken6.isValid(widget):
            QApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)


def test_a_day_off_moves_todays_blocks_to_the_next_days(qapp):
    # The "Works when" of 12b.
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    add_document(conn, subject, "C1.pdf", "cours", [50] * 6)
    page, messages, _ = make_page(conn)
    assert tiles(page) == ["19:15", "20:15"]
    assert not page.day_off_button.isChecked()
    page.day_off_button.click()
    settle(page)
    assert tiles(page) == []
    assert page.day_off_button.isChecked()
    assert t("blocks_day_off") in texts(page)
    assert page.plan.blocks[0].day == MONDAY + timedelta(days=1)
    assert [piece.number for _, piece, _ in page.plan.blocks[0].pieces] == [1]
    assert messages == [t("toast_day_off")]
    page.day_off_button.click()
    assert tiles(page) == ["19:15", "20:15"]
    assert messages[-1] == t("toast_day_on")


def answer_blocks(monkeypatch, *answers: str) -> list:
    """The block's details window answers these, one per click; returns what each one showed."""
    asked, left = [], list(answers)

    def question(_parent, title, text, details="", buttons=(), **_):
        asked.append((title, text, details, [key for key, *_ in buttons]))
        return left.pop(0)

    monkeypatch.setattr("app.ui.today_page.question", question)
    return asked


def test_a_block_shows_its_details_and_starts_the_timer_on_its_first_section(qapp, monkeypatch):
    # H4: a click no longer starts the timer at once: the block's details, with two buttons.
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    file_id = add_document(conn, subject, "C1.pdf", "cours", [30, 30, 50])
    page, _, progress = make_page(conn)
    _first, second, _third = study_store.sections_of(conn, file_id)
    asked = answer_blocks(monkeypatch, "close", "start", "open")
    opened = []
    page.continue_requested.connect(lambda *values: opened.append(values))
    # The first block ends inside section 2: the second block begins with the rest of it.
    (tile,) = visible(page, BlockTile, "block:20:15")
    press(tile)    # "Close": nothing starts
    assert progress.started == [] and opened == []
    title, text, details, keys = asked[0]
    assert title == t("block_details_title") and keys == ["start", "open", "close"]
    assert "Analyse" in text and "20:15" in text and details
    press(tile)    # "Start the timer"
    assert progress.started == [(file_id, second["id"])]
    press(tile)    # "Open the lecture": at the block's first section
    assert opened == [(file_id, second["id"], 0)]
    # The first block holds two sections: it shows both, and the time and the aim.
    (tile,) = visible(page, BlockTile, "block:19:15")
    shown = texts(tile)
    assert "19:15 – 20:05" in shown and "Analyse" in shown
    assert any(t("block_sections", first=1, last=2) in text for text in shown)


def test_where_did_you_stop_is_one_line_over_the_blocks_beside_the_dates(qapp):
    """K25: one line at the top of the study blocks ("Where you stopped: …" and "Continue"), only when there is
    something to continue. K24: the upcoming dates first, in the big place; the blocks beside them."""
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    file_id = add_document(conn, subject, "C1.pdf", "cours", [40, 30])
    page, _, _ = make_page(conn)
    assert visible(page, QFrame, "continue_line") == [] and visible(page, Card, "where") == []
    # O20: the day's arrows ‹ › first, over both tracks; N2: then the cards, the dates in the big track.
    assert page.top.itemAt(0).layout() is not None
    assert [(page.board.itemAt(number).widget().objectName(), page.board.values[number])
            for number in range(2)] == [("dates", "main"), ("blocks", "side")]
    first, _second = study_store.sections_of(conn, file_id)
    progress_store.add_time(conn, first["id"], 600, "timer")
    conn.execute("UPDATE study_log SET logged_at = '2026-11-14T20:00:00'")
    page, _, _ = make_page(conn, cards={file_id})
    (blocks,) = visible(page, Card, "blocks")
    (line,) = visible(blocks, QFrame, "continue_line")
    (place,) = line.findChildren(ElidedLabel)
    assert place.full_text == t("where_line", place=i18n.facts("Analyse", "C1.pdf", t("section_position", number=1,
                                                                                         count=2)))
    assert t("last_study_days", days=2) in line.toolTip()
    asked = []
    page.continue_requested.connect(lambda *values: asked.append(values))
    visible(line, QPushButton, "where_continue")[0].click()
    assert asked == [(file_id, first["id"], 0)] and visible(page, QPushButton, "short_review") == []


def test_the_dates_the_reviews_and_the_subjects(qapp):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    file_id = add_document(conn, subject, "C1.pdf", "cours", [40])
    add_date(conn, file_id, "examen", MONDAY + timedelta(days=3), "Examen écrit")
    page, _, _ = make_page(conn, reviews=5)
    (dates,) = visible(page, Card, "dates")
    assert "Examen écrit" in texts(dates) and t("state_in_days", days=3) in texts(dates)
    (reviews,) = visible(page, Card, "reviews")
    assert t("reviews_due", count=5) in texts(reviews)
    wanted = []
    page.reviews_requested.connect(lambda: wanted.append("practice"))
    page.dates_requested.connect(lambda: wanted.append("dates"))
    page.subject_requested.connect(wanted.append)
    visible(reviews, QPushButton, "start_reviews")[0].click()
    visible(dates, QPushButton, "all_dates")[0].click()
    press(visible(page, Card, "today_subject:Analyse")[0])
    assert wanted == ["practice", "dates", "Analyse"]
    # Nothing due: the reviews card says so.
    page, _, _ = make_page(conn)
    assert t("reviews_none") in texts(visible(page, Card, "reviews")[0])


def test_the_app_opens_on_today_and_a_subject_can_leave_the_plan(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    add_document(conn, subject, "C1.pdf", "cours", [50, 50])
    window = MainWindow(conn, tmp_path)
    assert window.pages.currentWidget() is window.today_page
    assert next(iter(window.sidebar.buttons)) == PAGE_TODAY
    window.today_page.clock = lambda: EVENING
    window.show_page(PAGE_TODAY)
    assert tiles(window.today_page) == ["19:15", "20:15"]
    window.show_subject("Analyse")
    box = window.subject_page.plan_box
    assert box.isChecked()
    box.click()
    assert conn.execute("SELECT in_plan FROM subjects WHERE id = ?", (subject,)).fetchone()[0] == 0
    window.show_page(PAGE_TODAY)
    assert tiles(window.today_page) == []
    assert t("blocks_nothing") in texts(window.today_page)
    window.close()


def test_no_plan_when_the_day_is_a_rest_vacation(qapp):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    add_document(conn, subject, "C1.pdf", "cours", [50])
    planner.add_vacation(conn, MONDAY, MONDAY + timedelta(days=2), "rest")
    page, _, _ = make_page(conn)
    assert tiles(page) == [] and t("blocks_rest") in texts(page)


# ----- H4 (the third round): "Show all", "done" on the dates -----

def test_show_all_shows_the_next_days_blocks_under_todays(qapp, monkeypatch):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    add_document(conn, subject, "C1.pdf", "cours", [50] * 6)
    page, _, _ = make_page(conn)
    assert tiles(page) == ["19:15", "20:15"]
    (more,) = visible(page, QPushButton, "show_all_blocks")
    assert more.text() == t("blocks_show_all")
    more.click()
    settle(page)
    later = [name for name in tiles(page) if name.count(":") == 2]
    assert later and all(name > MONDAY.isoformat() for name in later)
    tuesday = MONDAY + timedelta(days=1)
    assert i18n.facts(t("state_tomorrow"), long_date(tuesday)) in texts(page)
    # A block of another day: its details say which day.
    asked = answer_blocks(monkeypatch, "close")
    press(visible(page, BlockTile, f"block:{later[0]}")[0])
    assert long_date(date.fromisoformat(later[0][:10])) in asked[0][1]
    (less,) = visible(page, QPushButton, "show_all_blocks")
    assert less.text() == t("blocks_show_less")
    less.click()
    settle(page)
    assert tiles(page) == ["19:15", "20:15"]
    # A day off: no block today, the next days' blocks under the message.
    page.day_off_button.click()
    visible(page, QPushButton, "show_all_blocks")[0].click()
    settle(page)
    assert t("blocks_day_off") in texts(page) and tiles(page)


def date_lines(page: QWidget) -> list[tuple[str, str]]:
    """The rows of "Upcoming dates": (their title, their colour state)."""
    found = []
    for line in visible(page, QFrame):
        if line.objectName().startswith("today_date:"):
            title = next(text for text in texts(line) if text.startswith(("QCM", "Rendu", "Examen")))
            found.append((title, line.property("state")))
    return found


def test_the_dates_can_be_ticked_done_and_stay_green(qapp, monkeypatch):
    # H4: every date has its "done" box, a QCM too; the ones not done are red. I2 (the user's answers): every
    # date not done yet, the nearest first ("not forgotten because it was the fifth or sixth"); a date ticked
    # today goes to the end, green, and leaves the card the next day.
    monkeypatch.setattr(dates_store, "_now", lambda: EVENING.isoformat(timespec="seconds"))
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    file_id = add_document(conn, subject, "C1.pdf", "cours", [40])
    add_date(conn, file_id, "test", MONDAY, "QCM 1")
    for number in range(1, 6):
        add_date(conn, file_id, "rendu", MONDAY + timedelta(days=number), f"Rendu {number}")
    page, _, _ = make_page(conn)
    assert date_lines(page) == [("QCM 1", "to_do")] + [(f"Rendu {number}", "to_do") for number in range(1, 6)]
    ticked = []
    page.date_done.connect(lambda item, done: ticked.append((item, done)))
    (qcm,) = [line for line in visible(page, QFrame) if line.objectName().startswith("today_date:")][:1]
    visible(qcm, QCheckBox, "date_done")[0].click()
    (item, done), = ticked
    assert item.title == "QCM 1" and done
    dates_store.set_done(conn, item, True)  # what the main window does (the last test)
    page.refresh()
    settle(page)
    assert date_lines(page) == [(f"Rendu {number}", "to_do") for number in range(1, 6)] + [("QCM 1", "done")]
    assert t("state_done") in texts(page)
    # The next day: the QCM ticked yesterday has left the card.
    page.clock = lambda: EVENING + timedelta(days=1)
    page.refresh()
    settle(page)
    assert [title for title, _ in date_lines(page)] == [f"Rendu {number}" for number in range(1, 6)]


def test_the_upcoming_dates_scroll_inside_their_card(qapp):
    # K17 (the user: "its own size about 4 rows, the rest by scrolling"): the card is about 4 rows high, all the
    # dates are in it (the nearest first, I2), and "+6 more ↓" says the others are there, until its end.
    from app.ui.today_page import DATES_SEEN, PeekList

    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    file_id = add_document(conn, subject, "C1.pdf", "cours", [40])
    for number in range(1, 11):
        add_date(conn, file_id, "rendu", MONDAY + timedelta(days=number), f"Rendu {number}")
    page, _, _ = make_page(conn)
    page.resize(1200, 900)
    page.show()
    for _ in range(3):
        qapp.processEvents()
    (rows,) = visible(page, PeekList, "dates_list")
    lines = [line for line in visible(page, QFrame) if line.objectName().startswith("today_date:")]
    assert [title for title, _ in date_lines(page)] == [f"Rendu {number}" for number in range(1, 11)]
    four = sum(line.height() for line in lines[:DATES_SEEN]) + rows.lines.spacing() * (DATES_SEEN - 1)
    assert abs(rows.height() - four) <= 4 and rows.height() < rows.widget().height()
    (hidden,) = visible(page, QLabel, "dates_more")
    assert hidden.text() == t("dates_more", count=6)
    bar = rows.verticalScrollBar()
    bar.setValue(bar.maximum())
    assert hidden.isHidden()
    page.close()


def test_a_ticked_exam_needs_no_more_revision(qapp, monkeypatch):
    monkeypatch.setattr(dates_store, "_now", lambda: EVENING.isoformat(timespec="seconds"))
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    file_id = add_document(conn, subject, "C1.pdf", "cours", [40])
    add_date(conn, file_id, "examen", MONDAY + timedelta(days=3), "Examen écrit")
    page, _, _ = make_page(conn)
    assert visible(page, Card, "exams")
    (exam,) = dates_store.deadline_items(conn)
    assert exam.tickable and dates_store.status(exam, MONDAY) == ("soon", 3)
    dates_store.set_done(conn, exam, True)
    (exam,) = dates_store.deadline_items(conn)
    assert dates_store.status(exam, MONDAY) == ("done", 0)
    page.refresh()
    settle(page)
    assert not visible(page, Card, "exams")
    assert date_lines(page) == [("Examen écrit", "done")]


def test_the_main_window_saves_a_date_ticked_on_today(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(dates_store, "_now", lambda: EVENING.isoformat(timespec="seconds"))
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    file_id = add_document(conn, subject, "C1.pdf", "cours", [40])
    add_date(conn, file_id, "test", MONDAY + timedelta(days=1), "QCM 1")
    window = MainWindow(conn, tmp_path)
    window.today_page.clock = lambda: EVENING
    window.show_page(PAGE_TODAY)
    assert date_lines(window.today_page) == [("QCM 1", "to_do")]
    visible(window.today_page, QCheckBox, "date_done")[0].click()
    assert tuple(conn.execute("SELECT done, done_at FROM deadlines").fetchone()) == (1, "2026-11-16T18:00:00")
    settle(window.today_page)
    assert date_lines(window.today_page) == [("QCM 1", "done")]
    window.close()
