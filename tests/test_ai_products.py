"""Checks for part G4 of the second fix round (PLAN.md point 19): every study product is a choice of its
own (introduction, summary, goals, glossary, questions), in the chosen languages; a part made later joins
the others; the AI page makes them after one more yes."""
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton

from app import db, practice, practice_store, scanner, study, study_store
from app.ai import fake
from app.config import load_config
from app.ui import study_control
from app.ui.main_window import MainWindow
from app.ui.week_cards import TickCard
from tests.test_planner import add_document, add_subject
from tests.test_study import wait_until
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)


def test_the_schema_has_only_the_chosen_parts_and_languages():
    schema = study.pack_schema("none", ["before", "summary"], ["fr"])   # O11: Before studying, the intro and goals
    assert set(schema["properties"]) == {"introduction", "goals", "summary"}
    assert schema["required"] == ["introduction", "summary", "goals"]
    assert study.pack_schema("none", ["introduction"], ["fr"])["required"] == ["introduction", "goals"]   # an old name
    schema = study.pack_schema("en", ["glossary"], ["en", "fr"])
    term = schema["$defs"]["Term"]
    assert set(term["properties"]) == {"term_fr", "english", "french"} and term["required"] == ["term_fr", "english",
                                                                                                "french"]
    old = study.pack_schema("en")                 # "Prepare study pack" on a lecture page: O11's intro, O12's formulas
    assert old["required"] == ["introduction", "goals", "glossary", "questions", "formulas", "no_formulas"]
    assert set(old["$defs"]["Term"]["properties"]) == {"term_fr", "english", "arabic"}
    assert study.translation_for(["fr", "ar"]) == "ar" and study.translation_for(["fr"]) == "none"
    instructions = study.pack_instructions("none", ["summary"], ["en", "ar"])
    assert "summary:" in instructions and "English and Arabic" in instructions and "goals:" not in instructions


def test_a_part_made_later_joins_the_others():
    old = study.StudyPack(goals=[study.Goal(text_fr="Expliquer le Web")])
    new = study.StudyPack(summary="- le Web")
    merged = study.merge_pack(old, new, ["summary"])
    assert merged.summary == "- le Web" and merged.goals[0].text_fr == "Expliquer le Web"


def lectures_only(monkeypatch) -> None:
    """The pretend AI finds every file to be a lecture (it says "autre"): P10 makes products only for lectures."""
    answer = fake.fake_answer

    def as_lectures(text, translate):
        found = answer(text, translate)
        for document in found["documents"]:
            document["document_type"] = "cours"
        return found

    monkeypatch.setattr(fake, "fake_answer", as_lectures)


def analyzed(conn, *file_ids: int) -> None:
    """add_document's files as the pretend AI's analysis leaves them (else they wait for it: a changed lecture)."""
    conn.executemany("UPDATE files SET analysis = 'done', analysis_hash = sha256, analysis_provider = 'fake' "
                     "WHERE id = ?", [(file_id,) for file_id in file_ids])


def product_card(page, part: str):
    QApplication.processEvents()   # in a window that is shown, Qt shows the new cards a moment later
    return next(card for card in page.findChildren(TickCard) if card.objectName() == f"ai_product:{part}"
                and card.isVisibleTo(page))


def file_card(page, file_id: int):
    QApplication.processEvents()
    return next(card for card in page.findChildren(TickCard) if card.objectName() == f"ai_file:{file_id}"
                and card.isVisibleTo(page))


def test_the_ai_page_makes_the_chosen_products_also_after_an_analysis(qapp, tmp_path, monkeypatch):
    # O9: the products chosen as cards go to the lectures ticked; a file not analyzed yet gets them right after its
    # analysis (H2).
    lectures_only(monkeypatch)
    conn = db.connect(":memory:")
    web = add_subject(conn, "Web")
    (tmp_path / "Web").mkdir()
    (tmp_path / "Web" / "C2.html").write_text("<h1>CSS</h1><p>Les sélecteurs CSS.</p>", encoding="utf-8")
    scanner.scan(conn, tmp_path)                                   # finds C2.html, not analyzed yet
    second = conn.execute("SELECT id FROM files WHERE rel_path = 'Web/C2.html'").fetchone()[0]
    lecture = add_document(conn, web, "C1.html", "cours", [30, 20])   # an analyzed lecture (after the search)
    analyzed(conn, lecture)
    (tmp_path / "Web" / "C1.html").write_text("<h1>Le Web</h1><p>HTTP et HTML.</p>", encoding="utf-8")
    sha = conn.execute("SELECT sha256 FROM files WHERE id = ?", (lecture,)).fetchone()[0]
    study_store.save_pack(conn, sha, study.StudyPack(glossary=[study.Term(term_fr="le Web", english="the Web")]),
                          "fake", "")
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path, config=load_config(config_path), config_path=config_path)
    MADE.append(window)
    asked = []
    monkeypatch.setattr(study_control, "ask_first", lambda *arguments: asked.append(arguments[2]) or True)
    page = window.ai_page
    window.show_ai_page()
    assert page.subject == "Web" and page.ticked_ids() == [second]   # the file that waits comes ticked
    assert file_card(page, lecture).property("done") == "true"
    assert any("✓ Glossary" in line.text() for line in file_card(page, lecture).line_labels)
    file_card(page, lecture).set_ticked(True)                       # an analyzed lecture: its products
    product_card(page, "before").set_ticked(True)
    product_card(page, "summary").set_ticked(True)
    page.language_boxes["en"].setChecked(False)
    page.language_boxes["fr"].setChecked(True)
    assert "1 AI call(s)" in page.estimate.text() and "after the analysis of 1 file(s)" in page.estimate.text()
    assert page.start_button.text() == "Analyze 1 file(s) + 4 product(s)"
    page.save_languages()                                          # "Make this the default"
    assert window.config["ai"]["languages"] == ["fr"]
    page.start()
    wait_until(qapp, lambda: not window.study.running and not window.study.product_queue
               and window.analysis.thread is None and not window.analysis.queued_count()
               and not study_store.pending_count(conn) and study_store.pack_for(
                   conn, conn.execute("SELECT sha256 FROM files WHERE id = ?", (second,)).fetchone()[0], "fake"))
    pack = study_store.pack_for(conn, sha, "fake")
    assert pack.introduction.startswith("[fake] introduction") and pack.summary.startswith("[fake] summary")
    assert pack.goals[0].text_fr.startswith("[fake] Expliquer")    # O11: made with the introduction
    assert pack.glossary[0].term_fr == "le Web"                    # kept
    later = study_store.pack_for(conn, conn.execute("SELECT sha256 FROM files WHERE id = ?", (second,)).fetchone()[0],
                                 "fake")
    assert later.summary.startswith("[fake] summary") and later.introduction
    # Sent: the products and the lectures ticked for them start again from nothing.
    assert len(asked) == 1 and page.parts == set() and lecture not in page.ticked
    window.close()


def test_all_products_of_a_subject_in_one_click(qapp, tmp_path, monkeypatch):
    # O7: every product the subject's lectures lack, without sending a file (what exists is skipped), after asking.
    conn = db.connect(":memory:")
    web = add_subject(conn, "Web")
    (tmp_path / "Web").mkdir()
    lecture = add_document(conn, web, "C1.html", "cours", [30, 20])
    analyzed(conn, lecture)
    (tmp_path / "Web" / "C1.html").write_text("<h1>Le Web</h1><p>HTTP et HTML.</p>", encoding="utf-8")
    sha = conn.execute("SELECT sha256 FROM files WHERE id = ?", (lecture,)).fetchone()[0]
    study_store.save_pack(conn, sha, study.StudyPack(summary="- le Web"), "fake", "")
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path, config=load_config(config_path), config_path=config_path)
    MADE.append(window)
    page = window.ai_page
    asked, answers = [], ["cancel", "subject"]
    monkeypatch.setattr("app.ui.ai_page.question",
                        lambda _parent, _title, _text, details, buttons, **_: asked.append(
                            [key for key, *_rest in buttons]) or answers.pop(0))
    made = []
    monkeypatch.setattr(window.study, "make_products", lambda items, languages, over_limit=False: made.append(
        [(row["id"], parts) for row, parts in items]))
    window.show_ai_page()
    assert page.all_button.isVisibleTo(page)
    page.all_products()                                            # Cancel: nothing
    page.all_products()
    assert asked[0] == ["subject", "all", "cancel"]
    assert made == [[(lecture, [part for part in study.PARTS if part != "summary"])]]
    window.close()


def test_products_made_already_are_skipped_or_made_again(qapp, tmp_path, monkeypatch):
    # I4 (the fourth round): before Start, the page says which chosen products exist already; "Skip what exists"
    # (the main answer) leaves them out, "Make it again" makes them again.
    conn = db.connect(":memory:")
    web = add_subject(conn, "Web")
    (tmp_path / "Web").mkdir()
    lecture = add_document(conn, web, "C1.html", "cours", [30, 20])
    analyzed(conn, lecture)
    (tmp_path / "Web" / "C1.html").write_text("<h1>Le Web</h1><p>HTTP et HTML.</p>", encoding="utf-8")
    sha = conn.execute("SELECT sha256 FROM files WHERE id = ?", (lecture,)).fetchone()[0]
    study_store.save_pack(conn, sha, study.StudyPack(goals=[study.Goal(text_fr="Expliquer le Web")]), "fake", "")
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path, config=load_config(config_path), config_path=config_path)
    MADE.append(window)
    page = window.ai_page
    asked, answers = [], ["skip", "again"]
    monkeypatch.setattr("app.ui.ai_page.question",
                        lambda _parent, _title, _text, details, buttons, **_: asked.append(details) or answers.pop(0))
    window.show_ai_page()
    page.tick_all(Qt.CheckState.Unchecked)

    def make(*parts: str) -> study.StudyPack:
        file_card(page, lecture).set_ticked(True)
        for part in parts:
            product_card(page, part).set_ticked(True)
        page.start()
        wait_until(qapp, lambda: not window.study.running and not window.study.product_queue)
        return study_store.pack_for(conn, sha, "fake")

    pack = make("before", "summary")                                     # "Skip what exists"
    assert "Before studying (1 lecture(s))" in asked[0]
    assert pack.goals[0].text_fr == "Expliquer le Web" and pack.summary.startswith("[fake] summary")
    pack = make("before")                                                # "Make it again"
    assert pack.goals[0].text_fr.startswith("[fake]") and pack.summary.startswith("[fake] summary")
    assert page.without_made([(window.ai_page.lectures[lecture], ["before", "glossary"])])[0][1] == ["glossary"]
    window.close()


def test_make_it_again_and_a_new_test_that_keeps_the_old_questions(qapp, tmp_path, monkeypatch):
    # I5 (the fourth round): "Make it again" beside a product replaces it; "New test": the AI sees the old
    # questions and writes different ones, which JOIN them (the user's answer); the old card keeps its reviews.
    conn = db.connect(":memory:")
    web = add_subject(conn, "Web")
    (tmp_path / "Web").mkdir()
    lecture = add_document(conn, web, "C1.html", "cours", [30, 20])
    (tmp_path / "Web" / "C1.html").write_text("<h1>Le Web</h1><p>HTTP et HTML.</p>", encoding="utf-8")
    sha = conn.execute("SELECT sha256 FROM files WHERE id = ?", (lecture,)).fetchone()[0]
    old_question = study.Question(section=1, kind="flashcard", question_fr="Qu'est-ce que HTTP ?",
                                  answer_fr="Un protocole")
    study_store.save_pack(conn, sha, study.StudyPack(goals=[study.Goal(text_fr="Expliquer le Web")],
                                                     questions=[old_question]), "fake", "")
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path, config=load_config(config_path), config_path=config_path)
    MADE.append(window)
    monkeypatch.setattr(study_control, "ask_first", lambda *arguments: True)
    # The cards follow a pack by the second it was saved: with the pretend AI two saves can share one second.
    seconds = iter(range(10, 60))
    monkeypatch.setattr(study_store, "_now", lambda: f"2026-11-19T10:00:{next(seconds)}")
    practice_store.sync(conn)
    (card,) = conn.execute("SELECT id FROM cards WHERE state != 'old'").fetchall()
    practice_store.record(conn, card["id"], True, practice.HAND, date(2026, 11, 19))
    before = tuple(conn.execute("SELECT step, due_date FROM cards WHERE id = ?", (card["id"],)).fetchone())
    # The buttons: beside each product on the lecture page, and "New test" beside "Practise".
    window.show_document(lecture)
    window.lecture_page.choose("overview")
    names = {button.objectName() for button in window.lecture_page.findChildren(QPushButton) if button.isVisibleTo(window)}
    assert {"again:before", "new_test"} <= names
    row = study_store.document(conn, lecture)
    window.study.make_again(row, "before")
    wait_until(qapp, lambda: not window.study.running)
    pack = study_store.pack_for(conn, sha, "fake")
    assert pack.goals[0].text_fr.startswith("[fake]") and [one.question_fr for one in pack.questions] == [
        "Qu'est-ce que HTTP ?"]
    window.study.make_again(row, "questions")
    wait_until(qapp, lambda: not window.study.running)
    assert "Qu'est-ce que HTTP ?" in window.analysis.provider.calls[-1]      # the AI saw the old question
    pack = study_store.pack_for(conn, sha, "fake")
    assert pack.questions[0].question_fr == "Qu'est-ce que HTTP ?" and len(pack.questions) > 1
    practice_store.sync(conn)
    assert tuple(conn.execute("SELECT step, due_date FROM cards WHERE id = ?", (card["id"],)).fetchone()) == before
    assert conn.execute("SELECT COUNT(*) FROM cards WHERE state != 'old'").fetchone()[0] == len(pack.questions)
    window.close()
