"""Checks for part F3 of the fix round (PLAN.md point 18): starting in the middle of the year. What you
tick counts as studied (also the sections an analysis finds later), unticking takes back only that, the
window opens by itself once per subject that got many documents at once, and before an exam a lecture
studied before the app gets a short review."""
from datetime import date, datetime, timedelta

from PySide6.QtWidgets import QCheckBox, QPushButton

from app import already_studied, analysis, analysis_store, db, planner, progress_store, study_store
from app.ui.main_window import PAGE_SUBJECTS, MainWindow
from tests.test_planner import MONDAY, add_date, add_document, add_subject
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

NOW = datetime(2026, 11, 18, 20, 0)


def studied(conn, file_id: int) -> list[bool]:
    return [section["studied_at"] is not None for section in study_store.sections_of(conn, file_id)]


def test_what_you_tick_counts_as_studied_and_unticking_takes_back_only_that():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    lecture = add_document(conn, subject, "a01/cours.pdf", "cours", [30, 30])
    tp = add_document(conn, subject, "a01/tp1.pdf", "tp", [45])
    later = add_document(conn, subject, "a02/cours.pdf", "cours", [40, 20])
    add_document(conn, subject, "Examen 2024.pdf", "ancien_examen", [])     # old exams are not listed
    waiting = add_document(conn, subject, "notes.pdf", None, [])             # not analyzed yet
    progress_store.mark_studied(conn, study_store.sections_of(conn, later)[0]["id"], True)   # in the app
    documents = already_studied.documents(conn, "Analyse")
    assert [(document.id, document.group) for document in documents] == [
        (lecture, "A01"), (tp, "A01"), (later, "lectures"), (waiting, "waiting")]
    assert not any(document.in_app or document.before for document in documents)
    shown = [document.id for document in documents]
    already_studied.save(conn, {lecture, later, waiting}, shown, NOW)
    assert studied(conn, lecture) == [True, True] and studied(conn, later) == [True, True]
    assert studied(conn, tp) == [False]
    # An analysis finds the sections of the waiting file later: they are studied too.
    answer = analysis.Answer(sections=[analysis.Section(source=1, title_fr="Notes", est_minutes=20, difficulty=2,
                                                        keywords_en=[], keywords_fr=[])])
    analysis_store._merge_sections(conn, waiting, answer)
    assert studied(conn, waiting) == [True]
    # Unticking takes back only what was ticked: the section studied in the app stays studied.
    already_studied.save(conn, {waiting}, shown, NOW)
    assert studied(conn, lecture) == [False, False] and studied(conn, later) == [True, False]


def test_the_subjects_asked_by_itself_once():
    conn = db.connect(":memory:")
    today = date(2026, 11, 18)
    big, small, old = add_subject(conn, "Programming"), add_subject(conn, "Analyse"), add_subject(conn, "Web")
    for number in range(5):
        add_document(conn, big, f"cours{number}.pdf", "cours", [30], found=today)
        add_document(conn, old, f"cours{number}.pdf", "cours", [30], found=today - timedelta(days=5))
    for number in range(4):
        add_document(conn, small, f"cours{number}.pdf", "cours", [30], found=today)
    assert already_studied.subjects_to_ask(conn, today) == ["Programming"]
    already_studied.mark_asked(conn, ["Programming"], NOW)
    assert already_studied.subjects_to_ask(conn, today) == [] and already_studied.was_asked(conn, "Programming")


def test_a_lecture_studied_before_gets_a_short_review_before_its_exam():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    before = add_document(conn, subject, "C1.pdf", "cours", [60, 60])
    in_app = add_document(conn, subject, "C2.pdf", "cours", [40])
    add_date(conn, before, "examen", MONDAY + timedelta(days=10), "Examen")
    already_studied.save(conn, {before}, [before], NOW)
    progress_store.mark_studied(conn, study_store.sections_of(conn, in_app)[0]["id"], True)

    def works() -> list[tuple]:
        return [(work.kind, work.row["id"], round(work.minutes), work.first_day)
                for work in planner.all_work(conn, planner.make_settings(), MONDAY)]

    # A quarter of its 120 minutes, in the 10 revision days; nothing new to study, no review for C2.
    assert works() == [("review", before, 30, MONDAY)]
    section = study_store.sections_of(conn, before)[0]["id"]
    for minutes in (20, 15):
        conn.execute("INSERT INTO study_log (section_id, seconds, how, logged_at) VALUES (?, ?, 'timer', ?)",
                     (section, minutes * 60, f"{MONDAY.isoformat()}T18:00:00"))
        assert works() == ([("review", before, 10, MONDAY)] if minutes == 20 else [])


def test_the_window_by_itself_once_and_from_the_subject_page(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Programming")
    ids = [add_document(conn, subject, f"a0{number}/cours.pdf", "cours", [30], found=date.today())
           for number in range(1, 7)]
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    window.show()                      # offscreen in the tests: nothing on the screen
    window.show_page(PAGE_SUBJECTS)
    seen = []

    def answer(dialog) -> bool:
        boxes = {int(box.objectName().split(":")[1]): box for box in dialog.findChildren(QCheckBox)}
        seen.append(sorted(file_id for file_id, box in boxes.items() if box.isChecked()))
        dialog.findChild(QPushButton, f"up_to:{ids[1]}").click()    # "I am at A02"
        return True

    window.ask_already_studied = answer
    window.offer_already_studied()
    assert seen == [ids]               # never asked: everything older than today comes ticked
    assert [studied(conn, file_id) for file_id in ids] == [[True], [True]] + [[False]] * 4
    window.offer_already_studied()     # asked once: not by itself again
    assert len(seen) == 1
    window.show_subject("Programming")
    button = next(button for button in window.subject_page.findChildren(QPushButton, "already_studied")
                  if button.isVisibleTo(window.subject_page))
    window.ask_already_studied = lambda dialog: seen.append(
        sorted(int(box.objectName().split(":")[1]) for box in dialog.findChildren(QCheckBox) if box.isChecked())) or False
    button.click()
    assert seen[-1] == ids[:2]         # what you saved, not the dates again
    window.close()
