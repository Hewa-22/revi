"""Checks for Stage 9: your progress (Mark as studied, Hard, study time), the focus timer, a
subject's % and your speed. The timer runs on a pretend clock: no test waits 50 minutes."""
from datetime import date, timedelta

import pytest
import shiboken6
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from app import analysis, analysis_store, db, i18n, progress_store, scanner, study_store
from app.ai.fake import FakeProvider
from app.progress_store import SectionProgress
from app.ui import progress_control, study_control
from app.ui.focus_timer import BLOCK_SECONDS, FocusTimer
from app.ui.main_window import MainWindow
from app.ui.widgets import CheckMark, ProgressRing
from tools import make_samples

ANSWER = {
    "documents": [{"source": 1, "document_type": "cours", "display_title_fr": "Cours 1 - Les limites",
                   "display_title_translated": "Lecture 1 - Limits"}],
    "sections": [
        {"source": 1, "title_fr": "Les limites", "title_translated": "Limits", "start_page": 1, "end_page": 1,
         "est_minutes": 40, "difficulty": 3, "keywords_en": ["limit"], "keywords_fr": ["limite"]},
        {"source": 1, "title_fr": "La continuité", "title_translated": "Continuity", "start_page": 2,
         "end_page": 2, "est_minutes": 30, "difficulty": 2, "keywords_en": ["continuity"], "keywords_fr": ["continuité"]},
    ],
    "deadlines": [], "grading_rules": [], "activities": [],
}


@pytest.fixture
def lecture(tmp_path, monkeypatch):
    """Analyse with one lecture (C1.pdf, 2 pages, 2 sections: 40 and 30 minutes).
    Returns (conn, the Etudes folder, file id, analyze(): the same answer again)."""
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    monkeypatch.setattr(study_control, "ask_first", lambda *arguments: False)  # no study pack
    (tmp_path / "Analyse").mkdir()
    make_samples.make_pdf(tmp_path / "Analyse" / "C1.pdf")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    row = analysis_store.file_rows(conn)[0]

    def analyze() -> None:
        analysis_store.save_answer(conn, analysis_store.to_analyze(row), analysis.check_answer(ANSWER),
                                   FakeProvider(), "fake")

    analyze()
    return conn, tmp_path, row["id"], analyze


class Clock:
    """A pretend clock for the timer: it only moves when a test moves it."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def run(timer, clock: Clock, seconds: int, step: int = 10) -> None:
    """The clock moves while the timer ticks (twice a second in the app). P35: a jump with no tick in between is a
    sleep of the PC, a pause."""
    for _ in range(seconds // step):
        clock.now += step
        timer.tick()


def texts(widget) -> list[str]:
    return [getattr(label, "full_text", label.text()) for label in widget.findChildren(QLabel)]


def settle(page) -> None:
    """Delete the widgets of a page's last rebuild now (only this page's: see test_study.py)."""
    for widget in page.findChildren(QWidget):
        if shiboken6.isValid(widget):
            QApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)


# ----- the data -----

def test_your_marks_stay_after_a_new_analysis(lecture):
    conn, _, file_id, analyze = lecture
    first, second = study_store.sections_of(conn, file_id)
    progress_store.mark_studied(conn, first["id"], True)
    progress_store.set_hard(conn, second["id"], True)
    progress_store.add_time(conn, first["id"], 25 * 60, "hand")
    analyze()  # the same lecture analyzed again: same titles, same rows
    progress = progress_store.section_progress(conn, [first["id"], second["id"]])
    assert progress[first["id"]] == SectionProgress(25 * 60, True, False)
    assert progress[second["id"]] == SectionProgress(0, False, True)
    progress_store.mark_studied(conn, first["id"], False)  # undone
    assert not progress_store.section_progress(conn, [first["id"]])[first["id"]].studied


def test_states_and_hard_parts():
    section = {"start_page": 3, "est_minutes": 30, "difficulty": 2}
    assert progress_store.state(section, SectionProgress(), None) == ""
    assert progress_store.state(section, SectionProgress(), 4) == "started"  # the reader reached it
    assert progress_store.state(section, SectionProgress(seconds=60), None) == "started"
    assert progress_store.state(section, SectionProgress(studied=True), None) == "studied"
    assert progress_store.hard_reasons(section, SectionProgress()) == []
    assert progress_store.hard_reasons(dict(section, difficulty=4), SectionProgress()) == ["difficulty"]
    assert progress_store.hard_reasons(section, SectionProgress(marked_hard=True)) == ["marked"]
    assert progress_store.hard_reasons(section, SectionProgress(seconds=61 * 60)) == ["slow"]  # > 2 × 30 min


def test_a_subject_percent_is_weighted_by_time_and_the_speed_needs_an_hour(lecture):
    conn, _, file_id, _ = lecture
    first, second = study_store.sections_of(conn, file_id)
    subject = conn.execute("SELECT subject_id FROM files WHERE id = ?", (file_id,)).fetchone()[0]
    assert progress_store.subject_progress(conn, subject).percent == 0
    progress_store.mark_studied(conn, first["id"], True)
    progress_store.add_time(conn, first["id"], 50 * 60, "timer")
    numbers = progress_store.subject_progress(conn, subject)
    assert numbers.percent == 57 and numbers.speed is None  # 40 of 70 minutes; under 1 hour
    progress_store.add_time(conn, first["id"], 10 * 60, "hand")
    assert progress_store.subject_progress(conn, subject).speed == 1.5  # 60 min for a 40-min section
    assert progress_store.document_progress(conn, [file_id]) == {file_id: (1, 2)}


# ----- where to go on, and a document's state (part D2) -----

def add_lecture(conn, etudes, name: str) -> int:
    """One more lecture in Analyse, with the same two sections. Returns its file id."""
    make_samples.make_pdf(etudes / "Analyse" / name)
    scanner.scan(conn, etudes)
    row = next(row for row in analysis_store.file_rows(conn) if row["rel_path"].endswith(name))
    analysis_store.save_answer(conn, analysis_store.to_analyze(row), analysis.check_answer(ANSWER), FakeProvider(),
                               "fake")
    return row["id"]


def test_continue_follows_the_last_thing_you_did(lecture):
    conn, etudes, file_id, _ = lecture
    second_id = add_lecture(conn, etudes, "C2.pdf")
    first, second = study_store.sections_of(conn, file_id)
    other = study_store.sections_of(conn, second_id)

    def point():
        return progress_store.continue_point(conn, study_store.documents(conn, "Analyse"))

    # Nothing done yet: "Start" at the first lecture's first section.
    start = point()
    assert (start.row["id"], start.section["id"], start.number, start.count) == (file_id, first["id"], 1, 2)
    assert not start.started and start.page == 0
    # The reader reached page 2: the section that holds it, at that page.
    study_store.save_reading_page(conn, file_id, 2)
    reached = point()
    assert (reached.section["id"], reached.page, reached.started) == (second["id"], 2, True)
    # Study time on the first section, later: that section, with no page to open.
    progress_store.add_time(conn, first["id"], 600, "timer")
    conn.execute("UPDATE study_log SET logged_at = '2099-01-01T10:00:00'")
    assert (point().section["id"], point().page) == (first["id"], 0)
    # It is marked as studied: the next section of the same lecture (the page you reached is in it).
    progress_store.mark_studied(conn, first["id"], True)
    conn.execute("UPDATE sections SET studied_at = '2099-01-02T10:00:00' WHERE id = ?", (first["id"],))
    assert (point().section["id"], point().page) == (second["id"], 2)
    # The lecture is finished: the next lecture that is not.
    progress_store.mark_studied(conn, second["id"], True)
    conn.execute("UPDATE sections SET studied_at = '2099-01-03T10:00:00' WHERE id = ?", (second["id"],))
    assert (point().row["id"], point().section["id"], point().started) == (second_id, other[0]["id"], True)
    # Everything studied: nothing to go on with.
    for section in other:
        progress_store.mark_studied(conn, section["id"], True)
    assert point() is None
    assert progress_store.continue_point(conn, []) is None


def test_continue_inside_one_document(lecture):
    conn, _, file_id, _ = lecture
    first, second = study_store.sections_of(conn, file_id)
    row = study_store.document(conn, file_id)
    assert progress_store.next_in_document(conn, row).section["id"] == first["id"]
    assert progress_store.next_in_document(conn, row, prefer=second["id"]).section["id"] == second["id"]
    progress_store.mark_studied(conn, second["id"], True)
    # The section you worked on last is studied and nothing comes after it: the first one left.
    assert progress_store.next_in_document(conn, row, prefer=second["id"]).section["id"] == first["id"]
    progress_store.mark_studied(conn, first["id"], True)
    assert progress_store.next_in_document(conn, row) is None
    # A PDF that is not analyzed yet goes on at its page.
    conn.execute("DELETE FROM sections WHERE file_id = ?", (file_id,))
    study_store.save_reading_page(conn, file_id, 2)
    bare = progress_store.next_in_document(conn, study_store.document(conn, file_id))
    assert bare.section is None and bare.page == 2


def test_the_state_of_a_document(lecture):
    conn, _, file_id, _ = lecture
    row = study_store.document(conn, file_id)
    found = date.fromisoformat(row["first_seen"][:10])
    state = progress_store.document_state
    assert state(row, 2, 2, 0, None, found) == "done"
    assert state(row, 1, 2, 0, None, found) == "started"
    assert state(row, 0, 2, 60, None, found) == "started"   # study time
    assert state(row, 0, 2, 0, 3, found) == "started"       # the reader went past page 1
    assert state(row, 0, 2, 0, 1, found) == "new"           # found today, nothing done
    assert state(row, 0, 2, 0, None, found + timedelta(days=progress_store.NEW_DAYS)) == ""
    # A file found on the subject's first day is not "new": a new subject would tag every row.
    assert state(row, 0, 2, 0, None, found, subject_since=row["first_seen"]) == ""
    first = study_store.sections_of(conn, file_id)[0]
    progress_store.add_time(conn, first["id"], 90, "hand")
    assert progress_store.document_seconds(conn, [file_id]) == {file_id: 90}
    assert progress_store.document_seconds(conn, []) == {}


# ----- the focus timer -----

def test_the_focus_timer_saves_every_minute(qapp, lecture):
    conn, _, file_id, _ = lecture
    section = study_store.sections_of(conn, file_id)[0]
    clock = Clock()
    timer = FocusTimer(conn, clock)
    timer.start(section["id"], section["title_fr"], "Analyse", 0)
    run(timer, clock, 10 * 60)
    timer.pause()
    clock.now += 30 * 60  # paused: does not count
    timer.resume()
    run(timer, clock, 10 * 60)
    assert timer.remaining() == 30 * 60
    timer.stop()  # stopped early: the 20 minutes are saved
    assert progress_store.section_progress(conn, [section["id"]])[section["id"]].seconds == 20 * 60
    timer.start(section["id"], section["title_fr"], "Analyse", 0)
    clock.now += 30
    timer.stop()  # less than a minute: not saved
    assert progress_store.section_progress(conn, [section["id"]])[section["id"]].seconds == 20 * 60


def test_the_focus_timer_blocks_and_breaks(qapp, lecture):
    conn, _, file_id, _ = lecture
    section = study_store.sections_of(conn, file_id)[0]
    clock = Clock()
    timer = FocusTimer(conn, clock)
    notes = []
    timer.notify.connect(lambda title, text: notes.append(title))
    timer.start(section["id"], section["title_fr"], "Analyse", 0)
    run(timer, clock, BLOCK_SECONDS)
    # The block is saved and a 10-minute break starts by itself.
    assert (timer.phase, timer.length(), notes) == ("break", 10 * 60, ["Block done"])
    run(timer, clock, 10 * 60)
    assert (timer.phase, notes[-1]) == ("waiting", "Break over")  # the next block waits for you
    timer.next_block()
    run(timer, clock, BLOCK_SECONDS)
    assert (timer.phase, timer.length()) == ("break", 30 * 60)  # after 2 blocks: 30 minutes
    assert progress_store.section_progress(conn, [section["id"]])[section["id"]].seconds == 2 * BLOCK_SECONDS


# ----- in the window -----

def test_the_lecture_page_shows_and_saves_your_progress(qapp, lecture, monkeypatch):
    conn, etudes, file_id, _ = lecture
    window = MainWindow(conn, etudes)
    first, second = study_store.sections_of(conn, file_id)
    window.show_document(file_id)
    page = window.lecture_page
    page.list.items[f"section:{first['id']}"].click()
    settle(page)
    assert {"Your progress", "No study time yet"} <= set(texts(page.detail_scroll))
    page.findChild(QPushButton, "mark_studied").click()
    settle(page)
    # Part D2: the section's circle in the list is done (the "✓" left the minutes).
    assert page.list.items[f"section:{first['id']}"].side_label.text() == "40 min"
    assert page.list.findChild(CheckMark, f"circle:{first['id']}").state == "done"
    assert "Studied" in texts(page.detail_scroll)
    window.progress.add_time(first["id"], 15)  # "+15 min"
    monkeypatch.setattr(progress_control, "ask_minutes", lambda parent: 5)
    window.progress.add_time(first["id"], 0)  # "Other…": 5 minutes
    settle(page)
    assert "20 min of ≈ 40 min" in texts(page.detail_scroll)
    page.findChild(QPushButton, "hard_button").setChecked(True)
    settle(page)
    assert page.findChild(QLabel, "hard_tag") is not None

    # The subject page: the lecture's progress, the hard part, the ring on the card.
    window.show_subject("Analyse")
    subject = window.subject_page
    assert "1 of 2 sections studied" in texts(subject.group_area)
    subject.findChild(QPushButton, "review_hard").click()   # N1: "Review hard parts" in the header
    settle(subject)
    assert subject.current_key == "hard" and "Les limites" in texts(subject.group_area)
    settle(window)  # the cards of before were rebuilt
    ring = window.findChild(ProgressRing, "studied_ring")
    assert ring.percent == 57


def test_a_hard_part_opens_its_section(qapp, lecture):
    conn, etudes, file_id, _ = lecture
    window = MainWindow(conn, etudes)
    second = study_store.sections_of(conn, file_id)[1]
    progress_store.set_hard(conn, second["id"], True)
    window.show_subject("Analyse")
    window.subject_page.section_opened.emit(file_id, second["id"], "")  # "Open"
    assert window.pages.currentWidget() is window.lecture_page
    assert window.lecture_page.current_key == f"section:{second['id']}"


def test_the_timer_window(qapp, lecture):
    conn, etudes, file_id, _ = lecture
    window = MainWindow(conn, etudes)
    row = study_store.document(conn, file_id)
    section = study_store.sections_of(conn, file_id)[0]
    window.progress.start_timer(row, section)
    timer_window = window.progress.timer_window
    assert timer_window.isVisible() and timer_window.time_label.text() == "50:00"
    assert timer_window.title_label.full_text == "Les limites"
    timer_window.close()  # closing it stops the timer
    assert window.progress.timer.phase == "idle"
