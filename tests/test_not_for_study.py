"""Checks for J6 of the fifth round (PLAN.md point 22): a section that is not for studying (the teacher's
presentation, contact, help) stays in the list in light yellow, but leaves the plan and the progress. Marked by the
AI in new analyses, by a free word rule for sections analyzed before, and by you with a button."""
from datetime import timedelta

from PySide6.QtWidgets import QPushButton

from app import analysis, analysis_store, db, planner, progress_store, scanner, study_store
from app.ai.fake import FakeProvider
from app.ui import study_control
from app.ui.main_window import MainWindow
from tests.test_planner import MONDAY, add_document, add_subject
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the windows are deleted after each test)


def lecture_with_titles(conn, titles: list[str]) -> int:
    subject = add_subject(conn, "Electronique")
    file_id = add_document(conn, subject, "C1.pdf", "cours", [50] * len(titles), found=MONDAY - timedelta(days=10))
    for section, title in zip(study_store.sections_of(conn, file_id), titles):
        conn.execute("UPDATE sections SET title_fr = ? WHERE id = ?", (title, section["id"]))
    return file_id


def test_the_word_rule_the_plan_the_progress_and_your_button(qapp):
    conn = db.connect(":memory:")
    file_id = lecture_with_titles(conn, ["Informations pratiques et organisation du cours", "Loi d'Ohm",
                                         "Introduction à Linux : noyau et distributions", "Contact et coordonnées"])
    # The free word rule: only the organisation and the contact (real lessons keep their place).
    assert study_store.mark_not_for_study(conn) == 2
    sections = study_store.sections_of(conn, file_id)
    assert [section["for_study"] for section in sections] == [0, 1, 1, 0]
    assert [section["title_fr"] for section in study_store.to_study(sections)] == [
        "Loi d'Ohm", "Introduction à Linux : noyau et distributions"]
    # Out of the plan (its numbers stay those of the list) and out of the progress.
    work = planner.make_plan(conn, None, MONDAY, None).blocks
    numbers = {piece.number for block in work for _work, piece, _minutes in block.pieces}
    assert numbers == {2, 3}
    for section in study_store.to_study(sections):
        progress_store.mark_studied(conn, section["id"], True)
    assert progress_store.document_progress(conn, [file_id])[file_id] == (2, 2)
    subject_id = conn.execute("SELECT subject_id FROM files WHERE id = ?", (file_id,)).fetchone()[0]
    assert progress_store.subject_progress(conn, subject_id).percent == 100
    row = next(row for row in study_store.documents(conn, "Electronique") if row["id"] == file_id)
    assert row["section_count"] == 2 and row["minutes"] == 100
    # Your button wins: the rule never changes it back.
    study_store.set_for_study(conn, sections[0]["id"], True)
    assert study_store.mark_not_for_study(conn) == 0
    assert study_store.sections_of(conn, file_id)[0]["for_study"] == 1


def test_the_ai_marks_it_in_a_new_analysis(tmp_path):
    assert "for_study" in analysis.answer_schema("en")["$defs"]["Section"]["required"]
    (tmp_path / "Web").mkdir()
    (tmp_path / "Web" / "cours.html").write_text("<h1>Cours</h1><p>Le Web.</p>", encoding="utf-8")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    (row,) = analysis_store.file_rows(conn)
    section = {"source": 1, "est_minutes": 20, "difficulty": 2, "keywords_en": ["web"], "keywords_fr": ["web"]}
    data = {"documents": [{"source": 1, "document_type": "cours", "display_title_fr": "Cours"}],
            "sections": [dict(section, title_fr="Qui suis-je ?", for_study=False),
                         dict(section, title_fr="Le Web", for_study=True)],
            "grading_rules": [], "deadlines": [], "activities": []}
    analysis_store.save_answer(conn, analysis_store.to_analyze(row), analysis.check_answer(data), FakeProvider(), "fake")
    marks = [(section["title_fr"], section["for_study"], section["for_study_by"])
             for section in study_store.sections_of(conn, row["id"])]
    assert marks == [("Qui suis-je ?", 0, "ai"), ("Le Web", 1, "ai")]


def test_the_lecture_page_shows_it_in_yellow_with_a_button(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(study_control, "ask_first", lambda *arguments: False)
    conn = db.connect(":memory:")
    file_id = lecture_with_titles(conn, ["Informations pratiques et organisation du cours", "Loi d'Ohm"])
    window = MainWindow(conn, tmp_path)     # it runs the word rule at its start
    MADE.append(window)
    first, second = study_store.sections_of(conn, file_id)
    window.show_document(file_id)
    page = window.lecture_page
    assert page.list.items[f"section:{first['id']}"].property("info") == "true"
    assert page.list.items[f"section:{second['id']}"].property("info") is None
    page.choose(f"section:{first['id']}")
    (button,) = [button for button in page.findChildren(QPushButton)
                 if button.objectName() == "for_study" and button.isVisibleTo(page)]
    button.click()                                 # "For studying": back in the plan and the progress
    assert study_store.sections_of(conn, file_id)[0]["for_study_by"] == "you"
    window.close()
