"""Checks for part 5c (stage 4): O19 "You are behind" only for what is left to study or to hand in (the reviews
before an exam take the free time, the hard ones first; practice answered right is not planned again), O24 no page
scrolls sideways, O25 the cursor of the widget under the mouse put back. A pretend moment: Monday 16 November 2026,
18:00."""
from datetime import date, timedelta
from functools import partial

import pytest
from PySide6.QtWidgets import QFrame

from app import already_studied, dates_store, db, planner, practice_store, progress_store, study_store
from app.i18n import t
from app.ui.exam_page import ExamPage
from app.ui.widgets import ElidedLabel
from tests.test_already_studied import NOW
from tests.test_exam_mode import add_questions
from tests.test_planner import MONDAY, add_date, add_document, add_subject, plan
from tests.test_today_page import MADE, EVENING, texts, visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)
from tests.test_week_view import make_view


# ----- O19: "You are behind" -----

def studied_before(conn, subject: int, count: int, exam_day: date, minutes: int = 240) -> list[int]:
    """`count` lectures you ticked as studied before the app, all covered by one exam."""
    ids = [add_document(conn, subject, f"C{number}.pdf", "cours", [minutes // 2, minutes // 2])
           for number in range(1, count + 1)]
    add_date(conn, ids[0], "examen", exam_day, "Examen")
    already_studied.save(conn, set(ids), ids, NOW)
    return ids


def test_reviews_that_do_not_fit_are_never_behind(qapp):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Programming")
    exam_day = MONDAY + timedelta(days=2)
    studied_before(conn, subject, 12, exam_day)
    result = plan(conn, days=3)
    reviews = [work for work in result.late if work.kind == "review"]
    assert reviews and result.behind == []          # 12 reviews of 60 min cannot fit in 2 evenings
    view, _ = make_view(conn)
    assert visible(view, QFrame, "behind") == []
    # The exam's page says what does not fit, each line with what it is.
    page = ExamPage(conn, {"planner": {}})
    MADE.append(page)
    page.clock = lambda: EVENING
    page.show_exam(next(item for item in dates_store.deadline_items(conn) if item.kind == "examen"))
    shown = texts(page)
    assert t("revision_late", count=len(reviews)) in shown
    assert any(text.startswith(t("block_review", name="C")) for text in shown)


def test_what_is_left_to_study_is_still_behind(qapp):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    lecture = add_document(conn, subject, "C1.pdf", "cours", [50] * 10)
    add_date(conn, lecture, "examen", MONDAY + timedelta(days=2), "Examen")
    result = plan(conn, days=3)
    assert [work.kind for work in result.behind] == ["study"]
    view, _ = make_view(conn)
    (box,) = visible(view, QFrame, "behind")
    (row,) = visible(box, QFrame, f"behind:{lecture}")
    (name,) = visible(row, ElidedLabel, "behind_name")
    (facts,) = visible(row, ElidedLabel, "behind_facts")
    assert name.full_text == "Analyse: C1.pdf" and t("behind_kind_lecture") in facts.full_text


def test_the_reviews_take_the_free_time_and_the_hard_ones_come_first():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Programming")
    exam_day = MONDAY + timedelta(days=6)
    easy, hard = studied_before(conn, subject, 2, exam_day, minutes=120)
    new = add_document(conn, subject, "C3.pdf", "cours", [50, 50])     # not studied yet, also for the exam
    section = study_store.sections_of(conn, hard)[1]["id"]
    progress_store.set_hard(conn, section, True)
    result = plan(conn, days=6)
    order = [(work.row["id"], work.kind) for block in result.blocks for work, _, _ in block.pieces]
    # First what is left to study for the exam, then the reviews: the hard lecture's first.
    assert order.index((new, "study")) < order.index((hard, "review")) < order.index((easy, "review"))


def test_practice_answered_right_in_the_revision_days_is_not_planned_again():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    lecture = add_document(conn, subject, "C1.pdf", "cours", [50])
    add_questions(conn, lecture, 6)
    progress_store.mark_studied(conn, study_store.sections_of(conn, lecture)[0]["id"], True)
    add_date(conn, lecture, "examen", MONDAY + timedelta(days=5), "Examen")

    def questions() -> int:
        return sum(work.questions for work in planner.all_work(conn, planner.make_settings(), MONDAY)
                   if work.kind == "practice")

    assert questions() == 6
    cards = [row["id"] for row in conn.execute("SELECT id FROM cards ORDER BY id")]
    practice_store.record(conn, cards[0], True, "hand", MONDAY - timedelta(days=20))   # before the revision days
    practice_store.record(conn, cards[1], False, "hand", MONDAY)                         # missed: planned again
    for card in cards[2:5]:
        practice_store.record(conn, card, True, "hand", MONDAY)
    assert questions() == 3
    practice_store.record(conn, cards[0], True, "hand", MONDAY)
    practice_store.record(conn, cards[1], True, "hand", MONDAY)
    practice_store.record(conn, cards[5], True, "hand", MONDAY)
    assert questions() == 0


# ----- O24: no page scrolls sideways -----

SCREEN_WIDTH = 1463   # the user's screen at 175 %: the window must fit it
LONG = "Systèmes embarqués et électronique numérique pour les ingénieurs en télécommunications"


def wide_data(conn) -> dict:
    """Pretend data with long names everywhere: subjects, lectures, a TP, dates, questions, a calendar course."""
    subject = add_subject(conn, "Électronique numérique et systèmes embarqués avancés")
    other = add_subject(conn, "Programmation orientée objet et structures de données en Java")
    lectures = [add_document(conn, subject, f"a0{number}/{LONG} partie {number}.pdf", "cours", [50, 50])
                for number in range(1, 4)]
    tp = add_document(conn, other, f"b01/Travail pratique {LONG}.pdf", "tp", [45])
    add_questions(conn, lectures[0], 3)
    add_date(conn, lectures[0], "examen", date.today() + timedelta(days=5), f"Examen écrit {LONG}")
    add_date(conn, tp, "rendu", date.today() + timedelta(days=2), f"Rendu {LONG}")
    conn.execute("INSERT INTO calendar_courses (course, proposed, confirmed, seen_at) VALUES (?, ?, 0, '2026-11-16')",
                 (f"HEIA-FR_{LONG}", subject))
    # O13: an analyzed old exam and a similar exam whose statement holds a long line of code.
    from app import exam_help, old_exams, planner

    old = add_document(conn, subject, f"Anciens examens/2024/Examen {LONG}.pdf", "ancien_examen", [])
    part = conn.execute("SELECT id FROM sections WHERE file_id = ? ORDER BY id", (lectures[0],)).fetchone()[0]
    old_exams.save_analysis(conn, old, f"Anciens examens/2024/Examen {LONG}.pdf", "", "fake", "",
                            exam_help.OldExamAnalysis(exam_year="2024", duration_minutes=120, exercises=[
                                exam_help.ExamExercise(number="1", title_fr=LONG, points=10, kind="calculation",
                                                       parts=[part])]))
    code = "printf(\"%d %s\", " + ", ".join(f"valeur_{number}" for number in range(30)) + ");"
    exam = exam_help.MockExam(title_fr=f"Examen blanc {LONG}", duration_minutes=120, exercises=[
        exam_help.MockExercise(number="1", points=10, kind="code", parts=[part],
                               statement_fr=f"{LONG}\n\n```c\n{code}\n```", statement_translated=LONG,
                               solution_fr=f"```c\n{code}\n```", answer_fr=LONG, check_fr=LONG, sure=False)])
    item = next(item for item in dates_store.deadline_items(conn) if item.kind == "examen")
    old_exams.save_mock(conn, planner.exam_key(item), exam, "fake", "")
    return {"subject": subject, "lectures": lectures, "tp": tp}


def sideways_pages(qapp, window) -> list[str]:
    """Every page, at the window's smallest width: the scroll areas that scroll sideways."""
    from PySide6.QtWidgets import QScrollArea

    from app.ui import main_window

    conn = window.conn
    exam = next(item for item in dates_store.deadline_items(conn) if item.kind == "examen")
    lecture = conn.execute("SELECT id FROM files WHERE document_type = 'cours' ORDER BY id").fetchone()[0]
    subject = conn.execute("SELECT name FROM subjects ORDER BY id").fetchone()[0]
    mock = conn.execute("SELECT id FROM mock_exams").fetchone()[0]

    def open_mock() -> None:
        """O13: a similar exam, its solution and translation open (its code is one long line)."""
        window.show_exam(exam)
        window.show_mock(mock)
        window.mock_page.solutions, window.mock_page.translations = {"1"}, {"1"}
        window.mock_page.refresh()

    openers = [(key, partial(window.show_page, key)) for key in main_window.PAGES
               if key not in (main_window.PAGE_SUBJECT, main_window.PAGE_LECTURE, main_window.PAGE_EXAM,
                              main_window.PAGE_MOCK)]
    openers += [("subject", partial(window.show_subject, subject)), ("lecture", partial(window.show_lecture, lecture)),
                ("exam", partial(window.show_exam, exam)), ("mock", open_mock),
                ("week", partial(window.today_page.show_view, 1)),
                # N4: the months (Today's card, the Deadlines page)
                ("week month", partial(window.today_page.set_dates_view, "month")),
                ("today month", partial(window.today_page.show_view, 0)),
                ("deadlines month", partial(window.show_dates_day, date.today()))]
    found = []
    for name, opener in openers:
        if name == "week":
            window.show_page(main_window.PAGE_TODAY)
        opener()
        # O20: the window follows a page's new smallest width a few rounds later (the layouts up to the window).
        for _ in range(6):
            qapp.processEvents()
        page = window.pages.currentWidget()
        for area in page.findChildren(QScrollArea):
            if area.widget() is None or not area.isVisibleTo(window):
                continue
            if area.horizontalScrollBar().maximum() > 0:
                found.append(f"{name}: {area.horizontalScrollBar().maximum()} px")
    window.today_page.show_view(0)
    window.today_page.set_dates_view("list")
    window.deadlines_page.set_view("list")
    return found


@pytest.mark.parametrize("language", ["en", "fr", "ar"])
def test_no_page_scrolls_sideways_at_the_windows_smallest_width(qapp, tmp_path, monkeypatch, language):
    from PySide6.QtCore import Qt

    from app import i18n
    from app.ui.main_window import MainWindow
    from app.ui.theme import theme

    monkeypatch.setattr(i18n, "LANGUAGE", language)
    look = theme.Theme("light", language)
    look.apply(qapp)
    monkeypatch.setattr(theme, "_current", look)
    qapp.setLayoutDirection(Qt.LayoutDirection.RightToLeft if language == "ar" else Qt.LayoutDirection.LeftToRight)
    try:
        conn = db.connect(":memory:")
        wide_data(conn)
        window = MainWindow(conn, tmp_path)
        MADE.append(window)
        window.show()
        window.resize(1, 700)   # as narrow as it gets
        qapp.processEvents()
        assert window.width() <= SCREEN_WIDTH
        assert sideways_pages(qapp, window) == []
    finally:
        qapp.setLayoutDirection(Qt.LayoutDirection.LeftToRight)


def test_no_part_of_a_page_shows_as_a_window_of_its_own(qapp, tmp_path):
    """R9 (round 1): a part of a page made visible before it had a parent was a small window of its own (the app's icon,
    its title bar's buttons) until it was put into its layout: each tick of the AI page's cards while the page filled
    them (about a second), the minutes of a lecture's parts, and at every start the subject page's week and dates
    cards and Practice's "Translation"; also a pop-up card's detail and Settings' "Restart now" line. Every page
    opened, the AI page's cards ticked, a pop-up card, Settings waiting for a restart: the only window is the main
    window (and the card, a window of its own type)."""
    from datetime import datetime

    from PySide6.QtCore import QEvent, QObject, Qt
    from PySide6.QtWidgets import QMainWindow

    from app import popups
    from app.ui import main_window
    from app.ui.popup_card import PopupCard
    from app.ui.week_cards import TickCard

    class Windows(QObject):
        def __init__(self):
            super().__init__()
            self.found: list[str] = []

        def eventFilter(self, watched, event) -> bool:
            # A window of the app is the main window, or a dialog, a tool, a pop-up or a tooltip (their own types).
            if (event.type() == QEvent.Type.Show and watched.isWidgetType() and watched.isWindow()
                    and watched.windowType() == Qt.WindowType.Window and not isinstance(watched, QMainWindow)):
                self.found.append(f"{type(watched).__name__} {watched.objectName()!r}")
            return False

    windows = Windows()
    qapp.installEventFilter(windows)
    try:
        conn = db.connect(":memory:")
        wide_data(conn)
        window = main_window.MainWindow(conn, tmp_path)
        MADE.append(window)
        window.show()
        sideways_pages(qapp, window)
        window.show_page(main_window.PAGE_AI)
        qapp.processEvents()
        for card in [card for card in window.ai_page.findChildren(TickCard)
                     if card.isVisibleTo(window) and card.box.isVisibleTo(card)][:4]:
            card.set_ticked(True)   # the products' cards are made again
            qapp.processEvents()
        stop = {"until": "2026-11-25T15:00", "exact": True, "files": 2, "products": 1,   # a card with a detail
                "since": "2026-11-25T14:00:00", "reason": "limit"}
        message = popups.Message(1, "ai_stop:1", "ai_stop", True, None, stop, "2026-11-25T14:00:00", None, None,
                                 None, None)
        card = PopupCard(message, popups.describe(message, datetime(2026, 11, 25).date()), 5)
        MADE.append(card)
        window.settings_page.restart_needed = True
        window.show_page(main_window.PAGE_SETTINGS)
        window.settings_page.build()
        qapp.processEvents()
    finally:
        qapp.removeEventFilter(windows)
    assert windows.found == []


def test_a_list_follows_its_choices_and_a_shortened_name_keeps_its_dots_at_its_end(qapp):
    """The batch of checks of stage 4: in a row that wraps, a list measured while empty stayed a few letters wide;
    in Arabic, a shortened French name showed its "…" at its start."""
    from PySide6.QtWidgets import QCheckBox, QComboBox

    from app.ui.theme import theme
    from app.ui.widgets import hand, short_check

    box = hand(QComboBox())
    MADE.append(box)
    empty = box.sizeHint().width()
    box.addItem("Électronique numérique")
    assert box.sizeHint().width() > empty                      # it follows its choices
    box.addItem(LONG * 3)
    # What a row gives it (a layout bounds the wish by the maximum).
    assert box.sizeHint().boundedTo(box.maximumSize()).width() == theme.size("choice-max-width")
    check = short_check(hand(QCheckBox(f"a01/{LONG} partie 1.pdf")))
    MADE.append(check)
    assert check.text().startswith("⁨") and check.text().endswith("…")
    assert check.toolTip() == f"a01/{LONG} partie 1.pdf"


def test_a_list_shows_its_own_widest_choice_whole(qapp, monkeypatch):
    """The batch of checks of stage 9: every list cut its own widest choice with "…" (a margin of 2 pixels and a
    finer measure than Qt's own): Settings showed "Son…" for Sonnet. A choice wider than the maximum still gets it.
    With the app's own look (the module's next tests get the plain one back: conftest)."""
    from PySide6.QtWidgets import QComboBox

    from app.ui.theme import theme
    from app.ui.widgets import ShortChoices, hand

    look = theme.Theme("light", "en")
    look.apply(qapp)
    monkeypatch.setattr(theme, "_current", look)
    box = hand(QComboBox())
    MADE.append(box)
    for text in ("Haiku", "Sonnet", "Opus", "Fable", "Max (uses the most)", "14 days after reading", "Wednesday"):
        box.addItem(text)
    box.ensurePolished()
    box.resize(box.sizeHint())   # what a row gives it
    for index in range(box.count()):
        box.setCurrentIndex(index)
        assert ShortChoices.shown_text(box) == box.currentText()
    box.addItem(LONG * 3)
    box.resize(box.sizeHint().boundedTo(box.maximumSize()))
    box.setCurrentIndex(box.count() - 1)
    assert "…" in ShortChoices.shown_text(box)


# ----- O25: the cursor put back after an edge -----

def windows_message(hit: int, window: int = 7):
    """A pretend WM_SETCURSOR as Windows gives it (the tests' offscreen platform has no real ones)."""
    import ctypes
    from ctypes import wintypes

    from app.ui import window_cursor

    msg = wintypes.MSG()
    msg.hWnd, msg.message, msg.lParam = window, window_cursor.WM_SETCURSOR, (0x0200 << 16) | (hit & 0xFFFF)
    return msg, ctypes.addressof(msg)


def test_after_an_edge_the_cursor_of_the_widget_under_the_mouse_comes_back(qapp):
    from PySide6.QtCore import QByteArray, Qt
    from PySide6.QtGui import QCursor
    from PySide6.QtWidgets import QApplication, QLabel, QWidget

    from app.ui import window_cursor
    from app.ui.widgets import push_button

    window = QWidget()
    MADE.append(window)
    button, text = push_button("Start"), QLabel("words", window)
    button.setParent(window)
    disabled = push_button("Later")
    disabled.setParent(window)
    disabled.setEnabled(False)
    keeper = window_cursor.CursorKeeper()
    asked, under = [], [button]
    keeper.set_cursor = asked.append
    keeper.widget_at = lambda: under[0]
    kind = QByteArray(b"windows_generic_MSG")

    def send(hit: int) -> tuple:
        _msg, address = windows_message(hit)
        return keeper.nativeEventFilter(kind, address)

    assert send(window_cursor.HTCLIENT) == (False, 0) and asked == []      # inside from the start: Qt's own
    assert send(12) == (False, 0)                                           # the top edge: Windows' arrows
    assert send(window_cursor.HTCLIENT) == (True, 1) and asked == [32649]   # back inside: the button's hand
    assert send(window_cursor.HTCLIENT) == (False, 0) and asked == [32649]  # then Qt's own again
    for widget, number in ((text, 32512), (disabled, 32512)):               # a text, a disabled button: the arrow
        under[0] = widget
        send(15)                                                            # the bottom edge
        send(window_cursor.HTCLIENT)
        assert asked[-1] == number
    # A cursor the app shows on purpose (a long work's) is Qt's.
    QApplication.setOverrideCursor(QCursor(Qt.CursorShape.WaitCursor))
    try:
        send(2)
        assert send(window_cursor.HTCLIENT) == (False, 0)
    finally:
        QApplication.restoreOverrideCursor()
    assert window_cursor.install(qapp) is None   # only on Windows' own platform, not the tests' offscreen one
