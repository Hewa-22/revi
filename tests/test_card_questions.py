"""Checks for PLAN.md point 42a (2026-12-09): a question that a pop-up card's button asks opens over the card and stays
in front of every window (the user's report: after "Not required" the question opened behind their other windows,
and the card, waiting for it, looked frozen); a window shown while another program has the keyboard, and the main
window brought back, come in front. The questions' exec() is replaced: no event loop runs inside a test."""
from datetime import datetime, timedelta

from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QVBoxLayout

from app import db
from app.ui import main_window, widgets
from app.ui.widgets import asked_on_card, integrate_title_bar, question
from tests.test_planner import MONDAY, add_date, add_document, add_subject
from tests.test_popup_cards import cards, click, make_window
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)


def seen_questions(monkeypatch, answer: str) -> list:
    """Each question's window as it opens (kept in front? where?), answered with its button `answer`."""
    seen = []

    def fake_exec(dialog) -> int:
        dialog.show()   # off screen: placed as it shows
        seen.append((bool(dialog.windowFlags() & Qt.WindowType.WindowStaysOnTopHint), dialog.geometry()))
        dialog.findChild(QPushButton, f"answer:{answer}").click()
        return 0

    monkeypatch.setattr(QDialog, "exec", fake_exec)
    return seen


def test_not_required_on_a_card_asks_over_the_card_in_front_of_every_window(qapp, tmp_path, monkeypatch):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    tp = add_document(conn, subject, "tp9.pdf", "tp", [60])
    add_date(conn, tp, "rendu", MONDAY - timedelta(days=1), "Rendu TP9")
    window, _ = make_window(conn, tmp_path, datetime(2026, 11, 16, 9, 0))
    window.popups.check()
    card = cards(window)["late"]
    seen = seen_questions(monkeypatch, "cancel")
    click(card, "not_required")
    ((in_front, place),) = seen
    screen = QApplication.primaryScreen().availableGeometry()
    assert in_front and screen.contains(place) and place.contains(card.frameGeometry().center())
    assert "late" in cards(window) and not window.isVisible()   # "Cancel": the card stays, the window stays hidden
    # The same question from the Inbox (the app's window is in front): over the window, not kept in front.
    seen.clear()
    window.popups.answer(card.message.id, "not_required")
    assert seen[0][0] is False
    window.close()


def test_a_question_inside_a_window_the_card_opened_stays_over_that_window(qapp, monkeypatch):
    seen = seen_questions(monkeypatch, "yes")
    opened = QDialog()   # a window that the card's button opened (a subject's parts), waiting for its answer
    monkeypatch.setattr(QApplication, "activeModalWidget", lambda: opened)
    with asked_on_card(QRect(500, 400, 300, 150)):
        question(None, "Delete parts", "Sure?", "", [("yes", "Yes", True), ("no", "No", False)], safe="no")
    assert seen[0][0] is False
    opened.deleteLater()


def test_a_window_shown_while_another_program_has_the_keyboard_comes_in_front(qapp, monkeypatch):
    brought = []
    monkeypatch.setattr(widgets, "to_front", brought.append)
    for state, count in ((Qt.ApplicationState.ApplicationInactive, 1), (Qt.ApplicationState.ApplicationActive, 0)):
        monkeypatch.setattr(QApplication, "applicationState", lambda state=state: state)
        window = QDialog()
        QVBoxLayout(window)
        integrate_title_bar(window)
        window.show()
        for _ in range(3):
            qapp.processEvents()   # the moment after it is shown
        assert brought.count(window) == count
        window.close()
        window.deleteLater()


def test_the_window_brought_back_comes_in_front(qapp, tmp_path, monkeypatch):
    brought = []
    monkeypatch.setattr(main_window, "to_front", brought.append)
    window = main_window.MainWindow(db.connect(":memory:"), tmp_path)
    MADE.append(window)
    window.show_and_raise()
    assert brought == [window]
    window.close()
