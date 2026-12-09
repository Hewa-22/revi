"""Checks for O14 (stage 8), exercises like the exam, with the user's conditions of 2026-11-26: a lecture's 2 to 4
exercises modelled on its subject's old exams (else its séries), each with a hint, then its solution and its check;
"More exercises" makes different ones; a série without a corrigé gets a hint and a solution, never while it is
handed in for a mark; exam mode names the covered lectures' exercises. All with the pretend AI (no real call)."""
from datetime import date, timedelta

import pytest
from PySide6.QtWidgets import QFrame, QLabel, QPushButton

from app import analysis, analysis_store, db, exam_exercises, exam_help, i18n, old_exams, scanner, study_store
from app.ai.fake import FakeProvider
from app.ai.provider import BadAnswer
from app.ui.lecture_page import EXERCISES
from app.ui.main_window import MainWindow
from tests.test_old_exams import analysis_of, course, exam_item, make_pdf, row_of  # noqa: F401 (course: a fixture)
from tests.test_planner import add_date
from tests.test_study import Answers, wait_until
from tests.test_today_page import MADE, texts, visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)


def test_the_exercises_request_and_its_answer():
    text = exam_help.exercises_text("Analyse", "Cours 1", [(1, "Les limites"), (3, "La suite")], "Le cours…",
                                    ["- 2024: 2 exercises"], ("old exam", "Examen 2024", "Question 1"),
                                    ["Calculer la limite de f"], 150_000)
    assert "1. Les limites\n3. La suite" in text and "=== The course's old exams (as analyzed) ===" in text
    assert "=== A model: the old exam Examen 2024 ===\nQuestion 1" in text
    assert "write NEW ones, different from these ===\n- Calculer la limite de f" in text
    assert text.endswith("=== The lecture ===\nLe cours…")
    found = exam_help.check_exercises({"exercises": [
        {"number": "", "kind": "calculation", "parts": [3, 7], "statement_fr": " Calculer ", "hint_fr": "Penser",
         "solution_fr": "1. …", "answer_fr": "2", "check_fr": "ok", "sure": True},
        {"number": "2", "kind": "theory", "parts": [1], "statement_fr": "Expliquer", "hint_fr": " ",
         "solution_fr": "…", "answer_fr": "", "check_fr": "", "sure": True}]}, {1: 11, 3: 13})
    assert [(exercise.number, exercise.statement_fr, exercise.parts) for exercise in found] == [("1", "Calculer", [13])]
    with pytest.raises(BadAnswer):
        exam_help.check_exercises({"exercises": []}, {})
    plain = exam_help.exercises_schema("none")["$defs"]["PracticeExercise"]
    assert "statement_translated" not in plain["properties"] and "hint_translated" not in plain["required"]
    translated = exam_help.exercises_schema("en")["$defs"]["PracticeExercise"]
    assert {"statement_translated", "hint_translated"} <= set(translated["required"])
    # The user's conditions are in the rules: only what the lecture teaches, a check of each result, never solved.
    rules = exam_help.exercises_instructions("en")
    assert "nothing else" in rules and "check_fr: check each result" in rules and "never the solution" in rules
    assert "has no correction" in exam_help.serie_instructions("en")


@pytest.fixture
def weeks(tmp_path, monkeypatch):
    """Analyse on disk, week by week: a01 a lecture, its série and the série's corrigé (named so); a02 a lecture and
    its série 2 (two exercises), no corrigé; all analyzed."""
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    etudes = tmp_path / "Etudes"
    files = {"a01/Cours 1.pdf": ("cours", "Cours 1"), "a01/Serie 1.pdf": ("serie", "Série 1"),
             "a01/Serie 1 SOL.pdf": ("corrige", "Série 1 - corrigé"), "a02/Cours 2.pdf": ("cours", "Cours 2"),
             "a02/Serie 2.pdf": ("serie", "Série 2")}
    for name in files:
        lines = (["Exercice 1 : calculer I", "Exercice 2 : calculer U"] if "Serie 2" in name else [f"{name} texte"])
        make_pdf(etudes / "Analyse" / name, lines * 3)
    conn = db.connect(":memory:")
    scanner.scan(conn, etudes)
    ids = {}
    for row in analysis_store.file_rows(conn):
        name = row["rel_path"].split("/", 1)[1]
        kind, title = files[name]
        answer = analysis.check_answer({
            "documents": [{"source": 1, "document_type": kind, "display_title_fr": title}],
            "sections": [{"source": 1, "title_fr": f"{title} partie {number}", "est_minutes": 30, "difficulty": 2,
                          "keywords_en": [], "keywords_fr": []} for number in (1, 2)] if kind == "cours" else [],
            "deadlines": [], "grading_rules": [], "activities": []})
        analysis_store.save_answer(conn, analysis_store.to_analyze(row), answer, FakeProvider(), "fake")
        ids[name] = row["id"]
    with conn:
        conn.execute("UPDATE files SET text_chars = 200, text_hash = sha256, first_seen = '2026-11-10T08:00:00'")
    return conn, etudes, ids


def test_a_lectures_model_its_series_own_corrige_and_its_lecture(weeks):
    conn, _etudes, ids = weeks
    lecture, serie = row_of(conn, ids["a02/Cours 2.pdf"]), row_of(conn, ids["a02/Serie 2.pdf"])
    found = exam_exercises.model_of(conn, lecture)
    assert found[0] == "serie" and found[1]["id"] == ids["a02/Serie 2.pdf"]
    assert exam_exercises.lecture_of(conn, serie)["id"] == ids["a02/Cours 2.pdf"]
    # A série's own corrigé: by its name in its folder; none for série 2.
    assert exam_exercises.correction_of(conn, row_of(conn, ids["a01/Serie 1.pdf"]))["id"] == ids["a01/Serie 1 SOL.pdf"]
    assert exam_exercises.correction_of(conn, serie) is None
    # An analyzed old exam of the subject is the model first.
    old = conn.execute("INSERT INTO files (subject_id, rel_path, size, mtime_ns, sha256, event, event_at, first_seen,"
                       " document_type) VALUES (1, 'Analyse/Anciens examens/2024/Examen.pdf', 1, 1, 'old', 'new',"
                       " '2026-11-10', '2026-11-10', 'ancien_examen')").lastrowid
    old_exams.save_analysis(conn, old, "old", "", "fake", "", analysis_of([(10, "calculation", [])], year="2024"))
    found = exam_exercises.model_of(conn, lecture)
    assert found[0] == "old_exam" and found[1]["id"] == old and len(found[2]) == 1


def test_a_series_corrige_in_another_folder_of_its_week():
    """The batch of stage 8: Programming's "A1 - Codage binaire" has its corrigé in "Corrigés des exercices", named
    otherwise; a TP's evaluation in the same week is not it."""
    from tests.test_planner import add_document, add_subject

    conn = db.connect(":memory:")
    subject = add_subject(conn, "Programming")
    serie = add_document(conn, subject, "Semaine A1/A1 - Codage binaire.pdf", "serie", [])
    other = add_document(conn, subject, "Semaine A1/Evaluation TP1.pdf", "corrige", [])
    correction = add_document(conn, subject, "Semaine A1/Corrigés des exercices/A1_Corrige.pdf", "corrige", [])
    names = {serie: "A1 - Codage binaire", other: "Évaluation TP 1",
             correction: "Semaine A1 - Corrigé : système de numération et codage binaire"}
    for file_id, name in names.items():
        conn.execute("UPDATE files SET ai_name = ? WHERE id = ?", (name, file_id))
    assert exam_exercises.correction_of(conn, row_of(conn, serie))["id"] == correction
    conn.execute("UPDATE files SET ai_name = 'Corrigé : les boucles' WHERE id = ?", (correction,))
    assert exam_exercises.correction_of(conn, row_of(conn, serie)) is None
    # The other way round: the corrigé's words in the série's name.
    conn.execute("UPDATE files SET ai_name = 'Série A1 - Décomposition (Flowgorithm)' WHERE id = ?", (serie,))
    conn.execute("UPDATE files SET ai_name = 'Corrigé des exercices Flowgorithm' WHERE id = ?", (correction,))
    assert exam_exercises.correction_of(conn, row_of(conn, serie))["id"] == correction
    assert exam_exercises.name_words("Semaine A1 - Corrigé : codage binaire", "A1") == {"codage", "binaire"}


def test_a_series_hand_in_keeps_its_solution_away_until_its_day(weeks):
    conn, _etudes, ids = weeks
    serie = row_of(conn, ids["a02/Serie 2.pdf"])
    today = date(2026, 11, 26)
    assert exam_exercises.hand_in(conn, serie, today) is None
    add_date(conn, ids["a02/Serie 2.pdf"], "rendu", today + timedelta(days=3), "Rendu série 2")
    assert exam_exercises.hand_in(conn, serie, today).title == "Rendu série 2"
    assert exam_exercises.hand_in(conn, serie, today + timedelta(days=4)) is None     # after its day
    with conn:
        conn.execute("UPDATE deadlines SET done = 1")
    assert exam_exercises.hand_in(conn, serie, today) is None                         # handed in


def open_exercises(window, file_id: int):
    window.lecture_page.chosen[file_id] = EXERCISES
    window.show_lecture(file_id)
    return window.lecture_page


def test_exercises_like_the_exam_on_a_lectures_page(qapp, weeks, monkeypatch):
    conn, etudes, ids = weeks
    answers = Answers(monkeypatch, yes=True)
    provider = FakeProvider()
    window = MainWindow(conn, etudes, provider=provider)
    MADE.append(window)
    window.config["ai"]["own_lines"]["exercises"] = "Plus de calculs."
    file_id = ids["a02/Cours 2.pdf"]
    page = open_exercises(window, file_id)
    assert i18n.t("exercises_intro") in texts(page.detail_scroll.widget())
    visible(page, QPushButton, "make_exercises")[0].click()
    assert answers.asked == [i18n.t("ask_exercises_title")]
    wait_until(qapp, lambda: not window.study.running)
    saved = exam_exercises.exercises_of(conn, file_id, exam_exercises.LECTURE)
    assert len(saved) == 2 and saved[0].made_from == "serie"
    assert saved[0].exercise.parts == [study_store.sections_of(conn, file_id)[0]["id"]]
    sent = provider.calls[-1]
    assert "=== A model: the série Série 2 ===" in sent and "Exercice 1 : calculer I" in sent
    assert provider.purposes[-1] == "study" and provider.instructions[-1].endswith("\nPlus de calculs.")
    page.refresh()
    first = saved[0].id
    assert i18n.t("exercises_from_serie") in texts(page.detail_scroll.widget())
    assert not visible(page, QLabel, f"hint_text:{first}") and not visible(page, QLabel, f"solution_text:{first}")
    visible(page, QPushButton, f"hint:{first}")[0].click()
    assert visible(page, QLabel, f"hint_text:{first}") and not visible(page, QLabel, f"solution_text:{first}")
    visible(page, QPushButton, f"solution:{first}")[0].click()
    assert visible(page, QLabel, f"check:{first}") and not visible(page, QLabel, f"not_sure:{first}")
    second = saved[1].id
    visible(page, QPushButton, f"solution:{second}")[0].click()
    assert visible(page, QLabel, f"not_sure:{second}")       # the pretend AI is not sure of the second one
    # "More exercises": the ones you have are sent, the new ones join them.
    visible(page, QPushButton, "make_exercises")[0].click()
    assert answers.asked[-1] == i18n.t("ask_more_exercises_title")
    wait_until(qapp, lambda: not window.study.running)
    assert "write NEW ones, different from these" in provider.calls[-1]
    assert len(exam_exercises.exercises_of(conn, file_id, exam_exercises.LECTURE)) == 4
    window.close()


def test_a_series_hint_and_solution(qapp, weeks, monkeypatch):
    conn, etudes, ids = weeks
    Answers(monkeypatch, yes=True)
    provider = FakeProvider()
    window = MainWindow(conn, etudes, provider=provider)
    MADE.append(window)
    # Série 1 has its corrigé: it is opened, no AI.
    page = open_exercises(window, ids["a01/Serie 1.pdf"])
    assert not visible(page, QPushButton, "make_exercises")
    opened = []
    page.document_requested.connect(opened.append)
    visible(page, QPushButton, "open_correction")[0].click()
    assert opened == [ids["a01/Serie 1 SOL.pdf"]]
    # Série 2: one hint and solution per exercise of it, with its lecture sent too.
    serie = ids["a02/Serie 2.pdf"]
    page = open_exercises(window, serie)
    visible(page, QPushButton, "make_exercises")[0].click()
    wait_until(qapp, lambda: not window.study.running)
    sent = provider.calls[-1]
    assert "=== The série ===" in sent and "=== Its lecture: Cours 2 ===" in sent and "1. Cours 2 partie 1" in sent
    saved = exam_exercises.exercises_of(conn, serie, exam_exercises.SERIE)
    assert [item.exercise.number for item in saved] == ["1", "2"]
    # Made again: the new ones replace them.
    page.refresh()
    visible(page, QPushButton, "make_exercises")[0].click()
    wait_until(qapp, lambda: not window.study.running)
    assert len(exam_exercises.exercises_of(conn, serie, exam_exercises.SERIE)) == 2
    # Handed in for a mark in 3 days: nothing until then.
    add_date(conn, serie, "rendu", date.today() + timedelta(days=3), "Rendu série 2")
    page.show_document(serie)
    page._show_item(EXERCISES)
    assert not visible(page, QPushButton, "make_exercises")
    assert any(text.startswith(i18n.t("serie_handed_in", date="")[:20]) for text in texts(page.detail_scroll.widget()))
    window.close()


def test_exam_mode_names_the_covered_lectures_exercises(qapp, course, monkeypatch):
    conn, etudes, ids = course
    window = MainWindow(conn, etudes, provider=FakeProvider())
    MADE.append(window)
    exercise = exam_help.PracticeExercise(number="1", kind="calculation", statement_fr="Calculer", hint_fr="Ohm",
                                          solution_fr="…", answer_fr="1", check_fr="ok")
    exam_exercises.save(conn, ids["C1"], exam_exercises.LECTURE, "", [exercise, exercise], "fake", "")
    window.show_exam(exam_item(conn))
    (card,) = visible(window.exam_page, QFrame, "exercises")
    # The lectures with exercises (and the ones the old exams ask most) first; the others behind their toggle.
    assert i18n.t("exam_exercises_count", count=2) in texts(card) and i18n.t("exam_exercises_none") not in texts(card)
    visible(card, QPushButton, "exercises_others")[0].click()
    (card,) = visible(window.exam_page, QFrame, "exercises")
    assert i18n.t("exam_exercises_none") in texts(card)
    visible(card, QPushButton, f"exercises:{ids['C1']}")[0].click()
    assert window.pages.currentWidget() is window.lecture_page and window.lecture_page.current_key == EXERCISES
    assert window.lecture_page.back_button.text() == i18n.t("back_to", name=i18n.t("nav_exam"))
    window.lecture_page.back_button.click()
    assert window.pages.currentWidget() is window.exam_page
    window.close()
