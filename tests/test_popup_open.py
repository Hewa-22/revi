"""Checks for part G2 of the second fix round (PLAN.md point 19): a click on a pop-up card itself opens
the page it is about (after a short flight toward the app), and the card counts as read."""
from datetime import datetime

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from app import db, popups
from app.ui import motion
from app.ui.main_window import PAGE_SETTINGS, PAGE_TODAY, MainWindow
from tests.test_planner import add_subject
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

NOW = datetime(2026, 11, 19, 18, 0)


def click(card) -> None:
    point = QPointF(30, 30)
    for kind in (QMouseEvent.Type.MouseButtonPress, QMouseEvent.Type.MouseButtonRelease):
        QApplication.sendEvent(card, QMouseEvent(kind, point, card.mapToGlobal(point), Qt.MouseButton.LeftButton,
                                                 Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))


def test_a_click_on_a_card_opens_its_page_and_counts_as_read(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(motion, "_enabled", False)       # the flight ends at once
    conn = db.connect(":memory:")
    web = add_subject(conn, "Web")
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    window.popups.sound = lambda: None
    data = {"count": 2, "subject": "Web", "days": 3, "items": [], "title": "x", "reason": "days",
            "first": {"start": "19:15", "subject": "Web", "document": "Cours A01"}}
    messages = {message.kind: message for message in popups.save(
        conn, [popups.Candidate("plan:1", "plan", None, data), popups.Candidate("quiet:1", "quiet", web, data),
               popups.Candidate("login:1", "login", None, data)], NOW)}
    plan, quiet, login = messages["plan"], messages["quiet"], messages["login"]
    window.show_page(PAGE_SETTINGS)
    card = window.popups.show_card(plan)
    card.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    click(card)
    assert window.pages.currentWidget() is window.today_page and window._page_shown == PAGE_TODAY
    assert plan.id not in window.popups.cards and popups.get(conn, plan.id).done_at is not None
    window.popups.open_card(window.popups.show_card(quiet).message.id)
    assert window.pages.currentWidget() is window.subject_page and window.subject_page.subject == "Web"
    window.popups.open_card(window.popups.show_card(login).message.id)
    assert window.pages.currentWidget() is window.settings_page
    window.close()
