"""Checks for M8: the week's recap: its moment (the Settings' day and time, up to two days late), its numbers (the 7
days before it, per subject; the sections and questions; what is late; the next 7 days' dates), counted once, its
texts, the quiet card that opens Today, and its two settings."""
from datetime import date, datetime, timedelta

from PySide6.QtWidgets import QComboBox

from app import db, i18n, popups, recap
from tests.test_planner import add_date, add_document, add_subject
from tests.test_popup_cards import cards, make_window
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)
from tests.test_today_page import texts

SUNDAY = datetime(2026, 11, 22, 18, 0)


def a_week(conn) -> None:
    """Électronique 1 h 30 this week (and 20 min the week before), Web 45 min; two sections studied, one more
    ticked as studied before the app; three questions this week (two known); a late hand-in, an exam next week."""
    elec = add_subject(conn, "Électronique")
    web = add_subject(conn, "Web")
    lecture = add_document(conn, elec, "c1.pdf", "cours", [30, 30, 30])
    page = add_document(conn, web, "tp.html", "tp", [20])
    sections = [row[0] for row in conn.execute("SELECT id FROM sections ORDER BY id")]
    conn.executemany("INSERT INTO study_log (section_id, seconds, how, logged_at) VALUES (?, ?, 'timer', ?)",
                     [(sections[0], 3600, "2026-11-17T19:00:00"), (sections[1], 1800, "2026-11-20T20:00:00"),
                      (sections[3], 2700, "2026-11-22T10:00:00"), (sections[0], 1200, "2026-11-15T10:00:00")])
    conn.execute("UPDATE sections SET studied_at = '2026-11-18T21:00:00' WHERE id IN (?, ?)", sections[:2])
    conn.execute("UPDATE files SET studied_before = '2026-11-19T12:00:00' WHERE id = ?", (page,))
    conn.execute("UPDATE sections SET studied_at = '2026-11-19T12:00:00' WHERE id = ?", (sections[3],))
    card = conn.execute("INSERT INTO cards (file_id, section_id, pack_sha256, pack_made_at, position, kind, question,"
                        " answer, made_at) VALUES (?, ?, 'x', '2026-11-10', 1, 'flashcard', 'Q', 'A', '2026-11-10')",
                        (lecture, sections[0])).lastrowid
    conn.executemany("INSERT INTO reviews (card_id, day, answered_at, result, mode) VALUES (?, ?, ?, ?, 'daily')",
                     [(card, "2026-11-18", "2026-11-18T20:00:00", "knew"), (card, "2026-11-19", "2026-11-19T20:00:00",
                                                                            "not_yet"),
                      (card, "2026-11-21", "2026-11-21T20:00:00", "knew"), (card, "2026-11-14", "2026-11-14T20:00:00",
                                                                            "knew")])
    add_date(conn, page, "rendu", date(2026, 11, 20), "Rendu TP3")                 # late
    add_date(conn, lecture, "examen", date(2026, 11, 24), "Examen écrit")         # the next 7 days
    add_date(conn, page, "rendu", date(2026, 11, 26), "Rendu TP4", done=True)     # done: not named
    add_date(conn, lecture, "test", date(2026, 11, 30), "QCM A11")                # after the next 7 days


def test_the_recap_moment():
    assert recap.moment(SUNDAY, "sun", "18:00") == SUNDAY
    assert recap.moment(SUNDAY - timedelta(minutes=1), "sun", "18:00") == SUNDAY - timedelta(days=7)
    assert recap.moment(datetime(2026, 11, 24, 9, 0), "sun", "18:00") == SUNDAY
    assert recap.moment(datetime(2026, 11, 23, 7, 0), "mon", "08:00") == datetime(2026, 11, 16, 8, 0)
    assert recap.moment(SUNDAY, recap.OFF, "18:00") is None
    assert recap.next_week(SUNDAY) == date(2026, 11, 23) == recap.next_week(datetime(2026, 11, 23, 8, 0))
    settings = popups.make_settings({"popups": {"recap_day": "someday", "recap_time": "25:00"}})
    assert (settings.recap_day, settings.recap_time) == ("sun", "18:00")
    settings = popups.make_settings({"popups": {"recap_day": "off", "recap_time": "7:30"}})
    assert (settings.recap_day, settings.recap_time) == ("off", "07:30")


def test_the_numbers_and_texts_of_a_week(monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    conn = db.connect(":memory:")
    a_week(conn)
    data = recap.make(conn, SUNDAY)
    # P39: from the recap before it (Sunday 15, 18:00) to this one.
    assert (data["since"], data["until"]) == ("2026-11-15", "2026-11-22")
    assert data["subjects"] == [["Électronique", 0, 90], ["Web", 0, 45]] and data["minutes"] == 135
    assert (data["sections"], data["answers"], data["knew"]) == (2, 3, 2)
    assert data["late"] == [["Rendu TP3", "Web", "2026-11-20"]]
    assert [row[0] for row in data["next"]] == ["Examen écrit"]
    line, detail = recap.texts(data)
    assert line == "2 h 15 min of study · 2 section(s) studied · 3 question(s) practised (2 known)"
    assert detail.split("\n") == ["Électronique: 1 h 30 min · Web: 45 min", "1 late: Rendu TP3",
                                  "Next 7 days: Tue 24 Examen écrit"]
    monkeypatch.setattr(i18n, "LANGUAGE", "ar")
    line, detail = recap.texts(data)                       # Arabic: counted words, right to left
    assert "درست قسمين" in line and detail.startswith(i18n.RIGHT_TO_LEFT_MARK)
    assert recap.texts(dict(data, minutes=0, subjects=[], sections=0, answers=0, late=[], next=[]))[1]


def test_the_recap_is_found_at_its_time_and_counted_once():
    conn = db.connect(":memory:")
    a_week(conn)
    at = ("sun", "18:00")
    assert not [found for found in popups.candidates(conn, SUNDAY - timedelta(minutes=1), recap_at=at)
                if found.kind == "recap"]
    (found,) = [found for found in popups.candidates(conn, SUNDAY, recap_at=at) if found.kind == "recap"]
    assert found.key == "recap:2026-11-22" and found.data["minutes"] == 135 and not found.urgent
    (message,) = [message for message in popups.save(conn, [found], SUNDAY)]
    known = popups.known_keys(conn, date(2026, 11, 24))   # two days later it is still known
    assert found.key in known
    late = SUNDAY + timedelta(hours=47)
    (again,) = [found for found in popups.candidates(conn, late, known=known, recap_at=at) if found.kind == "recap"]
    assert again.data == {}                                # not counted again
    assert popups.save(conn, [again], late)[0].data == message.data
    assert not [found for found in popups.candidates(conn, SUNDAY + timedelta(hours=49), recap_at=at)
                if found.kind == "recap"]
    assert not [found for found in popups.candidates(conn, SUNDAY) if found.kind == "recap"]   # no time given
    view = popups.describe(message, SUNDAY.date())
    assert view.icon == "chart-line" and view.buttons[0][0] == "week"


def test_a_quiet_card_that_opens_today(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    conn = db.connect(":memory:")
    a_week(conn)
    now = SUNDAY + timedelta(minutes=5)
    # Today's plan was shown this morning: the recap is the next card.
    (plan,) = popups.save(conn, [popups.Candidate("plan:2026-11-22", "plan", None, {})], now)
    popups.mark_shown(conn, [plan.id], datetime(2026, 11, 22, 9, 0))
    window, sounds = make_window(conn, tmp_path, now, recap_day="sun")
    window.popups.check()
    card = cards(window)["recap"]
    assert set(cards(window)) == {"late", "recap"} and sounds == [True]   # only the late hand-in's card rings
    assert not card.message.urgent and "Your week" in texts(card)
    assert "2 h 15 min of study · 2 section(s) studied · 3 question(s) practised (2 known)" in texts(card)
    window.popups.answer(card.message.id, "open")          # a click on the card
    assert window.pages.currentWidget() is window.today_page
    window.popups.check()
    assert "recap" not in cards(window)                     # once
    window.close()


def test_the_settings_of_the_recap(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    conn = db.connect(":memory:")
    window, _sounds = make_window(conn, tmp_path, SUNDAY)
    page = window.settings_page
    day, clock = page.findChild(QComboBox, "recap_day"), page.findChild(QComboBox, "recap_time")
    assert day.currentData() == "sun" and day.itemData(0) == recap.OFF and clock.currentData() == "18:00"
    day.setCurrentIndex(day.findData("mon"))
    clock.setCurrentIndex(clock.findData("08:00"))
    assert (window.popups.settings.recap_day, window.popups.settings.recap_time) == ("mon", "08:00")
    window.close()


def test_sunday_evenings_study_is_in_the_next_recap():
    """P39: the weeks run from one recap to the next: what you study after Sunday's recap (18:00) is in the next one;
    the morning before it, in this one."""
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Électronique")
    add_document(conn, subject, "c1.pdf", "cours", [30])
    section = conn.execute("SELECT id FROM sections").fetchone()[0]
    conn.executemany("INSERT INTO study_log (section_id, seconds, how, logged_at) VALUES (?, ?, 'timer', ?)",
                     [(section, 600, "2026-11-15T20:00:00"), (section, 1200, "2026-11-22T10:00:00"),
                      (section, 1800, "2026-11-22T19:00:00")])
    assert recap.make(conn, SUNDAY)["minutes"] == 30                          # Sunday 15 evening + Sunday 22 morning
    assert recap.make(conn, SUNDAY + timedelta(days=7))["minutes"] == 30      # Sunday 22 evening
