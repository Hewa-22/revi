"""Checks for M6: the dates still to come as a calendar file (.ics): one event per date (a time in UTC, or the
whole day), escaped and folded lines, the same UID at the next export; the Deadlines page's button (the subject shown,
or all; nothing to come: no window)."""
from datetime import date, datetime, time, timedelta, timezone

from PySide6.QtWidgets import QPushButton

from app import dates_store, db, i18n, ics
from app.ui.main_window import MainWindow
from tests.test_planner import add_date, add_document, add_subject
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

TODAY = date.today()   # the page exports from today
LONG = "Présentation du projet de semestre devant le jury, avec démonstration et questions"


def some_dates(conn) -> dict[str, int]:
    web = add_subject(conn, "Technologie Internet")
    elec = add_subject(conn, "Électronique")
    empty = add_subject(conn, "Programming")
    page = add_document(conn, web, "tp.html", "tp", [])
    lecture = add_document(conn, elec, "c1.pdf", "cours", [30])
    add_date(conn, page, "rendu", TODAY + timedelta(days=3), "Rendu TP3; site, VPS")
    add_date(conn, page, "rendu", TODAY + timedelta(days=5), "Rendu TP4", done=True)
    add_date(conn, lecture, "test", TODAY + timedelta(days=1), "QCM A10")
    add_date(conn, lecture, "test", TODAY - timedelta(days=2), "QCM passé")
    add_date(conn, lecture, "examen", TODAY + timedelta(days=10), "Examen écrit")
    add_date(conn, lecture, "presentation", TODAY + timedelta(days=20), LONG)
    conn.execute("UPDATE deadlines SET due_time = '23:59' WHERE title_fr LIKE 'Rendu TP3%'")
    conn.execute("UPDATE deadlines SET due_time = '13:00' WHERE title_fr = 'Examen écrit'")
    return {"web": web, "elec": elec, "empty": empty}


def stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def test_the_file_has_the_dates_still_to_come():
    conn = db.connect(":memory:")
    some_dates(conn)
    items = ics.coming(dates_store.deadline_items(conn), TODAY)
    assert [item.title for item in items] == ["QCM A10", "Rendu TP3; site, VPS", "Examen écrit", LONG]
    now = datetime(2026, 11, 21, 18, 30)
    text = ics.calendar(items, now)
    assert text.startswith("BEGIN:VCALENDAR\r\n") and text.endswith("END:VCALENDAR\r\n")
    assert text.count("BEGIN:VEVENT") == 4
    assert all(len(line.encode("utf-8")) <= 75 for line in text.split("\r\n"))   # folded
    whole = text.replace("\r\n ", "")
    events = whole.split("BEGIN:VEVENT")[1:]
    qcm, hand_in, exam, long = events
    day = TODAY + timedelta(days=1)
    assert f"DTSTART;VALUE=DATE:{day:%Y%m%d}" in qcm and f"DTEND;VALUE=DATE:{day + timedelta(days=1):%Y%m%d}" in qcm
    start = datetime.combine(TODAY + timedelta(days=10), time(13, 0))
    assert f"DTSTART:{stamp(start)}" in exam and f"DTEND:{stamp(start + timedelta(hours=1))}" in exam
    assert f"DTSTART:{stamp(datetime.combine(TODAY + timedelta(days=3), time(23, 59)))}" in hand_in
    assert "DTEND" not in hand_in                                     # a hand-in is a moment
    assert "SUMMARY:Rendu TP3\\; site\\, VPS · Technologie Internet" in hand_in
    assert f"SUMMARY:{LONG.replace(',', chr(92) + ',')} · Électronique" in long
    assert "DESCRIPTION:examen · Électronique" in exam
    uids = [line for line in whole.split("\r\n") if line.startswith("UID:")]
    assert len(set(uids)) == 4
    again = ics.calendar(items, now + timedelta(days=1)).replace("\r\n ", "")
    assert [line for line in again.split("\r\n") if line.startswith("UID:")] == uids   # the same at the next export


def test_the_deadlines_page_exports_what_it_shows(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    conn = db.connect(":memory:")
    subjects = some_dates(conn)
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    page = window.deadlines_page
    page.refresh()
    asked, said = [], []

    def pick(suggested):
        asked.append(suggested.name)
        return tmp_path / "mes dates"   # without its ending: ".ics" is added

    page.pick_file = pick
    page.done.connect(said.append)
    button = page.findChild(QPushButton, "ics_export")
    button.click()
    saved = tmp_path / "mes dates.ics"
    assert asked == ["Study dates.ics"] and said == ["4 date(s) saved in mes dates.ics"]
    assert saved.read_text(encoding="utf-8").count("BEGIN:VEVENT") == 4
    assert not (tmp_path / "mes dates.ics.part").exists()
    # One subject chosen: its dates only, its name in the file's name.
    page.cards.choose(subjects["elec"])
    button.click()
    assert asked[-1] == "Study dates - Électronique.ics" and said[-1] == "3 date(s) saved in mes dates.ics"
    # Nothing to come: said, and no window.
    page.cards.choose(subjects["empty"])
    button.click()
    assert len(asked) == 2 and said[-1] == "No date to come to export"
    window.close()
