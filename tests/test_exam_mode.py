"""Checks for Stage 12d, exam mode: the revision days before an exam or test (the lectures, then
their practice questions, the old exams in the last days), what an exam covers and your changes
to it, the exam page, and the three places it opens from. A pretend moment: Monday 16 November
2026, 18:00."""
from datetime import date, datetime, timedelta

from PySide6.QtWidgets import QCheckBox, QFrame, QPushButton

from app import dates_store, db, planner
from app.i18n import t
from app.ui.exam_page import ExamPage
from app.ui.main_window import PAGE_DEADLINES, PAGE_TODAY, MainWindow
from tests.test_planner import MONDAY, add_date, add_document, add_subject, course_with_weeks, plan
from tests.test_today_page import MADE, EVENING, texts, visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

EXAM_DAY = MONDAY + timedelta(days=10)   # Thursday 26 November


def add_questions(conn, file_id: int, count: int) -> None:
    for position in range(count):
        conn.execute(
            """INSERT INTO cards (file_id, pack_sha256, pack_made_at, provider, position, kind, question, answer, made_at)
               VALUES (?, 'pack', '2026-11-01', 'claude', ?, 'flashcard', 'Q', 'A', '2026-11-01')""",
            (file_id, position))


def exam_course(conn, exam_day: date = EXAM_DAY) -> dict:
    """A subject with a lecture (4 sections of 50 min, 12 questions), an old exam and its exam."""
    subject = add_subject(conn, "Analyse")
    lecture = add_document(conn, subject, "C1.pdf", "cours", [50] * 4)
    add_questions(conn, lecture, 12)
    old = add_document(conn, subject, "Examen 2024.pdf", "ancien_examen", [])
    correction = add_document(conn, subject, "Corrigé 2024.pdf", "corrige", [])
    add_date(conn, lecture, "examen", exam_day, "Examen écrit")
    return {"subject": subject, "lecture": lecture, "old": old, "correction": correction}


def kinds_by_day(result: planner.Plan) -> dict[date, set]:
    days: dict[date, set] = {}
    for block in result.blocks:
        for work, _, _ in block.pieces:
            days.setdefault(block.day, set()).add(work.kind)
    return days


def test_an_exam_in_10_days_gets_a_revision_plan():
    # The "Works when" of 12d.
    conn = db.connect(":memory:")
    files = exam_course(conn)
    result = plan(conn, days=10)
    days = kinds_by_day(result)
    study = [day for day, kinds in days.items() if "study" in kinds]
    practice = [day for day, kinds in days.items() if "practice" in kinds]
    old = [day for day, kinds in days.items() if "old_exam" in kinds]
    assert study and practice and old
    assert max(study + practice + old) < EXAM_DAY
    # The lectures first, then their questions; the old exams in the last 3 days.
    assert min(practice) >= min(study)
    assert all(EXAM_DAY - timedelta(days=3) <= day for day in old)
    practice_work = next(work for block in result.blocks for work, _, _ in block.pieces if work.kind == "practice")
    assert practice_work.row["id"] == files["lecture"] and practice_work.questions == 12
    assert result.late == []


def test_the_revision_days_start_10_days_before_the_exam():
    conn = db.connect(":memory:")
    exam_course(conn, exam_day=MONDAY + timedelta(days=20))
    result = plan(conn, days=20)
    days = kinds_by_day(result)
    start = MONDAY + timedelta(days=10)
    assert all(day >= start for day, kinds in days.items() if kinds & {"practice", "old_exam"})
    # A QCM gets 2 days and no old exams.
    conn2 = db.connect(":memory:")
    subject = add_subject(conn2, "Web")
    lecture = add_document(conn2, subject, "C1.pdf", "cours", [30])
    add_questions(conn2, lecture, 5)
    add_document(conn2, subject, "Examen 2024.pdf", "ancien_examen", [])
    add_date(conn2, lecture, "test", MONDAY + timedelta(days=6), "QCM")
    days = kinds_by_day(plan(conn2, days=7))
    assert all(day >= MONDAY + timedelta(days=4) for day, kinds in days.items() if "practice" in kinds)
    assert not any("old_exam" in kinds for kinds in days.values())


def test_what_an_exam_covers_can_be_changed_by_hand():
    conn = db.connect(":memory:")
    _, files = course_with_weeks(conn)
    add_date(conn, files["a01"], "examen", EXAM_DAY, "Examen écrit (semaines A01 à A02)")
    (item,) = [item for item in dates_store.deadline_items(conn) if item.kind == "examen"]

    def aimed() -> set[str]:
        return {work.row["rel_path"].split("/")[1] for work in planner.all_work(conn, planner.make_settings(), MONDAY)
                if work.kind == "study" and work.row["document_type"] == "cours" and work.exam is not None}

    assert aimed() == {"a01", "a02"}
    planner.set_covered(conn, item, files["a03"], True)
    planner.set_covered(conn, item, files["a01"], False)
    assert aimed() == {"a02", "a03"}
    lectures, covered = planner.exam_lectures(conn, item)
    assert len(lectures) == 3 and {row["id"] for row in covered} == {files["a02"], files["a03"]}
    planner.reset_covered(conn, item)
    assert aimed() == {"a01", "a02"}


def make_exam_page(conn) -> tuple[ExamPage, dates_store.Item]:
    page = ExamPage(conn, {"planner": {}})
    MADE.append(page)
    page.clock = lambda: EVENING
    (item,) = [item for item in dates_store.deadline_items(conn) if item.kind == "examen"]
    page.show_exam(item)
    return page, item


def test_the_exam_page(qapp):
    conn = db.connect(":memory:")
    files = exam_course(conn)
    page, item = make_exam_page(conn)
    assert page.hero.heading.text() == "Examen écrit"
    (covers,) = visible(page, QFrame, "covers")
    assert t("scope_all") in texts(covers)
    box = visible(page, QCheckBox, f"covers:{files['lecture']}")[0]
    assert box.isChecked()
    asked, opened = [], []
    page.continue_requested.connect(lambda *values: asked.append(values))
    page.document_requested.connect(opened.append)
    visible(page, QPushButton, f"continue:{files['lecture']}")[0].click()
    assert asked and asked[0][0] == files["lecture"]
    visible(page, QPushButton, f"open:{files['old']}")[0].click()
    visible(page, QPushButton, f"open:{files['correction']}")[0].click()
    assert opened == [files["old"], files["correction"]]
    (revision,) = visible(page, QFrame, "revision")
    assert visible(revision, QFrame) and t("revision_empty") not in texts(revision)
    # Taking the lecture out: saved, the plan has nothing left for the exam, "As its text says" appears.
    changed = []
    page.changed.connect(lambda: changed.append(True))
    visible(page, QCheckBox, f"covers:{files['lecture']}")[0].click()
    assert changed and conn.execute("SELECT covered FROM exam_scope").fetchone()[0] == 0
    assert t("scope_yours") in texts(visible(page, QFrame, "covers")[0])
    assert t("exam_all_studied") in texts(visible(page, QFrame, "left")[0])
    visible(page, QPushButton, "scope_reset")[0].click()
    assert conn.execute("SELECT COUNT(*) FROM exam_scope").fetchone()[0] == 0
    # The date is deleted: the page says so.
    conn.execute("DELETE FROM deadlines")
    page.refresh()
    assert t("exam_gone") in texts(page)


def test_exam_mode_opens_from_deadlines_and_from_today(qapp, tmp_path):
    conn = db.connect(":memory:")
    real_day = date.today() + timedelta(days=5)   # the Deadlines page uses the real day
    exam_course(conn, exam_day=real_day)
    window = MainWindow(conn, tmp_path)
    window.show_page(PAGE_DEADLINES)
    visible(window.deadlines_page, QPushButton, "revision_plan")[0].click()
    assert window.pages.currentWidget() is window.exam_page
    assert window.exam_page.item.title == "Examen écrit"
    window.exam_page.back_button.click()
    assert window.pages.currentWidget() is window.deadlines_page
    # Today, during the revision days: a card with the exam.
    window.today_page.clock = lambda: datetime.combine(date.today(), datetime.min.time()).replace(hour=18)
    window.show_page(PAGE_TODAY)
    (card,) = visible(window.today_page, QFrame, "exams")
    assert "Examen écrit" in texts(card)
    visible(card, QPushButton)[0].click()
    assert window.pages.currentWidget() is window.exam_page
    window.exam_page.back_button.click()
    assert window.pages.currentWidget() is window.today_page
    window.close()


def test_practice_and_old_exam_blocks_start_the_right_thing(qapp):
    from app.ui.today_page import TodayPage
    from tests.test_today_page import Practice, Progress

    conn = db.connect(":memory:")
    files = exam_course(conn)
    page = TodayPage(conn, Progress(), Practice())
    MADE.append(page)
    page.clock = lambda: EVENING
    page.refresh()
    practised, opened = [], []
    page.practice_requested.connect(lambda *values: practised.append(values))
    page.document_requested.connect(opened.append)
    result = plan(conn, days=10)
    for kind in ("practice", "old_exam"):
        block = next(block for block in result.blocks if block.pieces[0][0].kind == kind)
        page.start_block(block)
    assert practised == [(files["lecture"], 0)] and opened == [files["old"]]
