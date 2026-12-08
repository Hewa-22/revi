"""Checks for O13 (stage 8), the old exams: the folder "Anciens examens" and what it says about a file, an exam and its
correction, "Add old exams…", an old exam's dates kept out of this year's, its analysis by the AI against this year's
parts, what the old exams ask (counted for free), the plan's revision days, the exam page, and a similar exam on its
page (solutions, points, Hard parts, the timer, the PDF). All with the pretend AI (no real call)."""
from datetime import date, datetime
from pathlib import Path

import pymupdf
import pytest
from PySide6.QtWidgets import QFrame, QLabel, QLineEdit, QPushButton

from app import analysis, analysis_store, dates_store, db, exam_help, i18n, old_exams, planner, scanner, study_store
from app.ai.fake import FakeProvider
from app.ai.provider import BadAnswer
from app.ui import study_control
from app.ui.main_window import MainWindow
from app.ui.mock_exam_page import MockExamPage, clock_text, mock_html
from tests.test_exam_mode import EXAM_DAY, add_questions, make_exam_page
from tests.test_planner import MONDAY, add_date, add_document, add_subject, plan
from tests.test_study import Answers, wait_until
from tests.test_today_page import MADE, texts, visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)


def row_of(conn, file_id: int):
    return study_store.document(conn, file_id)


def analysis_of(exercises: list[tuple], year: str = "", minutes: int | None = None) -> exam_help.OldExamAnalysis:
    """An old exam's analysis as it is saved: (points, kind, [section ids]) per exercise."""
    return exam_help.OldExamAnalysis(exam_year=year, duration_minutes=minutes, exercises=[
        exam_help.ExamExercise(number=str(number), title_fr=f"Question {number}", points=points, kind=kind,
                               minutes=10, parts=parts)
        for number, (points, kind, parts) in enumerate(exercises, start=1)])


def sections(conn, file_id: int) -> list[int]:
    return [section["id"] for section in study_store.sections_of(conn, file_id)]


# ----- the folder, the year, the correction -----

def test_the_folder_says_what_a_file_is():
    assert old_exams.folder_type("Analyse/Anciens examens/2024/Examen.pdf") == "ancien_examen"
    assert old_exams.folder_type("Analyse/anciens examens/Examen 2024 - corrigé.pdf") == "corrige"
    assert old_exams.folder_type("Analyse/Anciens examens/2023/TCH_E1_SOL.pdf") == "corrige"
    assert old_exams.folder_type("Analyse/Cyberlearn/Examen 2024.pdf") is None
    # "sol" and "solution" only as words of their own.
    assert not old_exams.is_correction("Analyse/Anciens examens/Résolution de circuits.pdf")
    assert not old_exams.is_correction("Analyse/Anciens examens/Consolidation.pdf")
    assert old_exams.is_correction("Analyse/x/Solutions 2023.pdf")
    assert old_exams.year_of("Analyse/Anciens examens/2023-24/Examen.pdf") == "2023-24"
    assert old_exams.year_of("Analyse/Anciens examens/Janvier 2024/Examen.pdf") == "Janvier 2024"
    assert old_exams.year_of("Analyse/Anciens examens/Examen_janvier_2022.pdf") == "2022"
    assert old_exams.year_of("Analyse/Cyberlearn/Semaine A13/Evaluation - Sample.pdf") == ""
    # Never a week of the subject page; always its "Exams" (also before an analysis).
    assert study_store.unit_folder("Analyse/Anciens examens/2024/Examen.pdf") == ""
    row = {"rel_path": "Analyse/Anciens examens/2024/Examen.pdf", "document_type": None}
    assert study_store.group_of(row) == "exams"
    assert study_store.group_of({**row, "document_type": "corrige"}) == "exams"


def test_an_old_exam_and_its_correction_are_paired():
    def row(file_id: int, rel_path: str, kind: str = "") -> dict:
        return {"id": file_id, "rel_path": rel_path, "document_type": kind}

    exams = [row(1, "A/Anciens examens/2024/Examen 2024.pdf"), row(2, "A/Anciens examens/2024/Examen bis.pdf"),
             row(3, "A/Anciens examens/2023/Examen.pdf"), row(4, "A/Cyberlearn/S13/Examen 2022.pdf", "ancien_examen")]
    corrections = [row(10, "A/Anciens examens/2024/Examen bis - corrigé.pdf"),
                   row(11, "A/Anciens examens/2023/Solutions.pdf"),
                   row(12, "A/Cyberlearn/S2/Corrigé série 2.pdf", "corrige"),
                   row(13, "A/Cyberlearn/S13/Examen 2022 SOL.pdf", "corrige")]
    paired = old_exams.pair(exams, corrections)
    # By its name in the same folder; else the only exam and the only correction of a folder; never across folders.
    assert {exam: correction["id"] for exam, correction in paired.items()} == {2: 10, 3: 11, 4: 13}


def make_pdf(path: Path, lines: list[str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    document = pymupdf.open()
    page = document.new_page()
    for number, line in enumerate(lines):
        page.insert_text((72, 72 + 18 * number), line, fontsize=11)
    document.save(path)
    document.close()
    return path


def test_adding_old_exams_copies_them_into_their_years_folder(tmp_path):
    outside = tmp_path / "Downloads"
    exam = make_pdf(outside / "Examen janvier 2024.pdf", ["Question 1"])
    correction = make_pdf(outside / "corr.pdf", ["Solution"])
    with_solutions = make_pdf(outside / "Examen 2023 avec solutions.pdf", ["Question 1"])
    etudes = tmp_path / "Etudes"
    (etudes / "Analyse").mkdir(parents=True)
    made = old_exams.add_files(etudes, "Analyse", [old_exams.NewOldExam(exam, "2024", correction),
                                                   old_exams.NewOldExam(exam, "2024"),
                                                   old_exams.NewOldExam(with_solutions, "2023/24 ?"),
                                                   old_exams.NewOldExam(exam, "")])
    assert made == ["Analyse/Anciens examens/2024/Examen janvier 2024.pdf",
                    "Analyse/Anciens examens/2024/Examen janvier 2024 - corrigé.pdf",
                    "Analyse/Anciens examens/2024/Examen janvier 2024 (2).pdf",
                    "Analyse/Anciens examens/2023 24/Examen 2023 avec.pdf",
                    "Analyse/Anciens examens/Examen janvier 2024.pdf"]
    assert exam.exists() and (etudes / made[1]).read_bytes() == correction.read_bytes()   # the originals stay
    assert [old_exams.folder_type(path) for path in made] == ["ancien_examen", "corrige", "ancien_examen",
                                                              "ancien_examen", "ancien_examen"]


def test_an_old_exams_dates_are_never_this_years():
    """A date in an old exam is a past year's (and one without its year would even become this year's): the analysis
    of an old exam keeps its parts, never its dates, work or grading; in "Anciens examens" the folder says its type."""
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    in_folder = add_document(conn, subject, "Anciens examens/2024/Examen.pdf", "", [])
    elsewhere = add_document(conn, subject, "Cyberlearn/Examen 2022.pdf", "", [])
    lecture = add_document(conn, subject, "C1.pdf", "", [])
    for file_id, kind in ((in_folder, "serie"), (elsewhere, "ancien_examen"), (lecture, "cours")):
        answer = analysis.check_answer({
            "documents": [{"source": 1, "document_type": kind, "display_title_fr": "X"}],
            "sections": [{"source": 1, "title_fr": "Partie", "est_minutes": 30, "difficulty": 2, "keywords_en": [],
                          "keywords_fr": []}],
            "deadlines": [{"source": 1, "title_fr": "Examen", "kind": "examen", "date": "2027-01-20",
                           "source_quote": "Examen du 20 janvier", "confidence": "medium"}],
            "grading_rules": [{"source": 1, "component": "Examen", "weight_percent": 100}],
            "activities": [], "announced": []})
        with conn:
            analysis_store.apply_answer(conn, file_id, answer)
    types = dict(conn.execute("SELECT id, document_type FROM files"))
    assert types == {in_folder: "ancien_examen", elsewhere: "ancien_examen", lecture: "cours"}
    dated = {row[0] for row in conn.execute("SELECT file_id FROM deadlines")}
    graded = {row[0] for row in conn.execute("SELECT file_id FROM grading_rules")}
    assert dated == graded == {lecture}
    assert len(sections(conn, in_folder)) == 1


# ----- the analysis by the AI -----

def test_an_old_exams_request_and_its_answer():
    parts = [exam_help.Part(1, 101, 7, "Cours 1", "Les limites"), exam_help.Part(2, 102, 7, "Cours 1", "La suite")]
    text = exam_help.old_exam_text("Analyse", "Examen", "2024", parts, "Question 1 …", "Corrigé …", 150_000)
    assert "1. [Cours 1] Les limites" in text and "=== The old exam ===\nQuestion 1" in text
    assert text.endswith("=== Its correction ===\nCorrigé …")
    # The correction is cut first when the call is too long.
    short = exam_help.old_exam_text("Analyse", "Examen", "", parts, "§" * 3_000, "¤" * 3_000, 4_000)
    assert len(short) <= 4_000 and short.count("§") == 3_000 and 0 < short.count("¤") < 3_000
    found = exam_help.check_old_exam({"exam_year": " 2024 ", "duration_minutes": 0, "total_points": 40, "exercises": [
        {"number": "1", "title_fr": "Limites", "points": 10, "kind": "calculation", "minutes": 20, "parts": [2, 9, 2]},
        {"number": "2", "title_fr": " ", "points": 5, "kind": "theory", "minutes": 5, "parts": [1]},
        {"number": "3", "title_fr": "Hors cours", "points": -1, "kind": "other", "minutes": 5, "parts": []}]},
        {1: 101, 2: 102})
    assert [exercise.parts for exercise in found.exercises] == [[102], []]   # numbers -> section ids, once each
    assert found.exercises[1].points is None and found.duration_minutes is None and found.exam_year == "2024"
    assert found.points == 40 and found.weights() == [10.0, 0.0]
    with pytest.raises(BadAnswer):
        exam_help.check_old_exam({"exam_year": "", "duration_minutes": None, "total_points": None, "exercises": []},
                                 {})
    schema = exam_help.old_exam_schema()
    assert set(schema["required"]) == {"exam_year", "duration_minutes", "total_points", "exercises"}


@pytest.fixture
def course(tmp_path, monkeypatch):
    """Analyse on disk: two lectures (2 parts each) and, in "Anciens examens/2024", an old exam with 3 questions and
    its correction; all analyzed, as a search and the analysis leave them. An exam covers both lectures."""
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    etudes = tmp_path / "Etudes"
    subject = etudes / "Analyse"
    for name in ("C1", "C2"):
        make_pdf(subject / f"{name}.pdf", [f"{name} : la matière"] * 5)
    make_pdf(subject / "Anciens examens" / "2024" / "Examen 2024.pdf",
             ["Question 1 : calculer", "Question 2 : expliquer", "Question 3 : coder"])
    make_pdf(subject / "Anciens examens" / "2024" / "Examen 2024 - corrigé.pdf",
             ["Solution 1 : la tension vaut U = R · I"] * 4)   # enough text: not a scan
    conn = db.connect(":memory:")
    scanner.scan(conn, etudes)
    ids = {}
    for row in analysis_store.file_rows(conn):
        name = Path(row["rel_path"]).stem
        kind = "cours" if name in ("C1", "C2") else "ancien_examen"
        answer = analysis.check_answer({
            "documents": [{"source": 1, "document_type": kind, "display_title_fr": f"Cours {name[-1]}"
                           if kind == "cours" else name}],
            "sections": [{"source": 1, "title_fr": f"{name} partie {number}", "est_minutes": 30, "difficulty": 2,
                          "keywords_en": [], "keywords_fr": []} for number in (1, 2)] if kind == "cours" else [],
            "deadlines": [], "grading_rules": [], "activities": []})
        analysis_store.save_answer(conn, analysis_store.to_analyze(row), answer, FakeProvider(), "fake")
        ids[name] = row["id"]
    add_date(conn, ids["C1"], "examen", EXAM_DAY, "Examen écrit")
    with conn:   # measured, as a search does; found before the exam's day (it covers every lecture found before it)
        conn.execute("UPDATE files SET text_chars = 200, text_hash = sha256, first_seen = '2026-11-10T08:00:00'")
    return conn, etudes, ids


def exam_item(conn) -> dates_store.Item:
    return next(item for item in dates_store.deadline_items(conn) if item.kind == "examen")


def test_the_old_exams_of_a_subject(course):
    conn, _etudes, ids = course
    (exam,), rest = old_exams.old_exams_of(conn, "Analyse")
    assert exam.id == ids["Examen 2024"] and exam.year == "2024" and rest == []
    assert exam.correction["id"] == ids["Examen 2024 - corrigé"] and exam.analysis is None
    # The subject page lists both in "Exams".
    groups = study_store.page_groups(study_store.documents(conn, "Analyse"))
    assert [group.kind for group in groups] == ["lectures", "exams"]


def test_old_exams_are_analyzed_against_this_years_parts(qapp, course, monkeypatch):
    conn, etudes, ids = course
    answers = Answers(monkeypatch, yes=True)
    provider = FakeProvider()
    window = MainWindow(conn, etudes, provider=provider)
    MADE.append(window)
    exams, _rest = old_exams.old_exams_of(conn, "Analyse")
    window.study.analyze_old_exams("Analyse", exams)
    assert answers.asked == [i18n.t("ask_old_exams_title")]
    wait_until(qapp, lambda: not window.study.analyzing_old_exams())
    (exam,), _rest = old_exams.old_exams_of(conn, "Analyse", "fake")
    assert [exercise.number for exercise in exam.analysis.exercises] == ["1", "2", "3"]
    # The pretend AI says every question needs the first part of the list: C1's first part.
    assert {tuple(exercise.parts) for exercise in exam.analysis.exercises} == {(sections(conn, ids["C1"])[0],)}
    assert not exam.changed
    sent = provider.calls[-1]
    assert "1. [Cours 1] C1 partie 1" in sent and "4. [Cours 2] C2 partie 2" in sent
    assert "Question 3" in sent.partition("=== Its correction ===")[0]
    assert "Solution 1" in sent.partition("=== Its correction ===")[2]
    assert provider.purposes[-1] == "exam"   # R3: the old exams' model and effort (max by default)
    assert conn.execute("SELECT detail FROM ai_calls ORDER BY id DESC").fetchone()[0] == "study old_exam"
    # With the real AI the pretend AI's analysis does not count.
    assert old_exams.old_exams_of(conn, "Analyse", "claude")[0][0].analysis is None


def test_what_the_old_exams_ask(course):
    conn, _etudes, ids = course
    c1, c2 = sections(conn, ids["C1"]), sections(conn, ids["C2"])
    other = add_document(conn, 1, "Anciens examens/2023/Examen.pdf", "ancien_examen", [])
    old_exams.save_analysis(conn, ids["Examen 2024"], row_of(conn, ids["Examen 2024"])["sha256"], "", "fake", "",
                            analysis_of([(30, "calculation", [c1[0]]), (10, "theory", [c2[0], c1[1]])], minutes=120))
    old_exams.save_analysis(conn, other, row_of(conn, other)["sha256"], "", "fake", "",
                            analysis_of([(None, "code", [c1[1]]), (None, "qcm", [])]))
    exams, _rest = old_exams.old_exams_of(conn, "Analyse")
    assert [exam.year for exam in exams] == ["2024", "2023"]        # the newest first
    assert exams[0].changed                                         # its correction was not sent with it
    lectures = [row_of(conn, ids["C1"]), row_of(conn, ids["C2"])]
    found = old_exams.compare(conn, exams, lectures)
    assert [(form.exercises, form.points, form.minutes) for form in found.forms] == [(2, 40, 120), (2, None, 20)]
    assert found.forms[0].kinds == {"calculation": 0.75, "theory": 0.25}
    # 2024: C1 30 + 5, C2 5 (of 40); 2023 (no points: by minutes): C1 one of two exercises, the other in no part.
    assert [(asked.row["id"], round(asked.share, 3), asked.exams) for asked in found.asked] == \
        [(ids["C1"], round((35 / 40 + 0.5) / (35 / 40 + 0.5 + 5 / 40), 3), 2), (ids["C2"], round(
            (5 / 40) / (35 / 40 + 0.5 + 5 / 40), 3), 1)]
    assert [asked.row["id"] for asked in found.every_time] == [ids["C1"]]
    assert found.never == [] and found.outside == 1
    # Only C2 covered: C1 is not among the exam's lectures.
    assert [asked.row["id"] for asked in old_exams.compare(conn, exams, [lectures[1]]).asked] == [ids["C2"]]


def test_the_plan_practises_the_lectures_asked_most_first(course):
    conn, _etudes, ids = course
    add_questions(conn, ids["C1"], 20)
    add_questions(conn, ids["C2"], 5)
    with conn:
        conn.execute("UPDATE sections SET studied_at = '2026-11-10T08:00:00'")

    def practice_order() -> list[int]:
        result = plan(conn, days=10)
        found = []
        for block in result.blocks:
            for work, _piece, _minutes in block.pieces:
                if work.kind == "practice" and work.row["id"] not in found:
                    found.append(work.row["id"])
        return found

    # Without old exams: the lecture with more questions first (its work left ÷ time left).
    assert practice_order() == [ids["C1"], ids["C2"]]
    old_exams.save_analysis(conn, ids["Examen 2024"], row_of(conn, ids["Examen 2024"])["sha256"], "", "fake", "",
                            analysis_of([(30, "calculation", [sections(conn, ids["C2"])[0]]),
                                         (10, "theory", [sections(conn, ids["C1"])[0]])], minutes=150))
    # The old exams ask C2 most: its practice comes first.
    assert practice_order() == [ids["C2"], ids["C1"]]
    # The old exam takes the length it says in the plan.
    works = planner.all_work(conn, planner.make_settings(), MONDAY)
    (old,) = [work for work in works if work.kind == "old_exam"]
    assert round(old.minutes) == 150


# ----- the exam page and a similar exam -----

def test_the_exam_page_shows_the_old_exams(qapp, course):
    conn, _etudes, ids = course
    page, _item = make_exam_page(conn)
    (old,) = visible(page, QFrame, "old")
    assert "2024" in texts(old) and i18n.t("old_exam_not_analyzed") in texts(old)
    assert visible(page, QPushButton, f"open:{ids['Examen 2024 - corrigé']}")      # its correction
    assert not visible(page, QPushButton, "analyze_old_exams")                       # no AI here: no button
    assert not visible(page, QFrame, "compare")
    (mocks,) = visible(page, QFrame, "mocks")
    assert i18n.t("mock_needs_analysis") in texts(mocks)
    asked = []
    page.add_old_requested.connect(asked.append)
    visible(page, QPushButton, "add_old_exams")[0].click()
    assert asked == ["Analyse"]


def test_analyze_and_make_a_similar_exam_from_the_exam_page(qapp, course, monkeypatch):
    conn, etudes, ids = course
    Answers(monkeypatch, yes=True)
    provider = FakeProvider()
    window = MainWindow(conn, etudes, provider=provider)
    MADE.append(window)
    window.exam_page.clock = lambda: datetime_at(MONDAY)
    window.show_exam(exam_item(conn))
    page = window.exam_page
    visible(page, QPushButton, "analyze_old_exams")[0].click()
    wait_until(qapp, lambda: not window.study.analyzing_old_exams())
    page.refresh()
    (compare,) = visible(page, QFrame, "compare")
    assert any(text.startswith("2024") for text in texts(compare))
    visible(page, QPushButton, "make_mock")[0].click()
    item = exam_item(conn)
    wait_until(qapp, lambda: not window.study.making_mock(item))
    page.refresh()
    (mock,) = old_exams.mocks_of(conn, planner.exam_key(item))
    sent = provider.calls[-1]
    assert "=== The old exams' form (as analyzed) ===" in sent and "=== Lecture: Cours 1 ===" in sent
    assert "=== A model: the old exam Examen 2024 (2024) ===" in sent and provider.purposes[-1] == "exam"   # R3
    assert [exercise.parts for exercise in mock.exam.exercises] == [[sections(conn, ids["C1"])[0]]] * 2
    visible(page, QPushButton, f"mock:{mock.id}")[0].click()
    assert window.pages.currentWidget() is window.mock_page
    window.mock_page.back_button.click()
    assert window.pages.currentWidget() is window.exam_page
    window.close()


def test_a_big_similar_exam_warns_first(qapp, course, monkeypatch):
    conn, etudes, ids = course
    seen = []
    monkeypatch.setattr(study_control, "ask_first", lambda parent, title, text, details, yes, no:
                        seen.append((details, yes)) or False)
    monkeypatch.setattr(study_control, "BIG_COST", 1)
    window = MainWindow(conn, etudes, provider=FakeProvider())
    MADE.append(window)
    old_exams.save_analysis(conn, ids["Examen 2024"], row_of(conn, ids["Examen 2024"])["sha256"], "", "fake", "",
                            analysis_of([(10, "calculation", [])]))
    exams, _rest = old_exams.old_exams_of(conn, "Analyse")
    window.study.make_mock_exam(exam_item(conn), exams, [row_of(conn, ids["C1"])])
    ((details, _yes),) = seen
    assert details.startswith(i18n.t("big_cost_text", tokens="", provider="")[:12])
    assert not window.study.running   # "Cancel": nothing sent


def datetime_at(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time()).replace(hour=18)


@pytest.fixture
def mock_page(qapp, course):
    conn, _etudes, ids = course
    c1 = sections(conn, ids["C1"])
    exam = exam_help.check_mock({"title_fr": "Examen blanc", "duration_minutes": 90, "total_points": 0, "exercises": [
        {"number": "1", "points": 10, "kind": "calculation", "parts": [1], "statement_fr": "Calculer U<sub>1</sub>.",
         "statement_translated": "Compute U1.", "solution_fr": "1. U = R·I", "answer_fr": "6 V",
         "check_fr": "6 ÷ 2 = 3", "sure": True},
        {"number": "2", "points": 6, "kind": "theory", "parts": [2], "statement_fr": "Expliquer.",
         "solution_fr": "Parce que.", "answer_fr": "-", "check_fr": "-", "sure": False}]}, {1: c1[0], 2: c1[1]})
    mock_id = old_exams.save_mock(conn, planner.exam_key(exam_item(conn)), exam, "fake", "")
    page = MockExamPage(conn)
    MADE.append(page)
    page.show_mock(mock_id, "Examen écrit", "Analyse", 0)
    return page, conn, mock_id, c1


def test_a_similar_exam_shows_its_solutions_one_by_one(mock_page):
    page, _conn, _mock_id, _c1 = mock_page
    assert page.hero.heading.text() == "Examen blanc" and page.mock.exam.total_points == 16
    assert not visible(page, QLabel, "solution_text:1") and not visible(page, QLineEdit, "points:1")
    visible(page, QPushButton, "translation:1")[0].click()
    assert "Compute U1." in visible(page, QLabel, "translated:1")[0].text()
    assert not visible(page, QPushButton, "translation:2")      # no translation: no button
    visible(page, QPushButton, "solution:2")[0].click()
    assert visible(page, QLabel, "not_sure:2") and visible(page, QLabel, "solution_text:2")
    assert not visible(page, QLabel, "solution_text:1")          # only the one you opened


def test_your_points_on_a_similar_exam_mark_the_hard_parts(qapp, course, mock_page, monkeypatch):
    page, conn, mock_id, c1 = mock_page
    etudes = course[1]
    asked = []
    page.hard_requested.connect(asked.append)
    visible(page, QPushButton, "solution:1")[0].click()
    field = visible(page, QLineEdit, "points:1")[0]
    field.setText("4,5")
    field.editingFinished.emit()
    assert old_exams.mock_exam(conn, mock_id).points == {"1": 4.5}
    assert asked == [[c1[0]]]                         # under half of 10: its part is Hard
    field = visible(page, QLineEdit, "points:1")[0]
    field.setText("25")
    field.editingFinished.emit()
    assert old_exams.mock_exam(conn, mock_id).points == {"1": 10.0}   # never more than its points
    assert visible(page, QLabel, "mock_score")[0].text() == i18n.t("mock_result", points="10", total="10")
    # The main window marks them, and says it once.
    window = MainWindow(conn, etudes, provider=FakeProvider())
    MADE.append(window)
    said = []
    monkeypatch.setattr(window, "show_done", said.append)
    window._mock_hard([c1[0], c1[1]])
    window._mock_hard([c1[0]])
    assert said == [i18n.t("mock_hard_marked", count=2)]
    assert {row[0] for row in conn.execute("SELECT id FROM sections WHERE hard = 1")} == {c1[0], c1[1]}


def test_the_ais_code_wraps_and_stays_left_to_right(qapp):
    """The batch of stage 8: a Markdown label with a long line of code was 2,520 px wide (the window too), and in
    Arabic the code sat on the right."""
    from app.ui.mock_exam_page import markdown_html

    shown = markdown_html("Soit :\n\n```c\n" + "printf(\"%d\", a); " * 20 + "\n```")
    assert '<pre dir="ltr" align="left"' in shown and "white-space:pre-wrap" in shown
    block = QLabel(shown)
    MADE.append(block)
    block.setWordWrap(True)
    assert block.minimumSizeHint().width() < 400


def test_a_similar_exams_timer_and_pdf(mock_page, tmp_path):
    page, _conn, _mock_id, _c1 = mock_page
    now = [1000.0]
    page.clock = lambda: now[0]
    said = []
    page.done.connect(said.append)
    page.timer_button.click()
    assert page.time_label.text() == i18n.t("mock_time_left", time="1:30:00")
    now[0] += 30 * 60 + 5
    page._tick()
    assert page.time_label.text() == i18n.t("mock_time_left", time="59:55")
    now[0] += 60 * 60
    page._tick()
    assert page.time_label.text() == i18n.t("mock_time_up") and said == [i18n.t("mock_time_up")]
    assert page.ends_at is None and clock_text(3725) == "1:02:05"
    # "Save as PDF": the exercises, then the solutions on a new page.
    page.pick_file = lambda suggested: tmp_path / "Examen blanc.pdf"
    page.save_pdf()
    assert (tmp_path / "Examen blanc.pdf").read_bytes().startswith(b"%PDF")
    assert said[-1] == i18n.t("mock_pdf_saved", name="Examen blanc.pdf")
    page_html = mock_html(page.mock, "Analyse", "Examen écrit")
    assert page_html.index("Calculer") < page_html.index("page-break-before") < page_html.index("R·I")


# ----- "Add old exams…" -----

def test_add_old_exams_from_a_subjects_page(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    etudes = tmp_path / "Etudes"
    make_pdf(etudes / "Analyse" / "C1.pdf", ["Cours"])
    exam = make_pdf(tmp_path / "Downloads" / "Examen 2025.pdf", ["Question 1"])
    correction = make_pdf(tmp_path / "Downloads" / "corr 2025.pdf", ["Solution"])
    conn = db.connect(":memory:")
    scanner.scan(conn, etudes)
    window = MainWindow(conn, etudes, provider=FakeProvider())
    MADE.append(window)
    window.show_subject("Analyse")
    assert window.pages.currentWidget() is window.subject_page
    # The "Exams" card is there with no old exam (the page opens on its files to analyze): "Add old exams…" is in it.
    assert window.subject_page.current_key == "waiting" and "exams" in window.subject_page.week_cards
    window.subject_page.choose("exams")
    picked = []
    window.pick_old_exams = lambda: [exam]

    def answer(dialog) -> bool:
        picked.append([item["path"] for item in dialog.items])
        assert dialog.items[0]["year"].text() == "2025"          # guessed from its name
        dialog.pick = lambda start="": [correction]
        visible(dialog, QPushButton, "old_exam_correction:1")[0].click()
        return True

    window.ask_old_exams = answer
    scans = []
    window.scan_requested.connect(lambda: scans.append(scanner.scan(conn, etudes)))
    visible(window.subject_page, QPushButton, "add_old_exams")[0].click()
    assert picked == [[exam]] and len(scans) == 1
    folder = etudes / "Analyse" / "Anciens examens" / "2025"
    assert sorted(path.name for path in folder.iterdir()) == ["Examen 2025 - corrigé.pdf", "Examen 2025.pdf"]
    (found,), _rest = old_exams.old_exams_of(conn, "Analyse")
    assert found.year == "2025" and found.correction is not None
    assert window.subject_page.current_key == "exams" and texts(window.subject_page.group_area)
