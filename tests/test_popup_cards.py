"""Checks for Stage 10's cards, their buttons and the Inbox page, in the main window, with a pretend
moment (no card ever reaches the real screen: the tests run off screen) and no sound."""
from datetime import datetime, timedelta

from PySide6.QtWidgets import QPushButton

from app import db, popups, recap, scanner
from app.i18n import t
from app.ui.main_window import PAGE_DEADLINES, PAGE_INBOX, PAGE_TODAY, MainWindow
from app.ui.popup_card import PopupCard
from tools import make_samples
from tests.test_planner import MONDAY, add_date, add_document, add_subject
from tests.test_today_page import MADE, texts, visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)


def make_window(conn, tmp_path, now: datetime, recap_day: str = recap.OFF) -> tuple[MainWindow, list]:
    """M8: the week's recap is off unless a test turns it on (these days are within two days of a Sunday 18:00)."""
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    window.popups.settings.recap_day = recap_day
    sounds = []
    window.popups.clock = lambda: now
    window.popups.sound = lambda: sounds.append(True)
    return window, sounds


def cards(window: MainWindow) -> dict[str, PopupCard]:
    for card in window.popups.cards.values():
        MADE.append(card)
    return {card.message.kind: card for card in window.popups.cards.values()}


def click(card: PopupCard, action: str) -> None:
    """One of the card's buttons; "close" is its ×."""
    card.findChild(QPushButton, "popup_close" if action == "close" else f"popup:{action}").click()


def test_every_card_has_a_clock_that_brings_it_back_later(qapp, tmp_path, monkeypatch):
    """40: a small clock beside ×, on every card: its menu (15 minutes, 1 hour, 3 hours, tomorrow) puts the card off
    until then."""
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    tp = add_document(conn, subject, "tp1.pdf", "tp", [60])
    add_date(conn, tp, "rendu", MONDAY - timedelta(days=1), "Rendu TP1")
    now = datetime(2026, 11, 16, 9, 0)
    window, _sounds = make_window(conn, tmp_path, now)
    window.popups.check()
    shown = cards(window)
    assert shown and all(card.findChild(QPushButton, "popup_snooze") for card in shown.values())
    card = shown["late"]
    chosen = []
    monkeypatch.setattr(PopupCard, "show_menu", lambda self, menu, button: (
        chosen.append([action.text() for action in menu.actions()]),
        next(action for action in menu.actions() if action.objectName() == "popup_snooze:60").trigger()))
    card.findChild(QPushButton, "popup_snooze").click()
    assert chosen == [[t("pop_snooze_15"), t("pop_snooze_60"), t("pop_snooze_180"), t("pop_snooze_0")]]
    assert "late" not in cards(window)
    message = popups.get(conn, card.message.id)
    assert message.later_day == (now + timedelta(hours=1)).isoformat(timespec="seconds") and message.done_at is None
    window.close()


def test_an_urgent_card_rings_stays_and_its_answer_is_saved(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    tp = add_document(conn, subject, "tp1.pdf", "tp", [60])
    add_date(conn, tp, "rendu", MONDAY - timedelta(days=1), "Rendu TP1")
    window, sounds = make_window(conn, tmp_path, datetime(2026, 11, 16, 3, 0))  # at night: urgent anyway
    window.popups.check()
    (card,) = cards(window).values()
    assert card.message.kind == "late" and sounds == [True]
    assert t("pop_late_title") in texts(card) and "Rendu TP1 · Web" in texts(card)
    assert popups.unread_count(conn) == 1
    # The same check a minute later: no second card, no second sound.
    window.popups.check()
    assert len(window.popups.cards) == 1 and sounds == [True]
    click(card, "handed_in")
    assert conn.execute("SELECT done FROM deadlines").fetchone()[0] == 1
    assert window.popups.cards == {}
    assert popups.inbox(conn)[0].done_at is not None
    window.close()


def test_a_non_urgent_card_goes_into_the_inbox_by_itself(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    add_document(conn, subject, "C1.pdf", "cours", [50, 50], found=MONDAY - timedelta(days=20))
    window, sounds = make_window(conn, tmp_path, datetime(2026, 11, 16, 19, 30))
    window.popups.check()
    shown = cards(window)
    assert list(shown) == ["plan"] and sounds == []   # today's plan first; silent
    window.popups.remove_card(shown["plan"].message.id)   # what the card's timer does after 5 minutes
    message = next(message for message in popups.inbox(conn) if message.kind == "plan")
    assert message.shown_at and message.read_at is None
    # The other things wait: 45 minutes later the next one comes ("quiet": nothing studied for 20 days).
    window.popups.clock = lambda: datetime(2026, 11, 16, 20, 16)
    window.popups.check()
    assert list(cards(window)) == ["quiet"]
    window.close()


def test_the_buttons_of_the_cards(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    add_document(conn, subject, "C1.pdf", "cours", [50, 50], found=MONDAY - timedelta(days=20))
    window, _ = make_window(conn, tmp_path, datetime(2026, 11, 16, 8, 0))
    window.popups.check()
    plan = cards(window)["plan"]
    click(plan, "day_off")
    assert conn.execute("SELECT day FROM days_off").fetchone()[0] == "2026-11-16"
    # On a day off: no non-urgent card at all.
    window.popups.clock = lambda: datetime(2026, 11, 16, 19, 30)
    window.popups.check()
    assert window.popups.cards == {}
    conn.execute("DELETE FROM days_off")
    # The next day: its plan first (× closes it); 45 minutes later "quiet", which "Later" puts off to tomorrow.
    window.popups.clock = lambda: datetime(2026, 11, 17, 19, 30)
    window.popups.check()
    click(cards(window)["plan"], "close")
    window.popups.clock = lambda: datetime(2026, 11, 17, 20, 16)
    window.popups.check()
    quiet = cards(window)["quiet"]
    click(quiet, "later")
    assert window.popups.cards == {}
    assert next(message for message in popups.inbox(conn) if message.kind == "quiet").later_day == "2026-11-18"
    window.close()


def test_the_inbox_page(qapp, tmp_path):
    conn = db.connect(":memory:")
    now = datetime(2026, 11, 16, 19, 0)
    popups.save(conn, [popups.Candidate("q", "quiet", None, {"subject": "Web", "days": 9}),
                       popups.Candidate("s", "stopped", None, {"subject": "Web", "days": 3})], now)
    window, _ = make_window(conn, tmp_path, now)
    window.inbox_page.clock = lambda: now
    window.refresh()
    assert popups.unread_count(conn) == 2
    window.show_page(PAGE_INBOX)
    page = window.inbox_page
    assert t("inbox_unread", count=2) in page.eyebrow.full_text
    first = popups.inbox(conn)[0]
    visible(page, QPushButton, f"delete:{first.id}")[0].click()
    assert len(popups.inbox(conn)) == 1
    # Leaving the Inbox: what you saw is read.
    window.show_page(PAGE_TODAY)
    assert popups.unread_count(conn) == 0
    window.show_page(PAGE_INBOX)
    visible(page, QPushButton, "delete_read")[0].click()
    assert popups.inbox(conn) == [] and t("inbox_empty") in texts(page)
    window.close()


def test_the_inbox_asks_first_then_by_day_and_a_click_opens_its_page(qapp, tmp_path):
    # K13: what still waits for you first, then Today, Yesterday, Earlier. K14: a click on a message opens its page.
    conn = db.connect(":memory:")
    now = datetime(2026, 11, 16, 19, 0)
    popups.save(conn, [popups.Candidate("old", "quiet", None, {"subject": "Web", "days": 9})], now - timedelta(days=3))
    popups.save(conn, [popups.Candidate("y", "stopped", None, {"subject": "Web", "days": 3})], now - timedelta(days=1))
    popups.save(conn, [popups.Candidate("a", "analyze", None, {"count": 2}),
                       popups.Candidate("p", "quiet", None, {"subject": "Web", "days": 5})], now)
    window, _ = make_window(conn, tmp_path, now)
    window.inbox_page.clock = lambda: now
    window.show_page(PAGE_INBOX)
    page = window.inbox_page
    titles = [text for text in texts(page) if text in (t("inbox_group_waiting", count=1), t("inbox_group_today"),
                                                        t("inbox_group_yesterday"), t("inbox_group_earlier"))]
    assert titles == [t("inbox_group_waiting", count=1), t("inbox_group_today"), t("inbox_group_yesterday"),
                      t("inbox_group_earlier")]
    analyze = next(message for message in popups.inbox(conn) if message.kind == "analyze")
    from app.ui.widgets import Card
    row = next(card for card in page.findChildren(Card) if card.objectName() == f"message:{analyze.id}")
    assert row.clickable
    row.clicked.emit()
    assert window.pages.currentWidget() is window.ai_page
    message = popups.get(conn, analyze.id)
    assert message.read_at and not message.done_at   # read; it may still be answered
    window.close()


def test_the_analysis_question_becomes_a_pop_up(qapp, tmp_path, monkeypatch):
    (tmp_path / "Analyse").mkdir()
    make_samples.make_pdf(tmp_path / "Analyse" / "C1.pdf")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    window, _ = make_window(conn, tmp_path, datetime(2026, 11, 16, 19, 30))
    announced = []
    window.analysis.new_waiting.connect(announced.append)
    window.analysis.by_popup = True          # what PopupControl.start() does in the real app
    window.analysis.after_scan()
    assert announced == []                   # the card says it
    window.popups.check()
    card = cards(window)["analyze"]
    assert t("pop_analyze_title", count=1) in texts(card)
    click(card, "analyze")
    assert window.pages.currentWidget() is window.ai_page    # G3: the AI page
    window.close()


def test_a_card_button_can_open_a_page(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    tp = add_document(conn, subject, "tp1.pdf", "tp", [60])
    add_date(conn, tp, "rendu", MONDAY + timedelta(days=1), "Rendu TP2")
    window, _ = make_window(conn, tmp_path, datetime(2026, 11, 16, 9, 0))
    window.popups.check()
    click(cards(window)["due"], "dates")
    assert window.pages.currentWidget() is window.deadlines_page
    assert PAGE_DEADLINES in window.sidebar.buttons
    window.close()


def test_neutral_words_and_x_brings_the_card_back_in_an_hour(qapp, tmp_path):
    """K18: "Done" and "Due today", not "hand in"; × says when the card comes back, and it does."""
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    tp = add_document(conn, subject, "tp7.pdf", "tp", [60])
    add_date(conn, tp, "rendu", MONDAY, "TP07.1 : site en ligne sur le VPS")
    now = [datetime(2026, 11, 16, 14, 0)]
    window, sounds = make_window(conn, tmp_path, now[0])
    window.popups.clock = lambda: now[0]
    window.popups.check()
    card = cards(window)["due"]   # today's plan may come too
    words = " ".join(texts(card)).lower()
    assert card.message.kind == "due" and t("pop_due_today").lower() in words and "hand" not in words
    assert card.findChild(QPushButton, "popup:handed_in").text() == t("pop_handed_in") == "Done"
    close = card.findChild(QPushButton, "popup_close")
    assert close.toolTip() == t("pop_close_remind", delay=t("settings_remind_60"))
    now[0] = datetime(2026, 11, 16, 14, 5)
    click(card, "close")
    assert "due" not in cards(window) and sounds == [True]
    now[0] = datetime(2026, 11, 16, 15, 4)
    window.popups.check()
    assert "due" not in cards(window)
    now[0] = datetime(2026, 11, 16, 15, 5)
    window.popups.check()
    assert "due" in cards(window) and sounds == [True, True]
    # A card that is not about due work: × closes it as before.
    assert window.popups._close_tip(popups.Message(9, "plan:x", "plan", False, None, {}, "", None, None, None,
                                                   None)) == t("pop_close")
    window.close()


def test_nothing_on_a_card_is_cut(qapp, monkeypatch):
    """The checks of 5p1 and 5p2: "Claude stopped" had its three buttons in one row, wider than the card: every one was
    cut, and the card, measured at that width, cut its last line of text (in English "Continue when it comes back"
    too). Every kind of card in the three languages, with the app's look: its buttons whole, its texts whole."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel

    from app import i18n
    from app.ui.theme import theme

    now = datetime(2026, 11, 25, 14, 0)
    item = {"title": "TP07.1 : site en ligne sur le VPS", "subject": "Technologie Internet", "due_date": "2026-11-25",
            "due_time": "08:15", "kind": "examen", "color": 2, "key": "x"}
    stop = {"until": "2026-11-25T15:00", "exact": True, "files": 2, "products": 1, "since": "2026-11-25T14:00:00"}
    samples = [("late", {**item, "due_date": "2026-11-24"}), ("due", item), ("exam", item), ("analyze", {"count": 3}),
               ("soon", {"items": [{**item, "due_date": "2026-11-28"}] * 3}),
               ("plan", {"count": 2, "first": {"start": "19:15", "subject": "Programming", "document": "Cours 3",
                                               "color": 0}}),
               ("stopped", {"days": 5, "subject": "Electronique"}), ("quiet", {"subject": "TeleInfo", "days": 9}),
               ("hard", {"section": "Loi d'Ohm", "document": "Cours 2", "subject": "Electronique"}),
               ("update", {"what": ["Cours 5", "TP 3", "Série 4", "Corrigé"], "subject": "Programming", "color": 1}),
               ("login", {"reason": "days", "days": 12}), ("behind", {"count": 4}), ("screen", {"login": True}),
               ("revision", {"title": "Examen", "subject": "Electronique", "color": 1}),
               # O15: with its field and the parts to choose; a subject without parts; the old ones together
               ("mark", {**item, "has_parts": True, "part_id": None, "parts": [[1, "Travaux écrits"], [2, "QCM"]],
                         "levels": ["TBA", "A", "NA"]}),
               ("mark", {**item, "has_parts": False, "proposal": "Examen écrit · 60 %, Travaux pratiques · 40 %"}),
               ("marks_old", {"count": 12, "keys": []})]
    samples += [("ai_stop", {**stop, "reason": reason}) for reason in
                ("limit", "offline", "no_answer", "login", "subscription", "not_installed", "script", "model")]
    cut = []
    try:
        for language in ("en", "fr", "ar"):
            monkeypatch.setattr(i18n, "LANGUAGE", language)
            look = theme.Theme("dark", language)
            look.apply(qapp)
            monkeypatch.setattr(theme, "_current", look)
            qapp.setLayoutDirection(Qt.LayoutDirection.RightToLeft if language == "ar" else
                                    Qt.LayoutDirection.LeftToRight)
            for number, (kind, data) in enumerate(samples, start=1):
                message = popups.Message(number, f"{kind}:{number}", kind, kind in popups.URGENT_KINDS, None, data,
                                         now.isoformat(), None, None, None, None)
                card = PopupCard(message, popups.describe(message, now.date()), 5)
                MADE.append(card)
                card.show()
                card.adjustSize()   # what PopupControl.place() does
                qapp.processEvents()
                name = f"{language} {kind} {data.get('reason', '')}"
                cut += [f"{name}: {button.text()}" for button in card.findChildren(QPushButton)
                        if button.isVisible() and button.width() < button.sizeHint().width()]
                cut += [f"{name}: {text.text()[:30]}" for text in card.findChildren(QLabel) if text.isVisible()
                        and text.wordWrap() and text.height() < text.heightForWidth(text.width())]
                card.close()
    finally:
        qapp.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    assert not cut, cut
