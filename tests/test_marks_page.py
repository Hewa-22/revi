"""Checks for Stage 15's pages: the marks card (the grade of a date, "Not graded", a grade's chip,
"+ Grade", the parts window, "Use these"), the Marks page with the average of all subjects and the
sidebar's count, "Marks" on the subject page, and the needed grade in exam mode. A pretend day:
Monday 16 November 2026; the tests fill the windows themselves (MarksControl.ask)."""
from datetime import date

from PySide6.QtWidgets import QLabel, QLineEdit, QPushButton

from app import dates_store, db, marks
from app.i18n import t
from app.ui.main_window import PAGE_MARKS, MainWindow
from app.ui.marks_card import MarksCard
from app.ui.marks_dialogs import PartsDialog
from tests.test_marks import add_grade, add_part
from tests.test_planner import MONDAY, add_date, add_document, add_subject
from tests.test_today_page import MADE, texts, visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)


def make_window(conn, tmp_path) -> MainWindow:
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    window.marks.today = lambda: MONDAY
    window.refresh()
    return window


def web_subject(conn) -> dict:
    """Two QCMs that took place, an exam to come; QCM 40 % (tests), Examen 60 % (exams)."""
    subject = add_subject(conn, "Web")
    page = add_document(conn, subject, "infos.html", "planning", [])
    add_date(conn, page, "test", date(2026, 11, 2), "QCM 1")
    add_date(conn, page, "test", date(2026, 11, 9), "QCM 2")
    add_date(conn, page, "examen", date(2026, 12, 14), "Examen écrit")
    return {"subject": subject, "qcm": add_part(conn, subject, "QCM", 40, kind="test"),
            "exam": add_part(conn, subject, "Examen", 60, kind="examen")}


def item(conn, subject_id: int, title: str) -> dates_store.Item:
    return next(found for found in dates_store.deadline_items(conn, subject_id) if found.title == title)


def card_of(page, subject_id: int) -> MarksCard:
    return visible(page, MarksCard, f"marks:{subject_id}")[0]


def count_of(window: MainWindow) -> str:
    badge = window.sidebar.buttons[PAGE_MARKS].findChild(QLabel, "count")
    return badge.text() if badge is not None and not badge.isHidden() else ""


def test_grades_from_the_dates_and_the_grade_needed(qapp, tmp_path):
    conn = db.connect(":memory:")
    web = web_subject(conn)
    window = make_window(conn, tmp_path)
    assert count_of(window) == "2"          # QCM 1 and QCM 2 wait for their grade
    window.show_page(PAGE_MARKS)
    page = window.marks_page
    assert t("marks_eyebrow", count=2) in page.eyebrow.full_text
    one, two = (item(conn, web["subject"], title).key for title in ("QCM 1", "QCM 2"))
    card = card_of(page, web["subject"])
    card.findChild(QLineEdit, f"grade_field:{one}").setText("5")
    card.findChild(QPushButton, f"save_grade:{one}").click()
    assert count_of(window) == "1"
    # Not a grade: nothing is saved, the field says so.
    card = card_of(page, web["subject"])
    field = card.findChild(QLineEdit, f"grade_field:{two}")
    field.setText("7")
    card.findChild(QPushButton, f"save_grade:{two}").click()
    assert field.property("problem") == "true" and count_of(window) == "1"
    card.findChild(QPushButton, f"not_graded:{two}").click()
    assert count_of(window) == ""
    # QCM: 5.0; the exam still to come: 0.4 * 5.0 + 0.6 * x >= 3.95, x >= 3.25: 3.3 at the exam.
    card = card_of(page, web["subject"])
    needed = card.findChild(QLabel, "needed").text()
    assert "3.3" in needed and "Examen écrit" in needed
    assert card.findChild(QLabel, "average").text() == "5.0"
    assert visible(page, QLabel, "overall_average")[0].text() == "5.0"
    card.grab()   # the bars draw their mark at 4.0
    # Exam mode says it too.
    window.show_exam(item(conn, web["subject"], "Examen écrit"))
    assert window.exam_page.findChild(QLabel, "exam_needed").text() == t("exam_needed_here", target="4.0", grade="3.3")
    window.close()


def test_add_edit_and_delete_a_grade(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Electronique")
    add_part(conn, subject, "TP", 100)
    window = make_window(conn, tmp_path)
    window.show_page(PAGE_MARKS)

    def new_grade(dialog) -> bool:
        dialog.title_edit.setText("TP1")
        dialog.grade_edit.setText("tba")
        assert dialog.check() == ""
        return True

    window.marks.ask = new_grade
    card_of(window.marks_page, subject).findChild(QPushButton, "add_grade").click()
    (mark,) = window.marks.state(subject).parts[0].marks
    assert (mark.title, mark.grade, mark.level) == ("TP1", None, "TBA")
    card = card_of(window.marks_page, subject)
    assert card.findChild(QPushButton, f"mark:{mark.id}").text() == f"TP1 · {t('marks_level_value', level='TBA', grade='5.5')}"
    assert card.findChild(QLabel, "average").text() == "5.5"

    def change(dialog) -> bool:
        dialog.grade_edit.setText("4,5")
        dialog.weight_edit.setText("2")
        return True

    window.marks.ask = change
    card.findChild(QPushButton, f"mark:{mark.id}").click()
    (mark,) = window.marks.state(subject).parts[0].marks
    assert (mark.grade, mark.level, mark.weight) == (4.5, "", 2.0)

    def delete(dialog) -> bool:
        dialog._delete()
        return True

    # P42: a question first (no Undo for a grade); "Cancel" keeps it.
    asked = []
    window.marks.ask = delete
    window.marks.confirm_grade = lambda parent, title, value: asked.append((title, value)) or False
    card_of(window.marks_page, subject).findChild(QPushButton, f"mark:{mark.id}").click()
    assert asked == [("TP1", "4.5")] and window.marks.state(subject).grade_count == 1
    window.marks.confirm_grade = lambda parent, title, value: True
    card_of(window.marks_page, subject).findChild(QPushButton, f"mark:{mark.id}").click()
    assert window.marks.state(subject).grade_count == 0
    window.close()


def test_the_course_parts_and_the_parts_window(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Electronique")
    lecture = add_document(conn, subject, "C1.pdf", "cours", [])
    conn.executemany("INSERT INTO grading_rules (file_id, component, weight_percent) VALUES (?, ?, ?)",
                     [(lecture, "Examen écrit", 60), (lecture, "TP", 40)])
    window = make_window(conn, tmp_path)
    window.show_page(PAGE_MARKS)
    card_of(window.marks_page, subject).findChild(QPushButton, "use_proposal").click()
    state = window.marks.state(subject)
    assert [(part.part.name, part.part.weight, part.part.dates_kind) for part in state.parts] == [
        ("Examen écrit", 60, "examen"), ("TP", 40, "rendu")]
    tp = state.parts[1].part.id
    add_grade(conn, subject, tp, "TP1", 5.0)
    dialog = PartsDialog(conn, window.marks.state(subject))
    MADE.append(dialog)
    row = dialog.add_row()
    row.name_edit.setText("QCM")
    row._guess("QCM")
    assert row.kind_box.currentData() == "test"       # its kind of dates follows the name
    row.weight_edit.setText("10")
    assert dialog.check() == t("parts_total_wrong", total="110")
    dialog.rows[0].weight_edit.setText("50")
    row.minimum_edit.setText("7")
    assert dialog.check() == t("parts_grade_wrong")
    row.minimum_edit.setText("4")
    row.name_edit.setText("tp")
    assert dialog.check() == t("parts_name_twice")
    row.name_edit.setText("QCM")
    assert dialog.check() == ""
    dialog.remove_row(dialog.rows[1])                 # the TP part, with its grade
    assert dialog.removed_grades() == 1
    # Through the card: the question before deleting; "Cancel" keeps everything.
    asked = []

    def without_tp(window_dialog) -> bool:
        window_dialog.remove_row(window_dialog.rows[1])
        window_dialog.rows[0].weight_edit.setText("100")
        return True

    window.marks.ask = without_tp
    window.marks.confirm = lambda parent, count: asked.append(count) or False
    card_of(window.marks_page, subject).findChild(QPushButton, "edit_parts").click()
    assert asked == [1] and len(window.marks.state(subject).parts) == 2
    window.marks.confirm = lambda parent, count: True
    card_of(window.marks_page, subject).findChild(QPushButton, "edit_parts").click()
    state = window.marks.state(subject)
    assert [part.part.name for part in state.parts] == ["Examen écrit"] and state.grade_count == 0
    window.close()


def test_a_subjects_marks_are_on_the_marks_page_only(qapp, tmp_path):
    # N1 (stage 7, the user's answer): no marks on a subject's page; a card's name opens the subject's page, and a
    # mark's pop-up opens the Marks page at that subject's card.
    conn = db.connect(":memory:")
    web = web_subject(conn)
    marks.grade_date(conn, web["subject"], web["qcm"], item(conn, web["subject"], "QCM 1"), 4.5, "")
    window = make_window(conn, tmp_path)
    window.show_page(PAGE_MARKS)
    card_of(window.marks_page, web["subject"]).findChild(QPushButton, "subject_title").click()
    assert window.pages.currentIndex() == window.pages.indexOf(window.subject_page)
    assert not visible(window.subject_page, MarksCard)
    shown = []
    window.marks_page.show_subject = shown.append
    window._popup_marks(web["subject"])
    assert window.pages.currentWidget() is window.marks_page and shown == [web["subject"]]
    window.close()


def test_a_subject_without_parts(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Programming")
    window = make_window(conn, tmp_path)
    window.show_page(PAGE_MARKS)
    card = card_of(window.marks_page, subject)
    assert t("marks_empty_text") in texts(card)   # one line on the Marks page
    assert visible(window.marks_page, QLabel, "overall_average")[0].text() == "—"

    def one_part(dialog) -> bool:
        row = dialog.add_row()
        row.name_edit.setText("Projet")
        row.weight_edit.setText("100")
        dialog.goal_edit.setText("5")
        dialog.weight_edit.setText("4")
        return not dialog.check()

    window.marks.ask = one_part
    card.findChild(QPushButton, "set_up_parts").click()
    state = window.marks.state(subject)
    assert [part.part.name for part in state.parts] == ["Projet"] and (state.goal, state.weight) == (5.0, 4.0)
    window.close()
