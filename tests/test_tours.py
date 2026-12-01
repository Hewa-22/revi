"""V6 (Revi, PLAN.md point 31): a page's tour, the first time it opens: a spotlight with a small card ("Back", "Next",
"Skip tour"); seen once (config.json's "tours"); the page's "?" shows it again ("Take the tour again"); never by itself
in a test or a hidden check, over another window, or while the window is hidden."""
from datetime import date, datetime
from functools import partial

import pytest
from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

from app import dates_store, db, i18n, popups, progress_store, study_store
from app.i18n import t
from app.ui import main_window, tour
from app.ui.tour_steps import TOURS
from tests.test_daily_interface import wide_data
from tests.test_motion import finish, moving  # noqa: F401  (moving: a fixture)
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

# The steps whose part these pretend data do not show (nothing runs or waits for the AI).
ABSENT = {("ai", "queue")}


def make_window(tmp_path, data: bool = True):
    conn = db.connect(":memory:")
    if data:
        lectures = wide_data(conn)["lectures"]
        now = datetime.combine(date.today(), datetime.min.time()).replace(hour=9)
        popups.save(conn, popups.candidates(conn, now), now)   # the Inbox's messages
        first = study_store.sections_of(conn, lectures[0])[0]
        progress_store.add_time(conn, first["id"], 600, "timer")   # Today's "where you stopped"
    window = main_window.MainWindow(conn, tmp_path)
    MADE.append(window)
    window.show()
    return window


def openers(window) -> dict:
    """How each page with a tour opens (the pages opened from a card need one of theirs)."""
    conn = window.conn
    found = {key: partial(window.show_page, key) for key in TOURS}
    exam = next(item for item in dates_store.deadline_items(conn) if item.kind == "examen")
    lecture = conn.execute("SELECT id FROM files WHERE document_type = 'cours' ORDER BY id").fetchone()[0]
    subject = conn.execute("SELECT name FROM subjects ORDER BY id").fetchone()[0]
    mock = conn.execute("SELECT id FROM mock_exams").fetchone()[0]

    def open_mock() -> None:
        window.show_exam(exam)
        window.show_mock(mock)

    found.update(subject=partial(window.show_subject, subject), lecture=partial(window.show_lecture, lecture),
                 exam=partial(window.show_exam, exam), mock=open_mock)
    return found


def settle(qapp) -> None:
    for _ in range(6):
        qapp.processEvents()


def help_panel():
    return next((widget for widget in QApplication.topLevelWidgets()
                 if widget.objectName() == "help_panel" and widget.isVisible()), None)


def test_every_page_has_its_tour_and_its_question_mark_shows_it_again(qapp, tmp_path):
    window = make_window(tmp_path)
    assert set(TOURS) == set(main_window.PAGES)
    for key, opener in openers(window).items():
        opener()
        settle(qapp)
        assert window.shown_page() == key
        page = window.pages.currentWidget()
        missing = [step.key for step in TOURS[key] if not tour._found(step, window) and (key, step.key) not in ABSENT]
        assert missing == [], key
        for step in TOURS[key]:
            assert t(f"tour_{key}_{step.key}_title") != f"tour_{key}_{step.key}_title"
            assert t(f"tour_{key}_{step.key}_text") != f"tour_{key}_{step.key}_text"
        (button,) = page.findChildren(QPushButton, "page_help")
        assert callable(getattr(button, "tour", None)), key
        button.click()
        panel = help_panel()
        assert panel is not None and panel.findChild(QPushButton, "tour_again").text() == t("tour_again")
        panel.findChild(QPushButton, "tour_again").click()
        settle(qapp)
        assert help_panel() is None
        overlay = window.tours.overlay
        assert overlay is not None and overlay.key == key and overlay.isVisible()
        steps = [step.key for step in overlay.steps]
        assert steps == [step.key for step in TOURS[key] if (key, step.key) not in ABSENT], key
        overlay.skip()
        settle(qapp)
        assert window.tours.overlay is None and key in window.config["tours"]["seen"]


def test_a_tour_never_starts_by_itself_in_the_tests(qapp, tmp_path):
    window = make_window(tmp_path)
    window.show_page(main_window.PAGE_PRACTICE)
    assert window.tours.pending == "practice"
    window.tours._try()
    assert window.tours.overlay is None and not window.tours.by_itself()


def test_the_first_time_a_page_opens_its_tour_comes_once(qapp, tmp_path, monkeypatch):
    window = make_window(tmp_path)
    kept = []
    window.tours.keep = lambda path, value: kept.append((path, list(value)))
    window.tours.by_itself = lambda: True
    monkeypatch.setattr(window, "isActiveWindow", lambda: True)
    window.show_page(main_window.PAGE_PRACTICE)
    settle(qapp)   # the tour waits DELAY_MS: the page is laid out
    window.tours._try()
    overlay = window.tours.overlay
    assert overlay is not None and overlay.key == "practice"
    assert overlay.card.count.text() == t("tour_count", step=1, count=2) and not overlay.card.back.isVisible()
    overlay.card.next.click()
    assert overlay.card.count.text() == t("tour_count", step=2, count=2)
    assert overlay.card.next.text() == t("tour_done") and overlay.card.back.isVisibleTo(overlay.card)
    overlay.card.back.click()
    assert overlay.index == 0
    overlay.card.next.click()
    overlay.card.next.click()   # "Done"
    settle(qapp)
    assert window.tours.overlay is None and kept == [(("tours", "seen"), ["practice"])]
    window.show_page(main_window.PAGE_TODAY)
    window.show_page(main_window.PAGE_PRACTICE)
    assert window.tours.pending == ""   # seen: it does not come again by itself
    window.tours._try()
    assert window.tours.overlay is None


def test_not_over_another_window_nor_while_the_window_is_hidden(qapp, tmp_path, monkeypatch):
    window = make_window(tmp_path)
    window.tours.by_itself = lambda: True
    monkeypatch.setattr(window, "isActiveWindow", lambda: True)
    window.show_page(main_window.PAGE_MARKS)
    assert window.tours.may_start()
    question = QDialog(window)
    question.setWindowModality(Qt.WindowModality.ApplicationModal)
    question.show()
    try:
        assert QApplication.activeModalWidget() is question and not window.tours.may_start()
    finally:
        question.close()
        question.deleteLater()
    assert window.tours.may_start()
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)   # a hidden check's window
    assert not window.tours.may_start()
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, False)
    monkeypatch.setattr(window, "isActiveWindow", lambda: False)   # another program in front
    assert not window.tours.may_start()


def test_another_page_or_the_tray_ends_a_tour_that_comes_again(qapp, tmp_path):
    window = make_window(tmp_path)
    window.show_page(main_window.PAGE_DEADLINES)
    assert window.tours.replay("deadlines")
    window.show_page(main_window.PAGE_MARKS)
    settle(qapp)
    assert window.tours.overlay is None and "deadlines" not in window.config["tours"]["seen"]
    assert window.tours.replay("marks")
    window.hide()   # to the tray
    settle(qapp)
    assert window.tours.overlay is None and "marks" not in window.config["tours"]["seen"]


def test_the_keys_of_a_tour(qapp, tmp_path):
    window = make_window(tmp_path)
    window.show_page(main_window.PAGE_TODAY)
    assert window.tours.replay("today")
    overlay = window.tours.overlay
    count = len(overlay.steps)
    overlay.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))
    assert overlay.index == 1
    overlay.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Left, Qt.KeyboardModifier.NoModifier))
    assert overlay.index == 0 and count >= 3
    overlay.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
    settle(qapp)
    assert window.tours.overlay is None and "today" in window.config["tours"]["seen"]


def test_a_step_whose_part_is_not_there_is_left_out_and_an_empty_page_waits(qapp, tmp_path):
    window = make_window(tmp_path, data=False)
    window.show_page(main_window.PAGE_SUBJECTS)
    settle(qapp)
    assert window.tours.replay("subjects")
    assert [step.key for step in window.tours.overlay.steps] == ["add", "sites"]   # no subject yet
    window.tours.overlay.skip()
    window.show_page(main_window.PAGE_INBOX)
    settle(qapp)
    assert not window.tours.replay("inbox")   # no message yet: its tour waits, not seen
    assert "inbox" not in window.config["tours"]["seen"]


@pytest.mark.parametrize("language", ["en", "ar"])
def test_the_light_holds_its_part_and_the_card_stays_inside_the_window(qapp, tmp_path, monkeypatch, language):
    from app.ui.theme import theme

    monkeypatch.setattr(i18n, "LANGUAGE", language)
    look = theme.Theme("light", language)
    look.apply(qapp)
    monkeypatch.setattr(theme, "_current", look)
    qapp.setLayoutDirection(Qt.LayoutDirection.RightToLeft if language == "ar" else Qt.LayoutDirection.LeftToRight)
    try:
        window = make_window(tmp_path)
        window.resize(1, 640)   # as small as it gets
        settle(qapp)
        for key, opener in openers(window).items():
            opener()
            settle(qapp)
            assert window.tours.replay(key), key
            overlay = window.tours.overlay
            for number in range(len(overlay.steps)):
                settle(qapp)
                card, area = overlay.card.geometry(), overlay.rect()
                assert area.contains(card), (key, overlay.steps[number].key, card, area)
                assert not overlay.light.isEmpty() and area.contains(overlay.light.toAlignedRect()), (key, number)
                overlay.go_next()
            settle(qapp)
            assert window.tours.overlay is None
    finally:
        qapp.setLayoutDirection(Qt.LayoutDirection.LeftToRight)


def test_the_light_moves_to_the_next_part_and_the_card_follows(qapp, tmp_path, moving):
    window = make_window(tmp_path)
    window.show_page(main_window.PAGE_DEADLINES)
    settle(qapp)
    assert window.tours.replay("deadlines")
    overlay = window.tours.overlay
    first = QRectF(overlay.light)
    assert overlay.moving is None and overlay.card.isVisible()   # the first step: at once
    overlay.go_next()
    assert overlay.moving is not None and not overlay.card.isVisible()   # the light moves, the card waits
    finish(overlay.moving)
    assert overlay.light == overlay.goal and overlay.light != first and overlay.card.isVisible()
    overlay.skip()
