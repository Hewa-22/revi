"""Checks for Stage 8b: your dates and activities (Deadlines & Exams, Activities, a subject's Dates).
The analysis is always the pretend one; the dates are counted from today, so the pages and the
tests agree on "Tomorrow" and "In 12 days"."""
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest
import shiboken6
from PySide6.QtCore import QEvent, QPoint
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout,
                               QWidget)

from app import analysis, analysis_store, dates_store, db, fiche, i18n, scanner
from app.ai.fake import FakeProvider
from app.ui import date_rows, dates_control
from app.ui.date_dialogs import ActivityDialog, DeadlineDialog
from app.ui.main_window import MainWindow
from app.ui.widgets import Card

TODAY = date.today()


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


EXAM = {"title_fr": "Examen écrit", "kind": "examen", "date": day(12), "time": "13:00",
        "source_quote": "L'examen écrit aura lieu à 13h00", "confidence": "high"}
RENDU = {"title_fr": "Rendu TP01", "kind": "rendu", "date": day(1), "time": "23:59",
         "source_quote": "À rendre avant minuit", "confidence": "medium"}
QCM = {"title_fr": "QCM A01", "kind": "test", "date": day(-10), "time": "", "source_quote": "QCM en classe",
       "confidence": "medium"}
TP = {"title_fr": "TP01 - Vision d'Internet", "kind": "tp", "date": day(1), "required": True}


@pytest.fixture
def course(tmp_path, monkeypatch):
    """Réseaux, a website with 2 weeks. Both week pages give the exam; A01 also gives the TP01
    hand-in and a past QCM; the TP01 page gives the TP as an activity.
    Returns (conn, the Etudes folder, answer(): analyze a page again)."""
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    kinds = {"a01/index.html": "planning", "a01/tp01/index.html": "tp", "a02/index.html": "planning",
             "a02/dns/index.html": "cours"}
    site = tmp_path / "Réseaux" / "Site web"
    for name in kinds:
        (site / name).parent.mkdir(parents=True, exist_ok=True)
        (site / name).write_text(f"<h1>{name}</h1>", encoding="utf-8")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    rows = {row["rel_path"].removeprefix("Réseaux/Site web/"): row for row in analysis_store.file_rows(conn)}

    def answer(name: str, deadlines=(), activities=()) -> None:
        data = {"documents": [{"source": 1, "document_type": kinds[name], "display_title_fr": name}],
                "sections": [], "grading_rules": [],
                "deadlines": [dict(item, source=1) for item in deadlines],
                "activities": [dict(item, source=1) for item in activities]}
        analysis_store.save_answer(conn, analysis_store.to_analyze(rows[name]), analysis.check_answer(data),
                                   FakeProvider(), "fake")

    answer("a01/index.html", deadlines=[EXAM, RENDU, QCM])
    answer("a02/index.html", deadlines=[EXAM])
    answer("a01/tp01/index.html", activities=[TP])
    answer("a02/dns/index.html")
    return conn, tmp_path, answer


def find(items, kind):
    return next(item for item in items if item.kind == kind)


def texts(widget) -> list[str]:
    return [getattr(label, "full_text", label.text()) for label in widget.findChildren(QLabel)]


def settle(page) -> None:
    """Delete the widgets of a page's last rebuild now (only this page's: see test_study.py)."""
    for widget in page.findChildren(QWidget):
        if shiboken6.isValid(widget):
            QApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)


def rows(widget, prefix: str) -> list[Card]:
    return [card for card in widget.findChildren(Card) if card.objectName().startswith(prefix)]


def shown_page(qapp, window, key: str):
    """A page in a shown window, built twice: a list's first build can differ a little in height (seen in K11)."""
    window.resize(1100, 700)
    window.show()
    window.show_page(key)
    page = window.pages.currentWidget()
    for _ in range(3):
        qapp.processEvents()
    page._shown = None
    page.refresh()
    settle(page)
    for _ in range(3):
        qapp.processEvents()
    return page, next(area for area in page.findChildren(QScrollArea))


def row_on_screen(page, scroll, prefix: str, words: str) -> tuple[int, Card]:
    """Where a row is on the screen: its top in the scroll area's visible part (and the row)."""
    card = next(card for card in rows(page, prefix)
                if shiboken6.isValid(card) and card.isVisible() and words in texts(card))
    return card.mapTo(scroll.viewport(), QPoint(0, 0)).y(), card


# ----- the data -----

def test_the_same_date_from_several_files_is_shown_once(course):
    conn, _, _ = course
    items = dates_store.deadline_items(conn)
    assert [item.title for item in items] == ["QCM A01", "Rendu TP01", "Examen écrit"]  # by date
    exam = find(items, "examen")
    assert len(exam.sources) == 2 and exam.to_check and exam.quote == EXAM["source_quote"]
    assert not exam.doable and find(items, "rendu").doable  # exams just happen


def test_your_changes_stay_after_a_new_analysis(course):
    # Asked on 2026-11-09: your correction wins over a new analysis of the same page.
    conn, _, answer = course
    items = dates_store.deadline_items(conn)
    rendu, exam = find(items, "rendu"), find(items, "examen")
    dates_store.confirm(conn, rendu)
    dates_store.set_done(conn, rendu, True)
    dates_store.save_deadline(conn, exam, exam.subject_id, "examen", "Examen écrit", day(13), "13:00")
    answer("a01/index.html", deadlines=[EXAM, RENDU, QCM])  # the same page, analyzed again
    answer("a02/index.html", deadlines=[EXAM])
    items = dates_store.deadline_items(conn)
    assert [(item.title, item.due_date, item.yours, item.to_check, item.done) for item in items[1:]] == [
        ("Rendu TP01", day(1), False, False, True), ("Examen écrit", day(13), True, False, False)]
    # The exam is moved on the website: a date never found before comes as a new "To check".
    answer("a02/index.html", deadlines=[dict(EXAM, date=day(20))])
    exams = [(item.due_date, item.yours, item.to_check) for item in dates_store.deadline_items(conn)
             if item.kind == "examen"]
    assert exams == [(day(13), True, False), (day(20), False, True)]


def test_a_deleted_date_does_not_come_back(course):
    conn, _, answer = course
    rendu = find(dates_store.deadline_items(conn), "rendu")
    dates_store.delete(conn, rendu)
    answer("a01/index.html", deadlines=[EXAM, RENDU, QCM])
    assert [item.kind for item in dates_store.deadline_items(conn)] == ["test", "examen"]
    # A date you added is really deleted.
    dates_store.save_deadline(conn, None, rendu.subject_id, "inscription", "Inscription", day(2), "")
    dates_store.delete(conn, next(item for item in dates_store.deadline_items(conn) if item.yours))
    assert conn.execute("SELECT COUNT(*) FROM own_deadlines").fetchone()[0] == 0


def test_ticking_a_tp_ticks_its_hand_in(course):
    # Asked on 2026-11-09: an activity and its hand-in on the same day are ticked together.
    conn, _, answer = course
    tp = dates_store.activity_items(conn)[0]
    assert tp.week == "A01"  # the week of its page
    dates_store.set_done(conn, tp, True)
    assert find(dates_store.deadline_items(conn), "rendu").done
    assert not find(dates_store.deadline_items(conn), "examen").done
    answer("a01/tp01/index.html", activities=[TP])  # analyzed again: still done
    assert dates_store.activity_items(conn)[0].done
    # An activity you correct keeps its week.
    dates_store.save_activity(conn, tp, tp.subject_id, "tp", "TP01", day(2), tp.week, True)
    mine = dates_store.activity_items(conn)[0]
    assert (mine.title, mine.week, mine.yours, mine.done) == ("TP01", "A01", True, True)


def test_one_tp_one_row_led_by_its_hand_in(course):
    # K5 (the user's choice): the planning's lab day, the TP's own page and the course outline are one
    # row; its hand-in leads (day and time), the earlier day is its lab day.
    conn, _, answer = course
    answer("a01/index.html", deadlines=[EXAM, RENDU, QCM],
           activities=[{"title_fr": "TP 1 : Vision d'Internet", "kind": "tp", "date": day(-1), "required": True}])
    answer("a02/index.html", deadlines=[EXAM],
           activities=[{"title_fr": "TP1 - Vision", "kind": "tp", "date": "", "required": False}])
    (tp,) = dates_store.activity_items(conn)
    assert (tp.title, tp.dates, tp.due_date, tp.due_time, tp.lab_day, tp.required) == (
        TP["title_fr"], [day(-1), day(1)], day(1), "23:59", day(-1), True)
    assert [each.title for each in tp.hand_ins] == ["Rendu TP01"] and len(tp.sources) == 3
    assert tp.statement.rel_path.endswith("a01/tp01/index.html")   # K3: its own page
    assert dates_store.status(tp, TODAY) == ("tomorrow", 1)   # not "late" because of its lab day


def test_a_hand_in_belongs_to_its_number_and_the_last_one_ticks_the_tp(course):
    # K5: "Rendu du rapport du TP 2" on TP 1's day is TP 2's; a TP with two hand-ins is done with the last.
    conn, _, answer = course
    answer("a01/index.html", deadlines=[EXAM, RENDU, QCM, dict(RENDU, title_fr="Rendu du rapport du TP 2"),
                                        dict(RENDU, title_fr="TP01 : site en ligne", date=day(3))],
           activities=[{"title_fr": "TP2 - DNS", "kind": "tp", "date": day(-3), "required": True}])
    tp1, tp2 = dates_store.activity_items(conn)
    assert [each.title for each in tp1.hand_ins] == ["Rendu TP01", "TP01 : site en ligne"]
    assert [each.title for each in tp2.hand_ins] == ["Rendu du rapport du TP 2"]
    assert (tp1.due_date, tp2.due_date, tp2.due_time, tp2.lab_day) == (day(1), day(1), "23:59", day(-3))
    def tp_one():
        return next(each for each in dates_store.activity_items(conn) if each.work == ("tp", "1"))

    def hand_in(title):
        return next(each for each in dates_store.deadline_items(conn) if each.title == title)

    dates_store.set_done(conn, hand_in("Rendu TP01"), True)   # the first hand-in: the TP is not done yet
    assert not tp_one().done and tp_one().due_date == day(3)   # the next open hand-in leads
    dates_store.set_done(conn, hand_in("TP01 : site en ligne"), True)
    assert tp_one().done
    dates_store.set_done(conn, hand_in("TP01 : site en ligne"), False)   # unticked: the TP is open again
    assert not tp_one().done
    dates_store.set_done(conn, tp_one(), True)   # the TP: all its hand-ins
    assert all(each.done for each in tp_one().hand_ins) and not hand_in("Rendu du rapport du TP 2").done


def test_the_number_of_a_work():
    number = dates_store.work_number
    assert number("A01-TP01 - Texte sur Internet", "tp") == ("tp", "1")
    assert number("A05-TP05.1 - Git", "tp") == ("tp", "5.1") and number("TP 4 : Décodeur", "labo") == ("tp", "4")
    assert number("TP7 - FTP & NAT", "tp") == ("tp", "7") and number("HTTP et mail", "tp") is None
    assert number("Série A1 - Codage binaire", "serie") == ("serie", "a1") and number("Serie 3", "serie") == ("serie", "3")
    assert number("Série 3", "tp") is None and number("Exercice : déphasage", "autre") is None
    assert number("Rendu du rapport du TP 1") == ("tp", "1") and number("Rendu de la série 3") == ("serie", "3")
    assert number("Rapports de travaux pratiques (à rendre avant le TP suivant)", "tp") is None


def test_which_rows_are_the_same_activity():
    def row(number, title, kind="tp", due="", file=1):
        return {"id": number, "title_fr": title, "kind": kind, "due_date": due, "file_id": file, "subject_id": 1}

    def groups(*rows):
        return sorted(sorted(each["id"] for each in group) for group in dates_store.work_groups(list(rows)))

    # One planning lists two TP5 (two subjects' plannings in one file): two works; the outline's copy
    # without a date joins the one it names.
    assert groups(row(1, "TP5 - Décodeur BCD partie 2", due="2026-11-27"), row(2, "TP5 - Oscilloscope et NE555",
                  due="2026-12-04"), row(3, "TP5 - Oscilloscope et NE555", file=2)) == [[1], [2, 3]]
    # Its own page and the planning, other days and other words: one TP (TP07.1).
    assert groups(row(1, "TP07.1 Formulaire web responsive", due="2026-11-19"),
                  row(2, "A10-TP07.1 - Release 0.5.0 et mise en production", due="2026-11-20", file=2)) == [[1, 2]]
    # Words inside the other's; "&" and "et"; plural.
    assert groups(row(1, "TP6 - AOP", due="2026-12-22"), row(2, "TP6 - Les amplificateurs opérationnels (AOP)",
                  file=2)) == [[1, 2]]
    assert groups(row(1, "TP4 - TCP/UDP & Linux", due="2026-10-13"), row(2, "TP4 - TCP/UDP et Linux",
                  due="2026-10-26", file=2)) == [[1, 2]]
    # Without a number: the same words on the same day (or no day); other exercises stay apart.
    assert groups(row(1, "QCM A10", "quiz", "2026-11-19"), row(2, "QCM sur le support de cours A10", "quiz",
                  "2026-11-19", 2)) == [[1, 2]]
    assert groups(row(1, "Exercice : PDS standard", "autre"), row(2, "Exercice : SDP standard", "autre")) == [[1], [2]]
    assert groups(row(1, "QCM", "quiz", "2026-10-01"), row(2, "QCM", "quiz", "2026-10-08")) == [[1], [2]]
    # A row without a number that clearly names a numbered TP joins it.
    assert groups(row(1, "A02-TP02 - Environnement de développement web et manuel technique", due="2026-09-24"),
                  row(2, "TP environnement de développement web (nginx, PHP, Xdebug)", due="2026-09-21", file=2),
                  row(3, "Rapports de travaux pratiques (à rendre avant le TP suivant)", file=3)) == [[1, 2], [3]]


def test_the_states_and_what_stays_at_the_top():
    def item(kind: str, due: str, done: bool = False) -> dates_store.Item:
        return dates_store.Item("deadline", "ai:1", 1, "S", 0, kind, "T", "", due, "", done=done)

    today = date(2026, 10, 10)
    assert dates_store.status(item("rendu", "2026-10-08"), today) == ("late", 2)
    assert dates_store.status(item("examen", "2026-10-08"), today) == ("past", 2)
    assert dates_store.status(item("rendu", "2026-10-08", done=True), today) == ("done", 0)
    assert dates_store.status(item("test", "2026-10-10"), today) == ("today", 0)
    assert dates_store.status(item("test", "2026-10-11"), today) == ("tomorrow", 1)
    assert dates_store.status(item("examen", "2026-10-22"), today) == ("soon", 12)
    # At the top: what is coming, and work missed in the last 7 days.
    assert dates_store.upcoming(item("rendu", "2026-10-03"), today)
    assert not dates_store.upcoming(item("rendu", "2026-10-02"), today)
    assert not dates_store.upcoming(item("examen", "2026-10-09"), today)
    assert not dates_store.upcoming(item("rendu", "2026-10-09", done=True), today)
    # H4: an exam or a test can be ticked too (a QCM taken this morning); a ticked date stays near
    # the top, where it was, until its time is over.
    assert dates_store.status(item("test", "2026-10-10", done=True), today) == ("done", 0)
    assert item("test", "2026-10-10").tickable and not item("examen", "").tickable
    assert dates_store.near(item("rendu", "2026-10-09", done=True), today)
    assert dates_store.near(item("test", "2026-10-10", done=True), today)
    assert not dates_store.near(item("test", "2026-10-09", done=True), today)
    assert not dates_store.near(item("rendu", "2026-10-02", done=True), today)


def test_a_list_shows_what_is_still_to_do_first():
    # R2 (the user's answer of 2026-11-26): the late work, then what comes; the done ones in "Done", the past in
    # "Past"; a date ticked while you look stays in its place until you leave the page.
    def item(key: str, kind: str, due: str, done: bool = False) -> dates_store.Item:
        return dates_store.Item("deadline", key, 1, "S", 0, kind, key, "", due, "", done=done)

    today = date(2026, 10, 10)
    items = [item("old", "examen", "2026-09-01"), item("late", "rendu", "2026-10-08"),
             item("ticked", "rendu", "2026-10-09", done=True), item("soon", "test", "2026-10-12"),
             item("done", "rendu", "2026-10-14", done=True), item("exam", "examen", "2026-10-20")]
    top, done, past = dates_store.list_parts(items, today)
    assert [found.key for found in top] == ["late", "soon", "exam"]
    assert [found.key for found in done] == ["ticked", "done"] and [found.key for found in past] == ["old"]
    top, done, _past = dates_store.list_parts(items, today, {"done"})
    assert [found.key for found in top] == ["late", "soon", "done", "exam"] and [found.key for found in done] == ["ticked"]


def test_subject_cards_and_the_fiche_follow_your_changes(course):
    conn, _, _ = course
    items = dates_store.deadline_items(conn)
    rendu, exam = find(items, "rendu"), find(items, "examen")
    subject = rendu.subject_id
    dates_store.set_done(conn, rendu, True)
    assert analysis_store.next_dates(conn, TODAY)[subject]["title_fr"] == "Examen écrit"  # done: skipped
    dates_store.save_deadline(conn, None, subject, "inscription", "Inscription aux examens", day(3), "")
    assert analysis_store.next_dates(conn, TODAY)[subject]["title_fr"] == "Inscription aux examens"
    dates_store.delete(conn, exam)
    deadlines = fiche.fiche_data(conn, subject)["deadlines"]
    assert [(row[2], row[5]) for row in deadlines] == [
        ("QCM A01", "to_check"), ("Rendu TP01", "to_check"), ("Inscription aux examens", "yours")]


# ----- in the window -----

def test_the_deadlines_page(qapp, course):
    conn, etudes, _ = course
    window = MainWindow(conn, etudes)
    window.show_page("deadlines")
    page = window.deadlines_page
    assert len(rows(page, "date:")) == 2 and page.eyebrow.full_text == "2 upcoming · 3 to check"
    assert {"Tomorrow", "In 12 days", "To check", "found in 2 files"} <= set(texts(page)) | {
        part for text in texts(page) for part in text.split(" · ")}
    # The past QCM is in the closed "Past" group.
    toggle = next(button for button in page.findChildren(QPushButton) if button.text().endswith("Past (1)"))
    toggle.click()
    settle(page)
    assert len(rows(page, "date:")) == 3

    page.findChild(QPushButton, "looks_right").click()  # the first row: the hand-in
    settle(page)
    assert page.eyebrow.full_text == "2 upcoming · 2 to check"
    rendu_row = next(card for card in rows(page, "date:") if "Rendu TP01" in texts(card))
    rendu_row.findChild(QCheckBox).setChecked(True)  # Done
    settle(page)
    assert dates_store.activity_items(conn)[0].done  # its TP too
    rendu_row = next(card for card in rows(page, "date:") if "Rendu TP01" in texts(card))
    assert "Done" in texts(rendu_row)
    # H4: it stays at the top, green, and no longer counts as upcoming.
    assert rendu_row.property("done") == "true" and page.eyebrow.full_text == "1 upcoming · 2 to check"
    past = next(button for button in page.findChildren(QPushButton) if button.text().endswith("Past (1)"))
    assert past.isVisibleTo(page)
    # One subject chosen: its rows do not repeat its name.
    page.cards.choose(dates_store.deadline_items(conn)[0].subject_id)   # K15: its card
    settle(page)
    assert not any("Réseaux ·" in text for text in texts(page))
    # R2: once you leave the page, the ticked hand-in is in "Done (1)", closed; what is still to do comes first.
    window.show_page("today")
    window.show_page("deadlines")
    settle(page)
    assert not [card for card in rows(page, "date:") if "Rendu TP01" in texts(card) and card.isVisibleTo(page)]
    done = next(button for button in page.findChildren(QPushButton, "group_done") if button.isVisibleTo(page))
    assert done.text().endswith("Done (1)")
    done.click()
    settle(page)
    assert [card for card in rows(page, "date:") if "Rendu TP01" in texts(card) and card.isVisibleTo(page)]
    window.close()


def test_deleting_asks_first(qapp, course, monkeypatch):
    conn, etudes, _ = course
    window = MainWindow(conn, etudes)
    exam = find(dates_store.deadline_items(conn), "examen")
    monkeypatch.setattr(dates_control, "ask_delete", lambda parent, item: False)
    window.dates.delete(exam)
    assert find(dates_store.deadline_items(conn), "examen")  # "Cancel": still there
    monkeypatch.setattr(dates_control, "ask_delete", lambda parent, item: True)
    window.dates.delete(exam)
    assert [item.kind for item in dates_store.deadline_items(conn)] == ["test", "rendu"]


def test_the_activities_page_by_type_then_date(qapp, course):
    # K2 (the user's choice): by type, then by date; "Mark the past ones done" ticks only what is over.
    conn, etudes, answer = course
    answer("a02/index.html", deadlines=[EXAM], activities=[
        {"title_fr": "Série 2 - DNS", "kind": "serie", "date": day(-2), "required": False},
        {"title_fr": "TP2 - Routage", "kind": "tp", "date": day(-5), "required": True},
        {"title_fr": "Quiz DNS", "kind": "quiz", "date": "", "required": False}])
    window = MainWindow(conn, etudes)
    window.show_page("activities")
    page = window.activities_page
    words = [text for text in texts(page) if text in ("TPs and labs", "Séries (exercises)", "Quizzes", "TP2 - Routage",
                                                     "TP01 - Vision d'Internet", "Série 2 - DNS", "Quiz DNS")]
    assert words == ["TPs and labs", "TP2 - Routage", "TP01 - Vision d'Internet", "Séries (exercises)", "Série 2 - DNS",
                     "Quizzes", "Quiz DNS"]
    assert page.eyebrow.full_text == "4 to do · 2 late" and "0 of 2 done" in texts(page)
    marks = [button for button in page.findChildren(QPushButton) if button.text() == "Mark the past ones done"]
    assert len(marks) == 2   # the TPs and the séries; the quiz has no day
    marks[0].click()
    settle(page)
    assert "1 of 2 done" in texts(page) and not find(dates_store.deadline_items(conn), "rendu").done


def test_exercises_inside_lectures_are_apart_and_done_ones_close_the_next_day(qapp, course):
    # K6: an exercise worked inside a lecture (no date, no number, found only in a lecture) is not work: a closed
    # group at the end of its subject, not counted. K7 (the user's choice): ticked today, an activity stays where it
    # is (green); ticked before today, it is in its type's closed "Done" group.
    conn, etudes, answer = course
    answer("a02/dns/index.html", activities=[{"title_fr": "Exercice : déphasage", "kind": "autre", "date": "",
                                              "required": False}])
    answer("a02/index.html", deadlines=[EXAM], activities=[
        {"title_fr": "TP2 - Routage", "kind": "tp", "date": day(-5), "required": True},
        {"title_fr": "TP3 - DNS", "kind": "tp", "date": day(4), "required": True}])
    exercise = next(item for item in dates_store.activity_items(conn) if item.kind == "autre")
    assert dates_store.is_not_work(exercise)
    assert not any(dates_store.is_not_work(item) for item in dates_store.activity_items(conn) if item.kind == "tp")
    rule = dates_store.Item("activity", "ai:9", 1, "S", 0, "tp", "Rapports de TP (à rendre avant le TP suivant)", "",
                            "", "", sources=[dates_store.Source(9, "S/regles.pdf", "Règles", "", "reglement")])
    assert dates_store.is_not_work(rule) and not dates_store.is_not_work(replace(rule, due_date=day(2)))
    tp2 = next(item for item in dates_store.activity_items(conn) if item.title == "TP2 - Routage")
    dates_store.set_done(conn, tp2, True)   # ticked today: it stays where it is
    window = MainWindow(conn, etudes)
    window.show_page("activities")
    page = window.activities_page
    assert page.eyebrow.full_text == "2 to do"   # TP01 and TP3; not the exercise, not TP2 (done)
    names = {"TP2 - Routage", "TP01 - Vision d'Internet", "TP3 - DNS", "Exercice : déphasage"}
    titles = [text for text in texts(page) if text in names]
    assert titles == ["TP2 - Routage", "TP01 - Vision d'Internet", "TP3 - DNS"]   # by date; the exercise is closed
    apart = next(button for button in page.findChildren(QPushButton)
                 if button.text().endswith("Exercises inside the lectures, and rules (1)"))
    apart.click()
    settle(page)
    assert "Exercice : déphasage" in texts(page)
    # The next day TP2 is in the closed "Done (1)" of the TPs.
    conn.execute("UPDATE activities SET done_at = ? WHERE id IN (%s)" % ",".join(map(str, tp2.ai_ids)),
                 (f"{day(-1)}T20:00:00",))
    page.refresh()
    settle(page)
    assert "TP2 - Routage" not in texts(page)
    done = next(button for button in page.findChildren(QPushButton) if button.text().endswith("Done (1)"))
    done.click()
    settle(page)
    assert "TP2 - Routage" in texts(page)


def test_an_activity_shows_its_time_in_the_plan(qapp):
    # K8: a TP whose sheet the study plan gives time says when ("planned Tue 17 Nov, 19:15"); a done one does not.
    from app import planner
    from app.ui.activities_page import ActivitiesPage
    from tests.test_planner import MONDAY, add_document, add_subject, plan

    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    sheet = add_document(conn, subject, "tp1.pdf", "tp", [60])
    conn.execute("INSERT INTO activities (file_id, title_fr, kind, due_date, required) VALUES (?, 'TP1 - HTML', 'tp', ?, 1)",
                 (sheet, (MONDAY + timedelta(days=4)).isoformat()))
    page = ActivitiesPage(conn, dates_control.DatesControl(conn, Path(".")), True)
    page.plan_maker = lambda: plan(conn)
    page.refresh(MONDAY)
    block = next(block for block in plan(conn).blocks if block.work.row["id"] == sheet)
    planned = i18n.t("planned_at", date=date_rows.local_date(block.day, "ddd d MMM"), time=planner.clock(block.start))
    assert planned in texts(page)
    dates_store.set_done(conn, dates_store.activity_items(conn)[0], True)
    page.refresh(MONDAY)
    settle(page)
    assert planned not in texts(page)


def test_a_tick_moves_nothing_and_the_page_stays(qapp, course):
    # K1 (the user: "when I tick a box it moves at once to the end of the list"): the row stays where it
    # is, green, and the page keeps where you were scrolled (the box that had the keyboard let it go).
    conn, etudes, answer = course
    answer("a02/index.html", deadlines=[EXAM], activities=[
        {"title_fr": f"Série {number} - Exercices", "kind": "serie", "date": day(number), "required": False}
        for number in range(2, 30)])
    window = MainWindow(conn, etudes)
    page, scroll = shown_page(qapp, window, "activities")
    bar = scroll.verticalScrollBar()
    assert bar.maximum() > 0
    where = bar.maximum() // 2
    bar.setValue(where)
    qapp.processEvents()
    before = row_on_screen(page, scroll, "activity:", "Série 15 - Exercices")
    order = [card.objectName() for card in rows(page, "activity:")]
    box = before[1].findChild(QCheckBox)
    box.setFocus()
    box.click()
    settle(page)
    for _ in range(3):
        qapp.processEvents()
    assert abs(bar.value() - where) <= 2   # (the rows' heights may differ a little after a build: no QSS here)
    assert 0 <= row_on_screen(page, scroll, "activity:", "Série 15 - Exercices")[0] < scroll.viewport().height()
    after = [card for card in rows(page, "activity:") if shiboken6.isValid(card) and card.isVisible()]
    assert [card.objectName() for card in after] == order
    assert next(card for card in after if "Série 15 - Exercices" in texts(card)).property("done") == "true"
    window.close()


def test_no_page_jumps_after_a_click(qapp, course):
    # K11 (the user: "a click on 'Handed in' sends the page down to its end; fix it everywhere"): the Deadlines
    # page keeps where you were scrolled after a tick; the widget that had the keyboard let it go first.
    from app.ui.widgets import clear_layout

    conn, etudes, answer = course
    answer("a02/index.html", deadlines=[EXAM] + [dict(RENDU, title_fr=f"Rendu de la série {number}", date=day(number))
                                                 for number in range(2, 30)])
    window = MainWindow(conn, etudes)
    page, scroll = shown_page(qapp, window, "deadlines")
    bar = scroll.verticalScrollBar()
    assert bar.maximum() > 0
    where = bar.maximum() // 2
    bar.setValue(where)
    qapp.processEvents()
    before = row_on_screen(page, scroll, "date:", "Rendu de la série 15")
    box = before[1].findChild(QCheckBox)
    box.setFocus()
    box.click()
    settle(page)
    for _ in range(3):
        qapp.processEvents()
    assert abs(bar.value() - where) <= 2
    assert 0 <= row_on_screen(page, scroll, "date:", "Rendu de la série 15")[0] < scroll.viewport().height()
    window.close()
    # The widget that has the keyboard and goes away with its list lets it go.
    holder = QWidget()
    layout = QVBoxLayout(holder)
    boxes = [QCheckBox(str(number)) for number in range(3)]
    for each in boxes:
        layout.addWidget(each)
    holder.show()
    holder.activateWindow()
    boxes[1].setFocus()
    qapp.processEvents()
    had_it = QApplication.focusWidget() is boxes[1]
    clear_layout(layout)
    assert not had_it or QApplication.focusWidget() not in boxes
    holder.close()


def test_a_click_on_an_activity_opens_its_sheet(qapp, course):
    # K3 (the user's choice): its own sheet's page in the app, whose back link returns to Activities.
    conn, etudes, answer = course
    answer("a01/index.html", deadlines=[EXAM, RENDU, QCM],
           activities=[{"title_fr": "TP01 - Vision", "kind": "tp", "date": day(-1), "required": True},
                       {"title_fr": "Quiz du cours", "kind": "quiz", "date": "", "required": False}])
    window = MainWindow(conn, etudes)
    window.show_page("activities")
    page = window.activities_page
    tp_row = next(card for card in rows(page, "activity:") if TP["title_fr"] in texts(card))
    assert tp_row.clickable and tp_row.toolTip() == "Open its sheet"
    tp_row.clicked.emit()
    sheet = conn.execute("SELECT id FROM files WHERE rel_path LIKE '%a01/tp01/index.html'").fetchone()[0]
    assert window.pages.currentWidget() is window.lecture_page and window.lecture_page.file_id == sheet
    assert window.lecture_page.back_button.text() == "← Activities"
    window.lecture_page.back_button.click()
    assert window.pages.currentWidget() is window.activities_page
    # Without a sheet: the file it was found in (the planning).
    quiz_row = next(card for card in rows(page, "activity:") if "Quiz du cours" in texts(card))
    assert quiz_row.toolTip() == "Open the file it was found in"
    quiz_row.clicked.emit()
    assert window.lecture_page.file_id != sheet and window.pages.currentWidget() is window.lecture_page
    # Opened from its subject, the back link goes to the subject again.
    window.show_document(sheet)
    assert window.lecture_page.back_button.text() == "← Réseaux"


def test_an_activity_says_what_it_is_and_what_to_do(qapp, course):
    # K4: its kind, required or not, its hand-in (day and time), a TP's lab day, its week, its own sheet,
    # and what to do (the analysis gives it; a new analysis without it keeps the line).
    conn, etudes, answer = course
    todo = "Install Wireshark and hand in a short report of the captures."
    answer("a01/tp01/index.html", activities=[dict(TP, todo=todo)])
    answer("a01/index.html", deadlines=[EXAM, RENDU, QCM],
           activities=[{"title_fr": "TP 1 : Vision", "kind": "tp", "date": day(-1), "required": True}])
    (tp,) = dates_store.activity_items(conn)
    assert tp.todo == todo
    answer("a01/tp01/index.html", activities=[TP])   # analyzed again, without the line: it stays
    assert dates_store.activity_items(conn)[0].todo == todo
    window = MainWindow(conn, etudes)
    window.show_page("activities")
    (row,) = rows(window.activities_page, "activity:")
    words = texts(row)
    assert todo in words
    facts = next(text for text in words if text.startswith("TP · "))
    tomorrow = date_rows.local_date(TODAY + timedelta(days=1), "ddd d MMM")
    yesterday = date_rows.local_date(TODAY - timedelta(days=1), "ddd d MMM")
    assert facts == (f"TP · mandatory · due {tomorrow}, 23:59 · lab {yesterday} · A01 · "
                     f"sheet: a01/tp01/index.html")
    assert "Write them with AI" not in [button.text() for button in window.activities_page.findChildren(QPushButton)]


def test_write_the_lines_of_what_to_do_with_ai(qapp, course, monkeypatch):
    # K4 (the user's choice): the activities there are get their line in one small call per subject, after
    # the usual question; the done ones are not asked about.
    from tests.test_analysis_control import wait_until
    from tests.test_study import Answers

    conn, etudes, answer = course
    answer("a02/index.html", deadlines=[EXAM], activities=[
        {"title_fr": "Série 2 - DNS", "kind": "serie", "date": day(3), "required": False},
        {"title_fr": "Quiz DNS", "kind": "quiz", "date": "", "required": False}])
    done = next(item for item in dates_store.activity_items(conn) if item.kind == "quiz")
    dates_store.set_done(conn, done, True)
    window = MainWindow(conn, etudes)
    window.show_page("activities")
    page = window.activities_page
    assert "Some activities still to do have no “what to do” line yet (2)." in texts(page)
    answers = Answers(monkeypatch)
    messages = []
    window.study.message.connect(messages.append)
    page.findChild(QPushButton, "write_todos").click()
    wait_until(qapp, lambda: messages)
    assert answers.asked == ["What to do, for each activity"]
    assert messages == ["2 activities got their “what to do” line"]
    assert window.analysis.provider.calls[-1].startswith("Subject: Réseaux\n1. tp: TP01 - Vision d'Internet")
    lines = {item.title: item.todo for item in dates_store.activity_items(conn)}
    assert lines == {TP["title_fr"]: "[fake] do tp: TP01 - Vision d'Internet", "Série 2 - DNS": "[fake] do serie: Série 2 - DNS",
                     "Quiz DNS": ""}
    settle(page)
    assert page.findChild(QPushButton, "write_todos") is None or not page.findChild(QPushButton, "write_todos").isVisible()
    assert "[fake] do serie: Série 2 - DNS" in texts(page)


def test_subject_cards_on_the_deadlines_and_activities_pages(qapp, course):
    # K15 (the user: "like the Subjects page: first the subjects, each in its box, with the details on it"): an "All"
    # card first, chosen when the page opens (the user's answer); a click shows that subject only; the menu is gone.
    from PySide6.QtWidgets import QComboBox

    conn, etudes, answer = course
    conn.execute("INSERT INTO subjects (name, color) VALUES ('Analyse', 3)")
    window = MainWindow(conn, etudes)
    for key, page in (("deadlines", window.deadlines_page), ("activities", window.activities_page)):
        window.show_page(key)
        names = [card.objectName() for card in page.findChildren(Card) if card.objectName().startswith("subject_card:")
                 and card.isVisibleTo(page)]
        reseaux = dates_store.deadline_items(conn)[0].subject_id
        analyse = conn.execute("SELECT id FROM subjects WHERE name = 'Analyse'").fetchone()[0]
        assert names == ["subject_card:0", f"subject_card:{analyse}", f"subject_card:{reseaux}"]   # by name
        assert page.cards.current == 0 and not page.findChildren(QComboBox)
        all_card = page.findChild(Card, "subject_card:0")
        assert all_card.property("chosen") == "true"
    activities = window.activities_page
    card = next(card for card in activities.findChildren(Card) if card.objectName() == f"subject_card:{reseaux}"
                and card.isVisibleTo(activities))
    assert texts(card)[-1].startswith("1 to do") and "next " in texts(card)[-1]
    empty = next(card for card in activities.findChildren(Card) if card.objectName() == f"subject_card:{analyse}"
                 and card.isVisibleTo(activities))
    assert "Nothing to do" in texts(empty)
    activities.cards.choose(analyse)
    settle(activities)
    assert not [card for card in rows(activities, "activity:") if card.isVisibleTo(activities)]
    deadlines = window.deadlines_page
    deadlines.cards.choose(reseaux)
    settle(deadlines)
    assert len([card for card in rows(deadlines, "date:") if card.isVisibleTo(deadlines)]) == 2
    window.close()


def test_the_subject_page_shows_its_dates(qapp, course):
    conn, etudes, _ = course
    window = MainWindow(conn, etudes)
    window.show_subject("Réseaux")
    page = window.subject_page
    # N1: the weeks are cards; the dates are a card beside the opened week (R2's order: what is to come first). O13:
    # the "Exams" card is always there.
    assert list(page.week_cards) == ["unit:A01", "unit:A02", "exams"]
    assert page.current_key == "unit:A02"  # still the newest week first
    settle(page)
    assert len(rows(page.dates_card, "date:")) == 2
    assert any(button.text().endswith("Past (1)") for button in page.dates_card.findChildren(QPushButton))


def test_adding_and_correcting_in_the_windows(qapp, course):
    conn, _, _ = course
    exam = find(dates_store.deadline_items(conn), "examen")
    dialog = DeadlineDialog(conn, None, exam.subject_id)
    dialog.title_edit.setText("Inscription aux examens")
    dialog.time_edit.setText("9:5")
    dialog._try_save()
    assert dialog.problem.text() == "Write the time as HH:MM, for example 23:59."
    assert dialog.result() != QDialog.DialogCode.Accepted
    dialog.time_edit.setText("9:05")
    dialog._try_save()
    assert dialog.result() == QDialog.DialogCode.Accepted
    dialog.save()
    mine = next(item for item in dates_store.deadline_items(conn) if item.yours)
    assert (mine.title, mine.kind, mine.due_time, mine.sources) == ("Inscription aux examens", "rendu", "09:05", [])

    # A date the AI found: its sentence is shown, its subject cannot change.
    dialog = DeadlineDialog(conn, exam, exam.subject_id)
    assert not dialog.subject_box.isEnabled()
    assert f"The course says: “{EXAM['source_quote']}”" in texts(dialog)
    # An activity: the subject's weeks are offered.
    dialog = ActivityDialog(conn, None, exam.subject_id)
    assert [dialog.week_box.itemText(index) for index in range(dialog.week_box.count())] == ["—", "A01", "A02"]


def test_the_date_field_shows_its_date_with_the_theme(qapp, course):
    # A themed number box once left its inner field 1 pixel wide (the reader's page number,
    # 2026-11-09). The date field has the theme's look too: is there room for its date?
    from app.ui.theme import theme

    conn, _, _ = course
    theme.Theme("dark").apply(qapp)
    try:
        dialog = DeadlineDialog(conn, None, None)
        dialog.show()
        qapp.processEvents()
        field = dialog.date_edit.findChild(QLineEdit)
        assert field.width() >= field.fontMetrics().horizontalAdvance("28.09.2026")
        dialog.close()
    finally:
        qapp.setStyleSheet("")


def test_a_date_field_reads_left_to_right_in_arabic(qapp):
    """In Arabic, Qt wrote the date field "2026.12.21" (the checks of Stage 16)."""
    from PySide6.QtCore import Qt

    from app.ui.date_dialogs import _date_field

    qapp.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    try:
        assert _date_field(date(2026, 12, 21)).text() == "21.12.2026"
    finally:
        qapp.setLayoutDirection(Qt.LayoutDirection.LeftToRight)


def test_few_dates_keep_their_height(qapp):
    """With few dates, the rows shared the page's empty height (seen in the checks of 17a)."""
    from app.ui.deadlines_page import DeadlinesPage
    from tests.test_planner import add_date, add_document, add_subject

    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    page_id = add_document(conn, subject, "tp.html", "tp", [])
    add_date(conn, page_id, "rendu", date.today() + timedelta(days=3), "Rendu TP3")
    page = DeadlinesPage(conn, dates_control.DatesControl(conn, Path(".")), True)
    page.resize(1000, 1200)
    page.show()
    page.refresh()
    for _ in range(5):
        qapp.processEvents()
    (row,) = [card for card in page.findChildren(Card) if card.isVisible() and card.objectName().startswith("date:")]
    assert row.height() == row.sizeHint().height()
    page.close()
    page.deleteLater()


def test_a_date_without_a_time_joins_the_same_date_with_a_time(course):
    # I1 (the fourth round): "QCM A10" (no time) and "QCM sur le support … A10" (08:15) were two rows on Today.
    conn, _, answer = course
    answer("a02/index.html", deadlines=[EXAM, dict(QCM, title_fr="QCM sur le support de A01", time="08:15")])
    (qcm,) = [item for item in dates_store.deadline_items(conn) if item.kind == "test"]
    assert qcm.due_time == "08:15" and qcm.title == "QCM sur le support de A01" and len(qcm.sources) == 2
    # Two different times that day: maybe two real tests, so the copy without a time stays apart.
    answer("a02/index.html", deadlines=[EXAM, dict(QCM, title_fr="QCM 1", time="08:15"),
                                        dict(QCM, title_fr="QCM 2", time="13:00")])
    times = sorted(item.due_time for item in dates_store.deadline_items(conn) if item.kind == "test")
    assert times == ["", "08:15", "13:00"]


def test_ticking_remembers_when(course, monkeypatch):
    # I2 (the fourth round): a date ticked today stays on Today, green, until the day ends.
    conn, _, _ = course
    monkeypatch.setattr(dates_store, "_now", lambda: "2026-11-19T08:30:00")
    rendu = find(dates_store.deadline_items(conn), "rendu")
    dates_store.set_done(conn, rendu, True)
    rendu = find(dates_store.deadline_items(conn), "rendu")
    assert rendu.done and rendu.done_at == "2026-11-19T08:30:00"
    assert dates_store.activity_items(conn)[0].done_at == "2026-11-19T08:30:00"       # its TP too
    dates_store.save_deadline(conn, rendu, rendu.subject_id, "rendu", "Rendu TP01 corrigé", rendu.due_date, "")
    rendu = next(item for item in dates_store.deadline_items(conn) if item.title == "Rendu TP01 corrigé")
    assert rendu.yours and rendu.done_at == "2026-11-19T08:30:00"                     # a correction keeps it
    dates_store.set_done(conn, rendu, False)
    rendu = next(item for item in dates_store.deadline_items(conn) if item.title == "Rendu TP01 corrigé")
    assert not rendu.done and rendu.done_at == ""
