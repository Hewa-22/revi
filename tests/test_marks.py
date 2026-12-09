"""Checks for Stage 15's rules (app/marks.py), with results computed by hand in the comments."""
from datetime import date

import pytest

from app import db, marks
from tests.test_planner import MONDAY, add_date, add_document, add_subject

SETTINGS = marks.make_settings()


def add_part(conn, subject_id: int, name: str, weight: float, minimum: float | None = None, kind: str = "") -> int:
    count = conn.execute("SELECT COUNT(*) FROM mark_parts WHERE subject_id = ?", (subject_id,)).fetchone()[0]
    return conn.execute("INSERT INTO mark_parts (subject_id, name, weight, minimum, dates_kind, position) "
                        "VALUES (?, ?, ?, ?, ?, ?)", (subject_id, name, weight, minimum, kind or None, count)).lastrowid


def add_grade(conn, subject_id: int, part_id: int, title: str, grade: float | None, level: str = "",
              weight: float = 1.0) -> int:
    return marks.save_mark(conn, subject_id, None, part_id, title, grade, level, weight)


def state_of(conn, subject_id: int, today: date = MONDAY, settings=SETTINGS) -> marks.SubjectMarks:
    return marks.subject_marks(conn, subject_id, today, settings)


def item_of(conn, subject_id: int, title: str):
    from app import dates_store
    return next(item for item in dates_store.deadline_items(conn, subject_id) if item.title == title)


def test_rounding_reading_and_writing_grades():
    assert marks.round_grade(4.35, 0.1) == 4.4          # round() would give 4.3
    assert marks.round_grade(3.95, 0.1) == 4.0
    assert marks.round_grade(3.94, 0.1) == 3.9
    assert marks.round_grade(4.25, 0.5) == 4.5
    assert marks.round_grade(3.74, 0.5) == 3.5
    assert marks.round_grade(4.333, 0) == 4.33
    assert marks.round_up(3.25, 0.1) == 3.3
    assert marks.round_up(3.3, 0.1) == 3.3              # 3.3 / 0.1 is 32.999...: still 3.3
    assert marks.round_up(3.21, 0.5) == 3.5
    assert [marks.grade_text(value) for value in (5.0, 4.5, 4.25)] == ["5.0", "4.5", "4.25"]
    assert marks.parse_grade(" 5,5 ", SETTINGS) == (5.5, "")
    assert marks.parse_grade("tba", SETTINGS) == (None, "TBA")
    assert marks.parse_grade("A", SETTINGS) == (None, "A")
    for wrong in ("6.5", "0.9", "4.255", "", "five"):
        assert marks.parse_grade(wrong, SETTINGS) is None
    assert [marks.guess_kind(name) for name in ("Examen écrit", "QCM", "TP", "Travaux pratiques", "Séries",
                                                "Participation")] == ["examen", "test", "rendu", "rendu", "rendu", ""]


def test_the_grade_needed_at_the_exam():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Electronique")
    exam = add_part(conn, subject, "Examen écrit", 60)
    tp = add_part(conn, subject, "TP", 40)
    for title, grade in (("TP1", 5.5), ("TP2", 5.0), ("TP3", 4.5)):
        add_grade(conn, subject, tp, title, grade)
    state = state_of(conn, subject)
    # TP: (5.5 + 5.0 + 4.5) / 3 = 5.0; only the TP has grades, so the average so far is 5.0.
    assert state.average == 5.0 and not state.complete and state.passed is None
    # 0.4 * 5.0 + 0.6 * x >= 3.95 (rounded to the tenth, 3.95 is 4.0): x >= 3.25, so 3.3.
    assert (state.needed.grade, state.needed.state, state.needed.count, state.needed.part) == (3.3, "needed", 1,
                                                                                               "Examen écrit")
    conn.execute("UPDATE subjects SET mark_goal = 5.0 WHERE id = ?", (subject,))
    # For 5.0: 0.4 * 5.0 + 0.6 * x >= 4.95: x >= 4.917, so 5.0.
    assert state_of(conn, subject).goal_needed.grade == 5.0
    # 3.3 is enough: 0.4 * 5.0 + 0.6 * 3.3 = 3.98, rounded 4.0. 3.2 is not: 3.92, rounded 3.9.
    mark = add_grade(conn, subject, exam, "Examen", 3.2)
    state = state_of(conn, subject)
    assert state.complete and state.needed is None and state.average == 3.9 and state.passed is False
    marks.save_mark(conn, subject, mark, exam, "Examen", 3.3, "")
    state = state_of(conn, subject)
    assert state.average == 4.0 and state.passed is True
    assert round(state.exact, 2) == 3.98


def test_the_dates_of_a_part_wait_for_their_grade():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    page = add_document(conn, subject, "infos.html", "planning", [])
    add_date(conn, page, "test", date(2026, 11, 2), "QCM 1")
    add_date(conn, page, "test", date(2026, 11, 9), "QCM 2")
    add_date(conn, page, "test", date(2026, 11, 23), "QCM 3")
    add_date(conn, page, "examen", date(2026, 12, 14), "Examen écrit")
    qcm = add_part(conn, subject, "QCM", 30, kind="test")
    exam = add_part(conn, subject, "Examen", 70, kind="examen")
    marks.grade_date(conn, subject, qcm, item_of(conn, subject, "QCM 1"), 5.0, "")
    state = state_of(conn, subject)
    assert [slot.item.title for _part, slot in state.waiting] == ["QCM 2"]
    assert [slot.item.title for slot in state.parts[0].coming] == ["QCM 3"]
    # QCM: 5.0 known, 2 still missing (QCM 2 and 3); the exam: 1.
    # a = 0.3 * 5/3 = 0.5, b = 0.3 * 2/3 + 0.7 = 0.9: x >= (3.95 - 0.5) / 0.9 = 3.83, so 3.9.
    assert (state.needed.grade, state.needed.count) == (3.9, 3)
    # QCM 2 gives no grade: a = 0.3 * 5/2 = 0.75, b = 0.3 * 1/2 + 0.7 = 0.85: x >= 3.76, so 3.8.
    marks.grade_date(conn, subject, qcm, item_of(conn, subject, "QCM 2"), None, "")
    state = state_of(conn, subject)
    assert state.waiting == [] and state.needed.grade == 3.8 and state.needed.count == 2
    exam_item = item_of(conn, subject, "Examen écrit")
    assert marks.exam_needed(state, exam_item) is state.needed
    assert marks.exam_needed(state, item_of(conn, subject, "QCM 1")) is None   # already graded
    # The exam must reach 4.0 itself: its one grade needs 3.95, so 4.0, more than the 3.8 of the average.
    conn.execute("UPDATE mark_parts SET minimum = 4.0 WHERE id = ?", (exam,))
    state = state_of(conn, subject)
    assert (state.needed.grade, state.needed.minimum_of) == (4.0, "Examen")
    assert state.conditions[0].state == "open"
    # Only the exam is left: "at Examen écrit".
    marks.grade_date(conn, subject, qcm, item_of(conn, subject, "QCM 3"), 4.0, "")
    assert state_of(conn, subject).needed.slot.item.title == "Examen écrit"


def test_a_grade_stays_with_its_date_when_the_title_changes():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    page = add_document(conn, subject, "infos.html", "planning", [])
    add_date(conn, page, "test", date(2026, 11, 2), "QCM A05")
    part = add_part(conn, subject, "QCM", 100, kind="test")
    marks.grade_date(conn, subject, part, item_of(conn, subject, "QCM A05"), 4.5, "")
    conn.execute("UPDATE deadlines SET title_fr = 'QCM sur le cours A05'")
    state = state_of(conn, subject)
    assert state.waiting == [] and state.parts[0].slots[0].mark.grade == 4.5 and state.complete


def test_weights_inside_a_part_and_levels():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    tp = add_part(conn, subject, "TP", 100)
    add_grade(conn, subject, tp, "TP1", 4.0)
    add_grade(conn, subject, tp, "TP2", 5.5, weight=2)
    # (4.0 + 2 * 5.5) / 3 = 5.0
    assert state_of(conn, subject).average == 5.0
    add_grade(conn, subject, tp, "TP3", None, level="A")
    # (4.0 + 11.0 + 4.5) / 4 = 4.875, rounded 4.9
    assert state_of(conn, subject).average == 4.9
    settings = marks.make_settings({"marks": {"levels": {"A": 4.1}}})
    # (4.0 + 11.0 + 4.1) / 4 = 4.775, rounded 4.8
    assert state_of(conn, subject, settings=settings).average == 4.8


def test_the_conditions():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    page = add_document(conn, subject, "tp.html", "tp", [])
    add_date(conn, page, "rendu", date(2026, 11, 9), "Rendu TP1", done=True)
    add_date(conn, page, "rendu", date(2026, 11, 12), "Rendu TP2")
    add_date(conn, page, "rendu", date(2026, 11, 30), "Rendu TP3")
    exam = add_part(conn, subject, "Examen", 100, minimum=4.0)
    conn.execute("UPDATE subjects SET hand_ins_required = 1 WHERE id = ?", (subject,))
    minimum, hand_ins = state_of(conn, subject).conditions
    assert minimum.state == "open"
    assert hand_ins.state == "failed" and [item.title for item in hand_ins.missed] == ["Rendu TP2"]
    conn.execute("UPDATE deadlines SET done = 1 WHERE title_fr = 'Rendu TP2'")
    mark = add_grade(conn, subject, exam, "Examen", 3.5)
    state = state_of(conn, subject)
    assert [condition.state for condition in state.conditions] == ["failed", "met"] and state.passed is False
    marks.save_mark(conn, subject, mark, exam, "Examen", 4.0, "")
    assert state_of(conn, subject).passed is True


def test_the_course_proposes_its_parts():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Electronique")
    old = add_document(conn, subject, "plan.pdf", "planning", [], found=date(2026, 9, 1))
    new = add_document(conn, subject, "C1.pdf", "cours", [], found=date(2026, 9, 20))
    rules = [(old, "Examen", 50, None, None), (old, "TP", 50, None, None),
             (new, "Examen écrit", 60, 4.0, None), (new, "TP", 40, None, None),
             (new, "Présence", None, None, "Obligatoire aux labos")]
    conn.executemany("INSERT INTO grading_rules (file_id, component, weight_percent, minimum_grade, note) "
                     "VALUES (?, ?, ?, ?, ?)", rules)
    state = state_of(conn, subject)
    # The newest file whose weights make 100 %; the rule without a weight is a hint only.
    assert [(part.name, part.weight, part.minimum, part.dates_kind) for part in state.proposal] == [
        ("Examen écrit", 60, 4.0, "examen"), ("TP", 40, None, "rendu")]
    assert len(state.course_rules) == 5 and state.needed is None
    marks.use_proposal(conn, subject)
    marks.use_proposal(conn, subject)   # only while there are no parts
    state = state_of(conn, subject)
    assert [part.part.name for part in state.parts] == ["Examen écrit", "TP"] and state.proposal == []
    # Rules without weights (only "TP évalué" and levels) propose nothing.
    other = add_subject(conn, "Web")
    page = add_document(conn, other, "infos.html", "planning", [])
    conn.execute("INSERT INTO grading_rules (file_id, component, note) VALUES (?, 'Travaux pratiques', "
                 "'TBA = note entre 5 et 6')", (page,))
    assert state_of(conn, other).proposal == []


def test_saving_parts_and_the_average_of_all_subjects():
    conn = db.connect(":memory:")
    first = add_subject(conn, "Electronique")
    second = add_subject(conn, "Web")
    tp = add_part(conn, first, "TP", 100)
    add_grade(conn, first, tp, "TP1", 5.0)
    part = add_part(conn, second, "Examen", 100)
    add_grade(conn, second, part, "Examen", 4.0)
    marks.save_parts(conn, first, [marks.PartInput(tp, "TP", 100, None, "rendu")], False, None, 6)
    # (6 * 5.0 + 1 * 4.0) / 7 = 4.857
    average, count = marks.overall(marks.all_subjects(conn, MONDAY, SETTINGS))
    assert round(average, 3) == 4.857 and count == 2
    # A part left out is deleted with its grades.
    assert marks.graded_in(conn, [part]) == 1
    marks.save_parts(conn, second, [marks.PartInput(None, "Projet", 100, None, "")], True, 5.0, None)
    state = state_of(conn, second)
    assert [item.part.name for item in state.parts] == ["Projet"] and state.grade_count == 0
    assert state.goal == 5.0 and state.hand_ins_required
    assert conn.execute("SELECT COUNT(*) FROM marks WHERE subject_id = ?", (second,)).fetchone()[0] == 0


@pytest.mark.parametrize("group, expected", [
    ({}, (0.1, 4.0, {"TBA": 5.5, "A": 4.5, "NA": 3.5})),
    ({"rounding": 0.5, "pass_grade": 9, "levels": {"tba": "5.7", "x": 9}}, (0.5, 4.0, {"TBA": 5.7})),
    ({"rounding": 0.3, "levels": "no"}, (0.1, 4.0, {"TBA": 5.5, "A": 4.5, "NA": 3.5})),
])
def test_the_settings(group, expected):
    settings = marks.make_settings({"marks": group})
    assert (settings.rounding, settings.pass_grade, settings.levels) == expected
