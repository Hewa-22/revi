"""Part 5p3, your dates (P16 to P20): your decisions kept by the date's meaning, a page that comes back, a key
that does not change, a subject change saved, the Cyberlearn calendar's dates. The analysis is the pretend one."""
import json
import logging
from datetime import date, datetime, timedelta

from PySide6.QtWidgets import QDialog

from app import analysis_store, cyberlearn, dates_store, fiche, ics, popups
from app.ui.date_dialogs import ActivityDialog, DeadlineDialog
from app.web import sites
from app.web.crawler import CrawlReport, PageResult
from tests.test_cyberlearn import NOW, calendar, event
from tests.test_dates import EXAM, QCM, RENDU, TP, course, day, find  # noqa: F401  (course: a fixture)
from tests.test_planner import add_date, add_document, add_subject
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the windows are deleted after each test)


def kinds(conn) -> list[str]:
    return [item.kind for item in dates_store.deadline_items(conn)]


def rows(conn, table: str = "deadlines") -> list[tuple]:
    return [tuple(row) for row in conn.execute(f"SELECT id, title_fr, done, hidden, dropped_at FROM {table} ORDER BY id")]


# ----- P16: your decisions kept by the date's meaning -----

def test_a_new_copy_of_a_deleted_date_stays_away(course):
    conn, _, answer = course
    dates_store.delete(conn, find(dates_store.deadline_items(conn), "rendu"))
    # Another page gives the same hand-in (same day and kind, the same TP 1), with other words.
    answer("a02/index.html", deadlines=[EXAM, dict(RENDU, title_fr="Rendu du rapport du TP 1")])
    assert kinds(conn) == ["test", "examen"]


def test_a_new_copy_of_a_corrected_date_is_not_shown_twice(course):
    conn, _, answer = course
    exam = find(dates_store.deadline_items(conn), "examen")
    dates_store.save_deadline(conn, exam, exam.subject_id, "examen", "Examen écrit final", day(13), "13:00")
    answer("a02/dns/index.html", deadlines=[EXAM])   # a third file gives the AI's version again
    exams = [(item.title, item.due_date, item.yours) for item in dates_store.deadline_items(conn)
             if item.kind == "examen"]
    assert exams == [("Examen écrit final", day(13), True)]


def test_a_ticked_hand_in_stays_done_when_its_page_says_it_otherwise(course):
    conn, _, answer = course
    rendu = find(dates_store.deadline_items(conn), "rendu")
    dates_store.set_done(conn, rendu, True)
    before = {row[0] for row in rows(conn)}
    # The new version of the page words it otherwise: the same row (the same day, kind, TP 1 and time).
    answer("a01/index.html", deadlines=[EXAM, dict(RENDU, title_fr="Rendu du TP01 (rapport)"), QCM])
    assert {row[0] for row in rows(conn)} == before
    rendu = find(dates_store.deadline_items(conn), "rendu")
    assert rendu.done and rendu.title == "Rendu du TP01 (rapport)"
    # ... and at another time: the only hand-in of TP 1 that day on both sides, so the same row too.
    answer("a01/index.html", deadlines=[EXAM, dict(RENDU, time="18:00"), QCM])
    rendu = find(dates_store.deadline_items(conn), "rendu")
    assert rendu.done and rendu.due_time == "18:00" and {row[0] for row in rows(conn)} == before


def test_a_date_its_file_no_longer_gives_keeps_your_decision(course):
    conn, _, answer = course
    dates_store.set_done(conn, find(dates_store.deadline_items(conn), "rendu"), True)
    answer("a01/index.html", deadlines=[EXAM])   # the hand-in and the QCM are gone from the page
    assert kinds(conn) == ["examen"]
    kept = [row for row in rows(conn) if row[1] in (RENDU["title_fr"], QCM["title_fr"])]
    # The QCM had nothing of yours: deleted. The ticked hand-in is kept, not shown.
    assert [(title, done, bool(dropped)) for _id, title, done, _hidden, dropped in kept] == [("Rendu TP01", 1, True)]
    # The page gives it again (or another file does): it comes back done, with its row.
    answer("a01/index.html", deadlines=[EXAM, RENDU])
    rendu = find(dates_store.deadline_items(conn), "rendu")
    assert rendu.done and rendu.ai_ids == [kept[0][0]]
    assert [row[4] for row in rows(conn) if row[0] == kept[0][0]] == [None]


def test_a_deleted_activity_stays_away(course):
    conn, _, answer = course
    dates_store.delete(conn, dates_store.activity_items(conn)[0])
    # Its sheet words it otherwise (the same TP 1, the same day), and the week's page lists it too.
    answer("a01/tp01/index.html", activities=[dict(TP, title_fr="TP 1 : Vision d'Internet, la suite")])
    answer("a02/dns/index.html", activities=[TP])
    assert dates_store.activity_items(conn) == []
    assert len(rows(conn, "activities")) == 2


def test_a_ticked_activity_stays_done_when_its_sheet_changes(course):
    conn, _, answer = course
    dates_store.set_done(conn, dates_store.activity_items(conn)[0], True)
    answer("a01/tp01/index.html", activities=[dict(TP, title_fr="TP01 - Vision d'Internet (version 2)")])
    (tp,) = dates_store.activity_items(conn)
    assert tp.done and tp.title == "TP01 - Vision d'Internet (version 2)"
    assert len(rows(conn, "activities")) == 1


def test_the_subject_cards_and_the_fiche_follow_the_meaning(course):
    conn, _, answer = course
    items = dates_store.deadline_items(conn)
    dates_store.set_done(conn, find(items, "rendu"), True)
    dates_store.delete(conn, find(items, "examen"))
    answer("a02/index.html", deadlines=[EXAM, RENDU])   # new copies of both
    subject = find(items, "rendu").subject_id
    assert analysis_store.next_dates(conn, date.today()) == {}   # no coming date left: one done, one deleted
    data = fiche.fiche_data(conn, subject)
    assert [row[2] for row in data["deadlines"]] == ["QCM A01", "Rendu TP01", "Rendu TP01"]


# ----- P17: a page that comes back brings its dates back -----

def test_a_page_that_comes_back_brings_its_dates_back(course):
    conn, _, _ = course
    subject = find(dates_store.deadline_items(conn), "rendu").subject_id
    gone = CrawlReport("https://s.ch/", results=[PageResult("https://s.ch/a01/", "page", "removed",
                                                            "Site web/a01/index.html")])
    sites.save_report(conn, subject, gone)
    assert kinds(conn) == ["examen"]   # the exam stays: the A02 page gives it too
    back = CrawlReport("https://s.ch/", results=[PageResult("https://s.ch/a01/", "page", "unchanged",
                                                            "Site web/a01/index.html", fingerprint="f1")])
    sites.save_report(conn, subject, back)
    items = dates_store.deadline_items(conn)
    assert kinds(conn) == ["test", "rendu", "examen"] and find(items, "rendu").to_check


# ----- P18: a date's key that does not change -----

def test_a_date_keeps_its_key_when_a_new_file_gives_it(course):
    conn, _, answer = course
    rendu = find(dates_store.deadline_items(conn), "rendu")
    assert rendu.key == f"date:{rendu.subject_id}:{day(1)}:rendu:tp1"
    answer("a02/index.html", deadlines=[EXAM, RENDU])
    again = find(dates_store.deadline_items(conn), "rendu")
    assert again.key == rendu.key and len(again.sources) == 2 and ics.uid(again) == ics.uid(rendu)


def test_two_dates_of_one_kind_on_one_day_are_told_apart_by_their_time(course):
    conn, _, answer = course
    answer("a02/index.html", deadlines=[EXAM, dict(QCM, title_fr="QCM 1", time="08:15"),
                                        dict(QCM, title_fr="QCM 2", time="13:00")])
    subject = find(dates_store.deadline_items(conn), "test").subject_id
    keys = sorted(item.key for item in dates_store.deadline_items(conn) if item.kind == "test")
    assert keys == [f"date:{subject}:{day(-10)}:test@{time}" for time in ("-", "08:15", "13:00")]


def test_a_message_follows_its_date_under_a_new_key(course):
    conn, _, _ = course
    rendu = find(dates_store.deadline_items(conn), "rendu")
    now = datetime.combine(date.today(), datetime.min.time()).replace(hour=9)
    # Made before the update, with the key of its rows: shown already.
    old_key = "ai:" + ",".join(str(number) for number in rendu.ai_ids)
    data = {"key": old_key, "title": rendu.title, "subject": rendu.subject, "subject_id": rendu.subject_id,
            "color": 0, "kind": rendu.kind, "due_date": rendu.due_date, "due_time": rendu.due_time}
    with conn:
        conn.execute("INSERT INTO messages (key, kind, urgent, subject_id, data, made_at, shown_at)"
                     " VALUES (?, 'due', 1, ?, ?, ?, ?)", (f"due:{old_key}:{now.date()}", rendu.subject_id,
                                                           json.dumps(data), now.isoformat(), now.isoformat()))
    # It is not closed as "solved": its old key still finds the date.
    assert popups.close_solved(conn, now) == []
    messages = popups.save(conn, popups.candidates(conn, now), now)
    due = [message for message in messages if message.kind == "due"]
    assert [(message.key, message.data["key"], message.shown_at is not None) for message in due] == [
        (f"due:{rendu.key}:{now.date()}", rendu.key, True)]
    assert conn.execute("SELECT COUNT(*) FROM messages WHERE kind = 'due'").fetchone()[0] == 1


# ----- P19: a subject change is saved -----

def test_changing_only_the_subject_of_your_date_is_saved(qapp, course):
    conn, _, _ = course
    first = find(dates_store.deadline_items(conn), "rendu").subject_id
    other = add_subject(conn, "Electronique")
    dates_store.save_deadline(conn, None, first, "rendu", "Rendu de mon projet", day(5), "")
    mine = next(item for item in dates_store.deadline_items(conn) if item.yours)
    dates_store.save_deadline(conn, mine, other, mine.kind, mine.title, mine.due_date, mine.due_time)
    assert next(item for item in dates_store.deadline_items(conn) if item.yours).subject_id == other
    dates_store.save_activity(conn, None, first, "projet", "Mon projet", "", "", True)
    project = next(item for item in dates_store.activity_items(conn) if item.yours)
    dates_store.save_activity(conn, project, other, project.kind, project.title, "", "", True)
    assert next(item for item in dates_store.activity_items(conn) if item.yours).subject_id == other


def test_from_all_subjects_no_subject_is_chosen(qapp, course):
    conn, _, _ = course
    for window in (DeadlineDialog(conn, None, None), ActivityDialog(conn, None, None)):
        assert window.subject_box.currentIndex() == -1 and window.subject_id() is None
        window.title_edit.setText("Inscription")
        window._try_save()
        assert window.problem.text() == "Choose the subject first."
        assert window.result() != QDialog.DialogCode.Accepted
        window.subject_box.setCurrentIndex(0)
        window._try_save()
        assert window.result() == QDialog.DialogCode.Accepted
    subject = find(dates_store.deadline_items(conn), "rendu").subject_id
    assert DeadlineDialog(conn, None, subject).subject_id() == subject   # from a subject's card: that one


# ----- P20: the Cyberlearn calendar's dates -----

def test_a_bad_event_or_a_uid_twice_loses_only_itself(caplog):
    text = calendar(event("1", "TP 3 is due", ":20261120T235900"), event("2", "TP 4 is due", ":20261332T235900"),
                    event("1", "TP 3 is due", ":20261121T235900"), event("3", "TP 5 is due", ":20261127T235900"))
    with caplog.at_level(logging.WARNING, logger="app.cyberlearn"):
        events = cyberlearn.parse(text)
    assert [(found.title, found.due_date) for found in events] == [("TP 3", "2026-11-20"), ("TP 5", "2026-11-27")]
    assert "2 event(s) left out" in caplog.text


def test_a_reading_that_cannot_be_saved_is_a_failed_reading(qapp, tmp_path, monkeypatch):
    import sqlite3

    from app import db
    from tests.test_cyberlearn import ADDRESS, ICS, make_window
    from tests.test_study import wait_until

    def broken_sync(*args):
        raise sqlite3.IntegrityError(f"UNIQUE constraint failed while reading {ADDRESS}")

    monkeypatch.setattr(cyberlearn, "sync", broken_sync)
    conn = db.connect(":memory:")
    window = make_window(conn, tmp_path, lambda url: ICS)
    window.config["cyberlearn"]["calendar_url"] = ADDRESS
    messages = []
    window.calendar.message.connect(messages.append)
    window.calendar.check()
    wait_until(qapp, lambda: messages)
    last = cyberlearn.last_check(conn)
    assert last["outcome"] == "failed" and "SECRETKEY" not in last["detail"] and "SECRETKEY" not in messages[0]
    # Not read again ten minutes later: the next reading comes at its usual time.
    assert not cyberlearn.due(conn, 6, NOW + timedelta(minutes=10))
    window.close()


def test_an_event_takes_in_only_the_dates_whose_number_and_time_agree():
    from app import db

    conn = db.connect(":memory:")
    web = add_subject(conn, "Technologie Internet")
    page = add_document(conn, web, "planning.html", "planning", [])
    add_date(conn, page, "rendu", date(2026, 11, 20), "Rendu TP2", done=True)   # another TP, the same day
    add_date(conn, page, "rendu", date(2026, 11, 27), "Rendu du rapport")       # no number, no time: it agrees
    conn.execute("INSERT INTO deadlines (file_id, title_fr, kind, due_date, due_time) VALUES (?, ?, ?, ?, ?)",
                 (page, "Rendu TP6", "rendu", "2026-11-28", "10:00"))           # the same TP at another time
    events = [event("1", "TP 3 is due", ":20261120T235900"), event("2", "TP 5 is due", ":20261127T235900"),
              event("3", "TP 6 is due", ":20261128T235900")]
    cyberlearn.sync(conn, cyberlearn.parse(calendar(*events)), NOW)
    (course_row,) = cyberlearn.courses(conn)
    cyberlearn.link(conn, course_row.course, web)
    items = {item.title: item for item in dates_store.deadline_items(conn)}
    assert sorted(items) == ["Rendu TP2", "Rendu TP6", "TP 3", "TP 5", "TP 6"]
    assert items["Rendu TP2"].done and items["Rendu TP2"].calendar_id is None and not items["TP 3"].done
    assert items["TP 3"].ai_ids == [] and len(items["TP 5"].ai_ids) == 1 and items["TP 6"].ai_ids == []


def test_a_date_that_left_the_calendar_is_not_counted(qapp, course):
    from pathlib import Path

    from app.i18n import t
    from app.ui import dates_control
    from app.ui.deadlines_page import DeadlinesPage

    conn, _, _ = course
    subject = find(dates_store.deadline_items(conn), "rendu").subject_id
    morning = datetime.combine(date.today(), datetime.min.time())
    soon = (date.today() + timedelta(days=3)).strftime("%Y%m%d")
    cyberlearn.sync(conn, cyberlearn.parse(calendar(event("9", "Quiz 2 closes", f":{soon}T120000"))), morning)
    (course_row,) = cyberlearn.courses(conn)
    cyberlearn.link(conn, course_row.course, subject)
    page = DeadlinesPage(conn, dates_control.DatesControl(conn, Path(".")), True)
    try:
        page.refresh()
        assert page.eyebrow.full_text.startswith(t("count_upcoming", count=3))   # the exam, the hand-in, the quiz
        cyberlearn.sync(conn, [], morning)   # the quiz left the calendar: listed, marked so, not counted
        page.refresh()
        every = dates_store.deadline_items(conn, None, include_removed=True)
        assert [item.title for item in every if item.removed] == ["Quiz 2"]
        assert page.eyebrow.full_text.startswith(t("count_upcoming", count=2))
        cards = {card[0]: card[3] for card in page._cards(every, date.today())}
        assert cards[0].startswith(t("count_upcoming", count=2))
    finally:
        page.deleteLater()
