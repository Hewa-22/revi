"""Checks for part 17a, the Cyberlearn calendar: reading Moodle's iCal export, the kinds of dates,
the courses linked to subjects, the dates joining the others (and the AI's twin), a coming date that
leaves the calendar, the readings in the background (never the address in a message), and the
Settings page's Cyberlearn section. No network: the reading is replaced."""
from datetime import date, datetime, timezone

from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QPushButton

from app import cyberlearn, dates_store, db
from app.config import load_config
from app.i18n import t
from app.ui.main_window import PAGE_SETTINGS, MainWindow
from tests.test_planner import add_date, add_document, add_subject
from tests.test_study import wait_until
from tests.test_today_page import MADE, visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

NOW = datetime(2026, 11, 16, 9, 0)
ADDRESS = "https://cyberlearn.example/calendar/export_execute.php?userid=1&authtoken=SECRETKEY&preset_what=all"


def calendar(*events: str) -> str:
    return "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + "".join(events) + "END:VCALENDAR\r\n"


def event(uid: str, summary: str, start: str, course: str = "Technologies Internet (2026-2027)") -> str:
    lines = ["BEGIN:VEVENT", f"UID:{uid}@cyberlearn.example", f"SUMMARY:{summary}", f"DTSTART{start}"]
    if course:
        lines.append(f"CATEGORIES:{course}")
    return "\r\n".join(lines + ["END:VEVENT", ""])


ICS = calendar(
    event("1", "TP 3 is due", ":20261120T235900"),
    event("2", "QCM A10 opens", ":20261119T080000"),
    event("3", "QCM A10 closes", ":20261119T091500"),
    event("4", "Examen écrit (semaines A01 \\, A09)", ";VALUE=DATE:20261130"),
    event("5", "Une séance de questions-réponses sur le projet du semestre avec les assistants du c\r\n ours", ":20261125T130000"),
    event("6", "My own reminder", ":20261121T100000", course=""),
)


def test_reading_the_calendar():
    events = {found.uid.split("@")[0]: found for found in cyberlearn.parse(ICS)}
    assert sorted(events) == ["1", "3", "4", "5", "6"]                 # the opening is left out
    assert (events["1"].title, events["1"].kind, events["1"].due_date, events["1"].due_time) == (
        "TP 3", "rendu", "2026-11-20", "23:59")
    assert (events["3"].title, events["3"].kind) == ("QCM A10", "test")
    assert (events["4"].title, events["4"].kind, events["4"].due_time) == ("Examen écrit (semaines A01 , A09)", "examen", "")
    assert events["5"].title.endswith("avec les assistants du cours") and events["5"].kind == "autre"
    assert events["1"].course == "Technologies Internet (2026-2027)" and events["6"].course == ""
    # A UTC time is turned into this PC's clock.
    utc = cyberlearn.parse(calendar(event("7", "TP 4 is due", ":20261120T225900Z")))[0]
    local = datetime(2026, 11, 20, 22, 59, tzinfo=timezone.utc).astimezone()
    assert (utc.due_date, utc.due_time) == (local.date().isoformat(), local.strftime("%H:%M"))
    assert [cyberlearn.classify(text) for text in ("Devoir 2 est à remettre", "Quiz 1 s'ouvre", "Quiz 1 se ferme",
                                                   "Forum closes")] == ["rendu", None, "test", "autre"]


def test_courses_are_linked_once_and_their_dates_join_the_others():
    conn = db.connect(":memory:")
    web = add_subject(conn, "Technologie Internet")
    add_subject(conn, "Electronique")
    page = add_document(conn, web, "tp3.html", "tp", [])
    add_date(conn, page, "rendu", date(2026, 11, 20), "Rendu TP3", done=True)
    result = cyberlearn.sync(conn, cyberlearn.parse(ICS), NOW)
    (course,) = cyberlearn.courses(conn)
    assert result.new_courses == [course.course] and course.proposed == web and not course.confirmed
    # Not confirmed yet: its dates wait.
    assert [item.title for item in dates_store.deadline_items(conn)] == ["Rendu TP3"]
    cyberlearn.link(conn, course.course, web)
    items = {item.title: item for item in dates_store.deadline_items(conn)}
    assert sorted(items) == ["Examen écrit (semaines A01 , A09)", "QCM A10", "TP 3", "Une séance de questions-réponses"
                             " sur le projet du semestre avec les assistants du cours"]
    # The AI's "Rendu TP3" of the same day is part of "TP 3" now, and it was ticked done.
    tp = items["TP 3"]
    assert tp.calendar_id is not None and tp.done and len(tp.ai_ids) == 1 and not tp.to_check
    # P18: its key is its meaning, the same as the AI's date had alone.
    assert tp.key == f"date:{web}:2026-11-20:rendu:tp3"
    # The second reading: the exam left the calendar (a coming date: "removed"); TP 3 is past, gone and kept.
    later = datetime(2026, 11, 22, 9, 0)
    result = cyberlearn.sync(conn, cyberlearn.parse(calendar(event("3", "QCM A10 closes", ":20261119T091500"))), later)
    assert result.removed == 2      # the exam and the session (coming); the past TP 3 only left the window
    titles = [item.title for item in dates_store.deadline_items(conn)]
    assert "TP 3" in titles and "Examen écrit (semaines A01 , A09)" not in titles
    removed = [item for item in dates_store.deadline_items(conn, include_removed=True) if item.removed]
    assert {item.title for item in removed} >= {"Examen écrit (semaines A01 , A09)"}
    # You change a Cyberlearn date: your own row replaces it; deleting one hides it.
    qcm = next(item for item in dates_store.deadline_items(conn) if item.title == "QCM A10")
    dates_store.save_deadline(conn, qcm, web, "test", "QCM A10 (salle C10)", qcm.due_date, "09:15")
    assert [item.title for item in dates_store.deadline_items(conn) if item.kind == "test"] == ["QCM A10 (salle C10)"]
    exam = removed[0]
    dates_store.delete(conn, exam)
    assert exam.title not in [item.title for item in dates_store.deadline_items(conn, include_removed=True)]


def make_window(conn, tmp_path, fetcher) -> MainWindow:
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path, config=load_config(config_path), config_path=config_path)
    MADE.append(window)
    window.calendar.fetcher = fetcher
    window.calendar.clock = lambda: NOW
    return window


def test_reading_in_the_background_and_the_settings(qapp, tmp_path):
    conn = db.connect(":memory:")
    web = add_subject(conn, "Technologie Internet")
    asked = []

    def fake_fetch(url: str) -> str:
        asked.append(url)
        return ICS

    window = make_window(conn, tmp_path, fake_fetch)
    messages = []
    window.calendar.message.connect(messages.append)
    window.calendar.check_if_due()           # no address yet: nothing
    assert asked == []
    window.show_page(PAGE_SETTINGS)
    page = window.settings_page
    field = visible(page, QLineEdit, "calendar_url")[0]
    assert field.echoMode() == QLineEdit.EchoMode.Password
    field.setText(ADDRESS)
    field.editingFinished.emit()                    # saved, and read at once
    wait_until(qapp, lambda: messages)
    assert asked == [ADDRESS] and window.config["cyberlearn"]["calendar_url"] == ADDRESS
    assert messages == [t("calendar_new_courses", count=1)]
    combo = visible(page, QComboBox, "course:Technologies Internet (2026-2027)")[0]
    assert combo.currentData() == web                      # proposed
    visible(page, QPushButton, "confirm_course:Technologies Internet (2026-2027)")[0].click()
    assert len(dates_store.deadline_items(conn)) == 4      # the event of no course is left out
    assert t("settings_calendar_last", when="", count=0).split(":")[0] in visible(page, QLabel, "calendar_state")[0].text()
    # Read again only when it is due (6 hours later).
    window.calendar.check_if_due()
    assert len(asked) == 1
    window.calendar.clock = lambda: datetime(2026, 11, 16, 15, 1)
    window.calendar.check_if_due()
    wait_until(qapp, lambda: len(asked) == 2 and not window.calendar.busy())
    window.close()


def test_a_failed_reading_never_shows_the_address(qapp, tmp_path):
    conn = db.connect(":memory:")

    def broken(url: str) -> str:
        raise ConnectionError(f"Max retries exceeded with url: {url}")

    window = make_window(conn, tmp_path, broken)
    window.config["cyberlearn"]["calendar_url"] = ADDRESS
    messages = []
    window.calendar.message.connect(messages.append)
    window.calendar.check()
    wait_until(qapp, lambda: messages)
    assert "SECRETKEY" not in messages[0] and "authtoken" not in messages[0]
    last = cyberlearn.last_check(conn)
    assert last["outcome"] == "failed" and "SECRETKEY" not in last["detail"]
    window.close()
