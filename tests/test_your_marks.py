"""Part 5l, your marks and the plan (P41, P42): each date in one part (by its number or its name, else your
choice), a part's minimum open until the part is complete, and a lecture whose exam is over planned after the
work of the coming dates."""
from datetime import date, timedelta

from PySide6.QtWidgets import QComboBox

from app import db, marks, planner
from app.ui.main_window import PAGE_MARKS
from tests.test_marks import add_part
from tests.test_marks_page import card_of, make_window
from tests.test_planner import add_date, add_document, add_subject, blocks_on, plan
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the windows are deleted after each test)

TODAY = date(2026, 11, 25)
SETTINGS = marks.make_settings()


def state(conn, subject: int, today: date = TODAY) -> marks.SubjectMarks:
    return marks.subject_marks(conn, subject, today, SETTINGS)


def slots(found: marks.SubjectMarks) -> dict[str, list[str]]:
    return {part.part.name: [slot.item.title for slot in part.slots] for part in found.parts}


def two_tests(conn) -> tuple[int, int]:
    """TE1 25 % and TE2 25 % (both tests) and an exam 50 %; the course gives TE 1 (past), Travail écrit 2 and a QCM
    (to come), and the exam. Returns (the subject, its lecture)."""
    subject = add_subject(conn, "Electronique")
    lecture = add_document(conn, subject, "C1.pdf", "planning", [])
    add_part(conn, subject, "TE1", 25, kind="test")
    add_part(conn, subject, "TE2", 25, kind="test")
    add_part(conn, subject, "Examen", 50, kind="examen")
    add_date(conn, lecture, "test", date(2026, 11, 10), "TE 1")
    add_date(conn, lecture, "test", date(2026, 12, 8), "Travail écrit 2")
    add_date(conn, lecture, "test", date(2026, 12, 1), "QCM A05")
    add_date(conn, lecture, "examen", date(2027, 1, 12), "Examen écrit")
    return subject, lecture


def test_each_date_goes_to_one_part():
    conn = db.connect(":memory:")
    subject, _ = two_tests(conn)
    found = state(conn, subject)
    assert slots(found) == {"TE1": ["TE 1"], "TE2": ["Travail écrit 2"], "Examen": ["Examen écrit"]}
    # "QCM A05" names neither (A05 is a week): you choose, and until then it counts in no part.
    assert [(each.item.title, [part.name for part in each.parts], each.past) for each in found.unsure] == [
        ("QCM A05", ["TE1", "TE2"], False)]
    # 5.0 in TE1: 3.6 on average in TE2 and the exam gives 4.0 (it said 3.8 when both parts took every test).
    te1 = found.parts[0]
    marks.grade_date(conn, subject, te1.part.id, te1.slots[0].item, 5.0, "")
    found = state(conn, subject)
    assert found.needed.grade == 3.6 and found.grade_count == 1
    assert [slot.mark is not None for part in found.parts for slot in part.slots] == [True, False, False]


def test_you_choose_the_part_of_an_unsure_date():
    conn = db.connect(":memory:")
    subject, _ = two_tests(conn)
    found = state(conn, subject)
    marks.choose_part(conn, subject, found.parts[1].part.id, found.unsure[0].item)
    found = state(conn, subject)
    assert found.unsure == [] and slots(found)["TE2"] == ["QCM A05", "Travail écrit 2"]
    # A new choice takes the place of the old one; a removed part takes its choices with it.
    marks.choose_part(conn, subject, found.parts[0].part.id, found.parts[1].slots[0].item)
    assert slots(state(conn, subject))["TE1"] == ["TE 1", "QCM A05"]
    assert conn.execute("SELECT COUNT(*) FROM mark_choices").fetchone()[0] == 1
    parts = [marks.PartInput(part.part.id, part.part.name, part.part.weight, None, part.part.dates_kind)
             for part in state(conn, subject).parts[1:]]
    marks.save_parts(conn, subject, parts, False, None, None)
    assert conn.execute("SELECT COUNT(*) FROM mark_choices").fetchone()[0] == 0


def test_the_part_a_title_names():
    def part(name: str) -> marks.Part:
        return marks.Part(len(name), name, 25, None, "test")

    tests = [part("TE1"), part("TE 2")]
    assert [getattr(marks.part_named(title, tests), "name", None) for title in
            ("TE 1", "Travail écrit 2", "TE1 - rattrapage", "Test n°2 (A04)", "QCM A05", "QCM", "TE")] == [
        "TE1", "TE 2", "TE1", "TE 2", None, None, None]
    exams = [part("Examen intermédiaire"), part("Examen final")]
    assert [getattr(marks.part_named(title, exams), "name", None) for title in
            ("Examen final de janvier", "Examens intermédiaires", "Examen")] == [
        "Examen final", "Examen intermédiaire", None]


def test_a_minimum_stays_open_until_the_part_is_complete():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    lecture = add_document(conn, subject, "C1.pdf", "planning", [])
    add_part(conn, subject, "Tests", 100, kind="test", minimum=4.0)
    add_date(conn, lecture, "test", date(2026, 11, 2), "Test 1")
    add_date(conn, lecture, "test", date(2026, 11, 16), "Test 2")
    part = state(conn, subject).parts[0]
    marks.grade_date(conn, subject, part.part.id, part.slots[0].item, 3.0, "")
    (condition,) = state(conn, subject).conditions
    assert condition.state == "open"   # it said "failed" after the first weak grade
    marks.grade_date(conn, subject, part.part.id, part.slots[1].item, 5.5, "")
    assert state(conn, subject).conditions[0].state == "met"   # 4.25, rounded 4.3


def test_an_unsure_date_waits_and_keeps_the_subject_open():
    conn = db.connect(":memory:")
    subject, _ = two_tests(conn)
    found = state(conn, subject, today=date(2026, 12, 2))   # the QCM is past now
    assert found.unsure[0].past and not found.complete
    waiting = len(found.waiting)
    assert marks.waiting_count(conn, date(2026, 12, 2), SETTINGS) == waiting + 1


def test_the_card_asks_the_part_of_an_unsure_date(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject, _ = two_tests(conn)
    window = make_window(conn, tmp_path)
    window.marks.today = lambda: TODAY
    window.show_page(PAGE_MARKS)
    found = state(conn, subject)
    box = card_of(window.marks_page, subject).findChild(QComboBox, f"part_choice:{found.unsure[0].item.key}")
    assert box.currentIndex() == -1 and [box.itemText(index) for index in range(box.count())] == ["TE1", "TE2"]
    box.activated.emit(1)
    assert state(conn, subject).unsure == [] and slots(state(conn, subject))["TE2"][0] == "QCM A05"
    window.close()


def test_a_lecture_whose_exam_is_over_does_not_go_before_the_coming_exams():
    conn = db.connect(":memory:")
    over = add_subject(conn, "Alpha")
    done = add_document(conn, over, "C1.pdf", "cours", [50, 50, 50], found=date(2026, 10, 5))
    add_date(conn, done, "examen", date(2026, 11, 13), "Examen")   # last Friday
    coming = add_subject(conn, "Beta")
    lecture = add_document(conn, coming, "C1.pdf", "cours", [50, 50, 50], found=date(2026, 10, 5))
    add_date(conn, lecture, "examen", date(2027, 1, 12), "Examen")
    work = {item.row["subject"]: item for item in planner.all_work(conn, planner.make_settings(), date(2026, 11, 16))}
    assert work["Alpha"].keep_up and work["Alpha"].after_exam and not work["Beta"].after_exam
    result = plan(conn)
    first = [block.work.row["subject"] for block in blocks_on(result, date(2026, 11, 16))]
    assert first and first[0] == "Beta"   # before: Alpha's late lecture came first, until time was tight
    assert any(block.work.row["subject"] == "Alpha" for block in result.blocks)   # still planned, after
    assert date(2026, 11, 16) + timedelta(days=1) in {block.day for block in result.blocks}
