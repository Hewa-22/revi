"""Checks for stage 5's study products: O11 "Before studying" (the introduction and the goals in one product; the
goals' checklist after studying, which opens by itself after the last part); O12 "Formulas" (a sheet of a lecture's
formulas, on its page and in the Fiche de cours)."""
import json
from datetime import datetime

from PySide6.QtWidgets import QLabel, QPushButton

from app import fiche, i18n, progress_store, study, study_store
from app.ui.lecture_page import OVERVIEW, page_links
from app.ui.main_window import MainWindow
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)
from tests.test_warm_pages import settle, visible
from tests.test_warm_pages import lecture  # noqa: F401  (a fixture: one analyzed lecture, two sections)


def pack_with_goals(conn, file_id: int) -> None:
    row = study_store.document(conn, file_id)
    study_store.save_pack(conn, row["sha256"], study.StudyPack(
        introduction="Les limites, puis la continuité.",
        goals=[study.Goal(text_fr="Calculer une limite", section=1), study.Goal(text_fr="Montrer la continuité",
                                                                                section=2)]), "fake", "")


def hard(conn, section_id: int) -> bool:
    return progress_store.section_progress(conn, [section_id])[section_id].marked_hard


# ----- O11, Before studying -----

def test_before_studying_is_the_introduction_and_the_goals():
    assert study.products_of(["goals", "summary", "introduction"]) == ["before", "summary"]   # names saved before O11
    assert study.fields_of(["before", "glossary"]) == ["introduction", "goals", "glossary"]
    old = study.StudyPack(goals=[study.Goal(text_fr="Expliquer le Web")])                   # a pack made before O11
    assert study.has(old, "before") and study.has(old, "goals") and not study.has(old, "summary")
    assert not study.has(None, "before")
    instructions = study.pack_instructions("en", ["before"], ["en"])
    assert "introduction:" in instructions and "goals:" in instructions and "section: the number" in instructions
    merged = study.merge_pack(old, study.StudyPack(introduction="Intro", goals=[study.Goal(text_fr="Nouveau")]),
                              ["before"])
    assert merged.introduction == "Intro" and [goal.text_fr for goal in merged.goals] == ["Nouveau"]


def test_a_goal_gets_a_section_among_the_ones_sent():
    pack = study.check_pack({"goals": [{"text_fr": "Calculer", "section": 9}, {"text_fr": "Montrer", "section": 2}]},
                            section_count=3, numbers=[1, 3])
    assert [goal.section for goal in pack.goals] == [3, 1]     # 9: the last; 2 was not sent: the nearest sent
    assert study.Goal(text_fr="Vieux").section == 0             # an old goal: no section


def test_a_pending_introduction_or_goals_becomes_before_studying(lecture):
    conn, _etudes, file_id = lecture
    study_store.add_pending(conn, file_id, ["introduction", "summary"], ["en"])
    study_store.add_pending(conn, file_id, ["goals"], ["en"])
    assert study_store.pending_list(conn)[0][2] == ["before", "summary"]
    study_store.drop_pending_parts(conn, file_id, ["introduction"])
    assert study_store.pending_list(conn)[0][2] == ["summary"]


def test_the_goals_checklist_marks_a_part_hard_and_takes_it_back(qapp, lecture):
    conn, etudes, file_id = lecture
    pack_with_goals(conn, file_id)
    first, second = study_store.sections_of(conn, file_id)
    window = MainWindow(conn, etudes)
    MADE.append(window)
    window.show_document(file_id)
    page = window.lecture_page
    page.choose(OVERVIEW)
    settle(page)
    assert visible(page, QLabel, "pack_introduction").text() == "Les limites, puis la continuité."
    assert visible(page, QLabel, "goals_hint").text() == i18n.t("goals_check_hint")
    visible(page, QPushButton, "goal_not_yet:1").click()        # "Not yet": its part is "Hard"
    settle(page)
    assert hard(conn, second["id"]) and visible(page, QPushButton, "goal_not_yet:1").isChecked()
    visible(page, QPushButton, "goal_can:1").click()            # "I can": the mark "Not yet" made goes
    settle(page)
    assert not hard(conn, second["id"]) and visible(page, QPushButton, "goal_can:1").isChecked()
    assert study_store.goal_answers(conn, file_id) == {"montrer la continuité": "can"}
    progress_store.set_hard(conn, first["id"], True)            # your own "Hard" stays yours
    page.refresh()
    visible(page, QPushButton, "goal_not_yet:0").click()
    settle(page)
    visible(page, QPushButton, "goal_can:0").click()
    settle(page)
    assert hard(conn, first["id"])
    visible(page, QPushButton, "goal_can:0").click()            # a second click takes the answer back
    settle(page)
    assert not visible(page, QPushButton, "goal_can:0").isChecked() and "calculer une limite" not in \
        study_store.goal_answers(conn, file_id)


def test_the_checklist_opens_by_itself_after_the_last_part(qapp, lecture):
    conn, etudes, file_id = lecture
    pack_with_goals(conn, file_id)
    first, second = study_store.sections_of(conn, file_id)
    window = MainWindow(conn, etudes)
    MADE.append(window)
    window.show_document(file_id)
    page = window.lecture_page
    page.choose(f"section:{first['id']}")
    settle(page)
    page._mark_studied(first["id"], True)                       # not the last part: the page stays
    assert page.current_key == f"section:{first['id']}"
    page.choose(f"section:{second['id']}")
    settle(page)
    page._mark_studied(second["id"], True)                      # the last one: the checklist opens
    settle(page)
    assert page.current_key == OVERVIEW and window.pages.currentWidget() is page
    assert visible(page, QLabel, "goals_hint").text() == i18n.t("goals_all_studied")
    page.choose(f"section:{first['id']}")                       # once you leave it, the plain hint again
    page.choose(OVERVIEW)
    settle(page)
    assert visible(page, QLabel, "goals_hint").text() == i18n.t("goals_check_hint")


# ----- O12, the formulas -----

OHM = study.Formula(section=1, name_fr="Loi d'Ohm", formula="U = R·I<sub>1</sub>",
                    symbols=[study.Symbol(symbol="U", meaning_fr="tension", unit="V"),
                             study.Symbol(symbol="R<sub>1</sub>", meaning_fr="résistance", unit="Ω")],
                    when_fr="Pour un dipôle ohmique")


def test_the_formulas_request_and_its_answer():
    schema = study.pack_schema("en", ["formulas"], ["en"])
    assert set(schema["properties"]) == {"formulas", "no_formulas"}
    assert schema["$defs"]["Formula"]["required"] == ["section", "name_fr", "formula", "symbols", "when_fr",
                                                      "name_translated", "when_translated"]
    assert "formulas" in study.pack_schema("en")["properties"]          # the lecture page's pack has them (O12)
    instructions = study.pack_instructions("en", ["formulas"], ["en"])
    assert "formulas:" in instructions and "<sub>" in instructions and "no_formulas is true" in instructions
    pack = study.check_pack({"formulas": [
        {"section": 7, "name_fr": "Loi d'Ohm", "formula": "U = R·I", "symbols": [{"symbol": " ", "meaning_fr": "x"}],
         "when_fr": "toujours"},
        {"section": 1, "name_fr": "Vide", "formula": " ", "symbols": [], "when_fr": ""}], "no_formulas": True},
        section_count=2)
    assert [(formula.name_fr, formula.section, formula.symbols) for formula in pack.formulas] == [("Loi d'Ohm", 2, [])]
    assert not pack.no_formulas                                         # it has one after all
    none = study.check_pack({"formulas": [], "no_formulas": True}, section_count=2)
    assert none.no_formulas and study.has(none, "formulas") and not study.has(study.StudyPack(), "formulas")


def test_a_formula_shows_only_its_indices_and_powers_as_tags():
    assert study.formula_html("R<sub>eq</sub> = R<SUP>2</SUP> & <b>x</b>") == \
        "R<sub>eq</sub> = R<sup>2</sup> &amp; &lt;b&gt;x&lt;/b&gt;"
    assert "<script" not in study.formula_html("<script>alert(1)</script>")


def test_the_formulas_on_the_lecture_page_and_in_the_fiche(qapp, lecture):
    conn, etudes, file_id = lecture
    row = study_store.document(conn, file_id)
    study_store.save_pack(conn, row["sha256"], study.StudyPack(formulas=[OHM]), "fake", "")
    window = MainWindow(conn, etudes)
    MADE.append(window)
    window.show_document(file_id)
    page = window.lecture_page
    page.choose(OVERVIEW)
    settle(page)
    assert visible(page, QLabel, "formula:0").text() == "U = R·I<sub>1</sub>"
    assert visible(page, QPushButton, "again:formulas") is not None
    shown = [label.text() for label in page.detail_scroll.findChildren(QLabel) if label.isVisibleTo(page)]
    assert any("R<sub>1</sub> : résistance (Ω)" in text for text in shown)
    assert any("Pour un dipôle ohmique" in text for text in shown)
    # The Fiche de cours: a "Formulas" part, lecture by lecture.
    subject_id = row["subject_id"]
    formulas = fiche.fiche_formulas(conn, subject_id, "fake")
    assert formulas == [["C1.pdf", "Loi d'Ohm", "U = R·I<sub>1</sub>", "U: tension (V); R<sub>1</sub>: résistance (Ω)",
                         "Pour un dipôle ohmique"]]
    assert fiche.fiche_formulas(conn, subject_id, "claude") == []      # the pretend AI's packs only for it
    # The batch of stage 5: two copies of one lecture (the same content) give its formulas once.
    with conn:
        conn.execute("INSERT INTO files (subject_id, rel_path, size, mtime_ns, sha256, event, event_at, first_seen,"
                     " document_type, analysis, analysis_hash) SELECT subject_id, 'Analyse/copie.pdf', size, mtime_ns,"
                     " sha256, event, event_at, first_seen, document_type, analysis, analysis_hash FROM files WHERE id = ?",
                     (file_id,))
    assert len(fiche.fiche_formulas(conn, subject_id, "fake")) == 1
    page_html = fiche.fiche_html("Analyse", 0, fiche.fiche_data(conn, subject_id), [], datetime(2026, 11, 26), True,
                                 [], formulas)
    assert "Formulas (1)" in page_html and "U = R·I<sub>1</sub>" in page_html and "When: Pour un dipôle" in page_html
    # A lecture without formulas says so on its page, and has no part in the fiche.
    study_store.save_pack(conn, row["sha256"], study.StudyPack(no_formulas=True), "fake", "")
    page.refresh()
    settle(page)
    assert i18n.t("formulas_none") in [label.text() for label in page.detail_scroll.findChildren(QLabel)
                                       if label.isVisibleTo(page)]
    assert fiche.fiche_formulas(conn, subject_id, "fake") == []


# ----- Q3, Q4 and Q7, the products' request -----

def test_a_request_describes_only_the_parts_it_asks():
    # Q7: a call for the summary alone carried the goals', terms' and questions' definitions (about 450 tokens).
    summary = study.pack_schema("en", ["summary"], ["en"])
    assert "$defs" not in summary and set(summary["properties"]) == {"summary"}
    assert set(study.pack_schema("en", ["glossary"], ["en"])["$defs"]) == {"Term"}
    assert set(study.pack_schema("en", ["formulas"], ["en"])["$defs"]) == {"Formula", "Symbol"}   # through Formula
    assert set(study.pack_schema("en", ["before"], ["en"])["$defs"]) == {"Goal"}
    assert set(study.pack_schema("en")["$defs"]) == {"Goal", "Term", "Question", "Formula", "Symbol"}
    assert len(json.dumps(summary)) < 300


def test_the_summary_goes_part_by_part_with_its_pages():
    # Q3 (the user's answer: all four): a heading per part, its length following the lecture's, a page beside each
    # point, the technical terms kept in the material's language with their meaning.
    instructions = study.pack_instructions("en", ["summary"], ["en"])
    assert "'#### '" in instructions and "2 to 6 per section" in instructions and "(p. 12)" in instructions
    assert "keep French technical terms in French" in instructions and "10 to 25 lines" not in instructions
    other = study.pack_instructions("en", ["summary"], ["en"], study.Studies("", "German", "Arabic"))
    assert "keep German technical terms in German" in other
    assert page_links("- La limite (p. 3), puis (p.12)") == "- La limite [(p. 3)](page:3), puis [(p. 12)](page:12)"


def test_a_summarys_page_opens_the_reader_there(qapp, lecture):
    conn, etudes, file_id = lecture
    row = study_store.document(conn, file_id)
    study_store.save_pack(conn, row["sha256"], study.StudyPack(summary="#### 1. Les limites\n- La limite (p. 2)"),
                          "fake", "")
    window = MainWindow(conn, etudes)
    MADE.append(window)
    opened = []
    window.lecture_page.read_requested.connect(lambda file, page: opened.append((file, page)))
    window.show_document(file_id)
    page = window.lecture_page
    page.choose(OVERVIEW)
    settle(page)
    summary = visible(page, QLabel, "pack_summary")
    assert "[(p. 2)](page:2)" in summary.text()
    summary.linkActivated.emit("page:2")
    assert opened == [(file_id, 2)]
    for reader in list(window.readers.values()):
        reader.close()


def test_a_question_has_its_why_in_the_same_call():
    # Q4: written with the question, kept with its card.
    schema = study.pack_schema("en", ["questions"], ["en"])
    assert schema["$defs"]["Question"]["required"] == ["section", "kind", "question_fr", "answer_fr", "why_fr",
                                                       "question_translated", "answer_translated", "why_translated"]
    assert "why_fr:" in study.pack_instructions("en", ["questions"], ["en"])
    pack = study.check_pack({"questions": [{"section": 1, "kind": "flashcard", "question_fr": "Quoi ?",
                                            "answer_fr": "Ça", "why_fr": "  Parce que.  "}]}, section_count=1)
    assert pack.questions[0].why_fr == "Parce que."
    assert study.Question(section=1, kind="flashcard", question_fr="Q", answer_fr="A").why_fr == ""   # an old one
