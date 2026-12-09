"""Checks for part 5k (stage 4): P38 an urgent card still on the screen when the app stopped comes again at the
start, and "Later" brings back a hard part's or a revision's card the next day; P40 an old message says its day as it
is now, "Delete read" keeps what waits for an answer, a deleted message never pops up, and a bug that repeats while
the window is hidden gives one notification an hour. (P39, the recap's week: tests/test_recap.py.)"""
from datetime import date, datetime, timedelta

import shiboken6
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QMenu, QPushButton, QWidget

from app import dates_store, db, planner, popups, progress_store, study_store
from app.i18n import t
from app.ui.widgets import menu_under
from tests.test_planner import MONDAY, add_date, add_document, add_subject
from tests.test_popup_cards import cards, click, make_window
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)


def test_an_urgent_card_on_the_screen_comes_again_after_a_restart(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    tp = add_document(conn, subject, "tp1.pdf", "tp", [60])
    other = add_document(conn, subject, "tp2.pdf", "tp", [60])
    add_date(conn, tp, "rendu", MONDAY - timedelta(days=1), "Rendu TP1")
    add_date(conn, other, "rendu", MONDAY, "Rendu TP2")
    now = datetime(2026, 11, 16, 9, 0)
    window, _sounds = make_window(conn, tmp_path, now)
    window.popups.check()
    shown = cards(window)
    assert sorted(shown) == ["due", "late", "plan"]
    click(shown["due"], "close")              # ×: comes back in an hour (K18), not at a restart
    window.close()
    # The app starts again ten minutes later: the card still on the screen (not answered, not closed) comes again.
    again, _sounds = make_window(conn, tmp_path, now + timedelta(minutes=10))
    again.popups.start()
    again.popups.timer.stop()
    assert list(cards(again)) == ["late"]
    # The same start once more: it is on the screen again, so it comes again; answered, never.
    click(cards(again)["late"], "handed_in")
    assert popups.show_again(conn) == 0
    again.close()


def test_the_clock_brings_back_todays_plan_whatever_the_limits(qapp, tmp_path, monkeypatch):
    """41a: "Today's plan" (found once a day) put off 15 minutes comes back then, although the gap since the last
    non-urgent card has not passed; put off past midnight, it is only closed (the next day makes its own)."""
    from PySide6.QtWidgets import QPushButton

    from app.ui.popup_card import PopupCard

    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    tp = add_document(conn, subject, "tp1.pdf", "tp", [60])
    other = add_document(conn, subject, "tp2.pdf", "tp", [60])
    add_date(conn, tp, "rendu", MONDAY - timedelta(days=1), "Rendu TP1")
    add_date(conn, other, "rendu", MONDAY, "Rendu TP2")
    now = [datetime(2026, 11, 16, 9, 0)]
    window, _sounds = make_window(conn, tmp_path, now[0])
    window.popups.clock = lambda: now[0]
    monkeypatch.setattr(PopupCard, "show_menu", lambda self, menu, button: next(
        action for action in menu.actions() if action.objectName() == f"popup_snooze:{chosen[0]}").trigger())
    chosen = [15]
    window.popups.check()
    plan = cards(window)["plan"]
    plan.findChild(QPushButton, "popup_snooze").click()
    assert "plan" not in cards(window)
    for minutes, back in ((10, False), (16, True)):
        now[0] = datetime(2026, 11, 16, 9, minutes)
        window.popups.check()
        assert ("plan" in cards(window)) is back, minutes
    chosen[0] = 180
    now[0] = datetime(2026, 11, 16, 22, 0)
    cards(window)["plan"].findChild(QPushButton, "popup_snooze").click()
    assert "plan" not in cards(window)
    assert popups.get(conn, plan.message.id).later_day == "2026-11-16T09:15:00"   # only closed: not put off again
    now[0] = datetime(2026, 11, 17, 1, 0)
    window.popups.check()
    assert "plan" not in cards(window)
    window.close()


def test_later_brings_back_a_hard_part_and_a_revision_the_next_day(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    lecture = add_document(conn, subject, "C1.pdf", "cours", [50, 50])
    section = study_store.sections_of(conn, lecture)[0]["id"]
    progress_store.set_hard(conn, section, True)
    for row in study_store.sections_of(conn, lecture):     # nothing left to study: no "today's plan" card
        progress_store.mark_studied(conn, row["id"], True)
    add_date(conn, lecture, "examen", MONDAY + timedelta(days=10), "Examen écrit")
    evening = datetime(2026, 11, 16, 19, 30)
    window, _sounds = make_window(conn, tmp_path, evening)
    exam = next(item for item in dates_store.deadline_items(conn) if item.kind == "examen")
    key = planner.exam_key(exam)
    found = [popups.Candidate(f"hard:{section}", "hard", subject, {"subject": "Web", "file_id": lecture,
                                                                    "section_id": section, "section": "Section 1",
                                                                    "document": "C1"}),
             popups.Candidate(f"revision:{key[0]}:{key[1]}:{key[2]}", "revision", subject, popups._item_data(exam))]
    for message in popups.save(conn, found, evening):
        popups.mark_shown(conn, [message.id], evening)
        popups.answer(conn, message.id, "later", evening)
    assert {message.kind for message in popups.postponed(conn, evening)} == set()
    tomorrow = evening + timedelta(days=1)
    assert {message.kind for message in popups.postponed(conn, tomorrow)} == {"hard", "revision"}
    # The next evening the window's check brings one back (one non-urgent card at a time), then the other.
    window.popups.clock = lambda: tomorrow
    window.popups.check()
    first = list(cards(window))
    assert len(first) == 1 and first[0] in ("hard", "revision")
    click(cards(window)[first[0]], "later")
    window.popups.clock = lambda: tomorrow + timedelta(hours=1)
    window.popups.check()
    assert len(cards(window)) == 1 and list(cards(window)) != first
    window.close()


def test_an_old_message_says_its_day_as_it_is_now(monkeypatch):
    from app import i18n

    monkeypatch.setattr(i18n, "LANGUAGE", "en")

    def title(kind: str, due: date, today: date, exam: str = "examen") -> str:
        message = popups.Message(1, "x", kind, True, None, {"title": "T", "subject": "S", "due_date": due.isoformat(),
                                                            "kind": exam}, "", None, None, None, None)
        return popups.describe(message, today).title

    assert title("due", MONDAY, MONDAY) == t("pop_due_today")
    assert title("due", MONDAY, MONDAY - timedelta(days=1)) == t("pop_due_tomorrow")
    assert title("due", MONDAY, MONDAY + timedelta(days=2)) == "Was due Mon 16"
    assert title("exam", MONDAY, MONDAY - timedelta(days=1)) == t("pop_exam_tomorrow")
    assert title("exam", MONDAY, MONDAY) == t("pop_exam_today")
    assert title("exam", MONDAY, MONDAY, "test") == t("pop_test_today")
    assert title("exam", MONDAY, MONDAY + timedelta(days=3), "test") == "Test on Mon 16"


def test_delete_read_keeps_what_waits_and_a_deleted_message_never_pops_up(qapp):
    conn = db.connect(":memory:")
    now = datetime(2026, 11, 16, 9, 0)
    made = popups.save(conn, [popups.Candidate("late:a", "late", None, {}), popups.Candidate("plan:a", "plan", None, {}),
                              popups.Candidate("analyze:a", "analyze", None, {"count": 2})], now)
    by_kind = {message.kind: message for message in made}
    popups.mark_all_read(conn, now)
    popups.answer(conn, by_kind["analyze"].id, "analyze", now)     # answered: no longer waiting
    popups.delete_read(conn)
    left = {message.kind for message in popups.inbox(conn)}
    assert left == {"late"}                                        # read, but it still waits for your answer
    # Seven days later the setting "a read message stays 7 days" keeps it too.
    popups.clean(conn, 7, now.date() + timedelta(days=8))
    assert {message.kind for message in popups.inbox(conn)} == {"late"}
    # Deleted from the Inbox, it never comes as a card again (its key is still a candidate).
    popups.delete(conn, by_kind["late"].id)
    current = popups.save(conn, [popups.Candidate("late:a", "late", None, {})], now + timedelta(hours=1))
    settings = popups.make_settings()
    assert popups.choose(conn, current, now + timedelta(hours=1), settings, free=True, day_off=False) == []


def test_a_bug_while_the_window_is_hidden_gives_one_notification_an_hour(qapp, tmp_path, monkeypatch):
    from app.ui import main_window

    conn = db.connect(":memory:")
    window, _sounds = make_window(conn, tmp_path, datetime(2026, 11, 16, 9, 0))
    notes, clock = [], [10_000.0]
    window.notification.connect(lambda title, text: notes.append(text))
    monkeypatch.setattr(main_window.time, "monotonic", lambda: clock[0])
    for minute in range(120):                          # the same bug every minute for two hours
        clock[0] = 10_000.0 + 60 * minute
        window.show_unexpected_error(RuntimeError("boom"))
    assert len(notes) == 2                             # at the start, then an hour later
    window.close()


def test_a_menu_whose_card_goes_while_it_is_open(qapp):
    """41h: the card (or page) that holds an open menu goes (the menu with it): closing it gives no error."""
    card = QWidget()
    button = QPushButton("x", card)
    menu = QMenu(card)
    menu.exec = lambda _where: shiboken6.delete(card)    # what happens while the menu is open
    menu_under(menu, button)
    assert not shiboken6.isValid(menu)
    other = QWidget()
    kept = QMenu(other)
    kept.exec = lambda _where: None
    menu_under(kept, QPushButton("y", other))
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not shiboken6.isValid(kept) and shiboken6.isValid(other)
    other.deleteLater()
