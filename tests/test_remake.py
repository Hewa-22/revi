"""Checks for R8 (round 3, PLAN.md point 30): every study product, or every analysis, made again in place with the AI,
model and effort chosen in Settings."""
import sqlite3
from datetime import date, datetime

import pytest

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPushButton

from app import analysis, analysis_store, backup, db, practice, practice_store, remake, scanner, study, study_store
from app.ai.provider import BadAnswer, Provider
from app.config import load_config
from app.ui import ask_analysis
from app.ui.main_window import MainWindow
from app.ui.remake_dialog import RemakeDialog
from tests.test_ai_products import lectures_only
from tests.test_planner import add_document, add_subject
from tests.test_study import wait_until
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)


class RealProvider(Provider):
    """Stands for Claude: a "real" provider whose answers are kept."""

    name = "claude"


@pytest.fixture
def lecture(tmp_path):
    (tmp_path / "Analyse").mkdir()
    (tmp_path / "Analyse" / "C1.html").write_text("<h1>Limites</h1><p>Les limites.</p>", encoding="utf-8")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    return conn, analysis_store.to_analyze(analysis_store.file_rows(conn)[0])


def answer_with(sections) -> analysis.Answer:
    """An analysis whose sections are (title, first page, last page)."""
    return analysis.check_answer({
        "documents": [{"source": 1, "document_type": "cours", "display_title_fr": "Cours 1",
                       "display_title_translated": "Lecture 1"}],
        "sections": [{"source": 1, "title_fr": title, "title_translated": title, "start_page": first,
                      "end_page": last, "est_minutes": 20, "difficulty": 2, "keywords_en": [], "keywords_fr": []}
                     for title, first, last in sections],
        "deadlines": [], "grading_rules": [], "activities": []})


def section_ids(conn, file_id: int) -> dict[str, int]:
    return {row["title_fr"]: row["id"] for row in conn.execute(
        "SELECT id, title_fr FROM sections WHERE file_id = ? AND status = 'ok'", (file_id,))}


def test_a_part_found_again_by_its_pages_keeps_your_progress(lecture):
    # R8: a new analysis (another AI, model or effort) may name a part another way: the same first and last page
    # find it again, when no other part has them on either side. For every new analysis, not only R8's.
    conn, file = lecture
    analysis_store.save_answer(conn, file, answer_with([("Introduction", 1, 2), ("Les limites", 3, 5),
                                                        ("Exercices", 6, 6), ("Annexe A", 7, 7),
                                                        ("Annexe B", 7, 7), ("Sans pages", None, None)]),
                               RealProvider(), "claude-sonnet-5-5")
    first = section_ids(conn, file.file_id)
    conn.execute("UPDATE sections SET studied_at = '2026-11-20T10:00:00' WHERE id = ?", (first["Les limites"],))
    analysis_store.save_answer(conn, file, answer_with([("Introduction", 1, 2), ("Limites d'une fonction", 3, 5),
                                                        ("Exercices résolus", 6, 6), ("Annexe", 7, 7),
                                                        ("Résumé", None, None)]),
                               RealProvider(), "claude-opus-5-5")
    second = section_ids(conn, file.file_id)
    assert second["Introduction"] == first["Introduction"]                   # the same title (as before)
    assert second["Limites d'une fonction"] == first["Les limites"]          # the same pages
    assert second["Exercices résolus"] == first["Exercices"]
    studied = conn.execute("SELECT studied_at FROM sections WHERE id = ?", (first["Les limites"],)).fetchone()[0]
    assert studied == "2026-11-20T10:00:00"                                   # your tick stays
    assert second["Annexe"] not in (first["Annexe A"], first["Annexe B"])    # two parts had pages 7 to 7: not sure
    assert second["Résumé"] != first["Sans pages"]                           # no pages: by its title only
    gone = {row["id"]: row["status"] for row in conn.execute("SELECT id, status FROM sections")}
    assert gone[first["Annexe A"]] == gone[first["Annexe B"]] == gone[first["Sans pages"]] == "removed"
    # Only the parts of the version before: a part that left earlier is not found again by its pages.
    analysis_store.save_answer(conn, file, answer_with([("Introduction", 1, 2), ("Appendice", 7, 7)]),
                               RealProvider(), "claude-opus-5-5")
    assert section_ids(conn, file.file_id)["Appendice"] == second["Annexe"]
    analysis_store.save_answer(conn, file, answer_with([("Introduction", 1, 2), ("Partie 7", 7, 7),
                                                        ("Limites", 3, 5)]), RealProvider(), "claude-opus-5-5")
    third = section_ids(conn, file.file_id)
    assert third["Partie 7"] == second["Annexe"] and third["Limites"] not in first.values()


def test_answered_questions_stay_when_the_questions_are_made_again():
    # R8 (the user's answer): new questions take the old ones' place, the answered ones stay, first; the same words
    # are not added twice.
    old = [study.Question(section=1, kind="flashcard", question_fr="Qu'est-ce que HTTP ?", answer_fr="Un protocole"),
           study.Question(section=1, kind="flashcard", question_fr="Qu'est-ce que HTML ?", answer_fr="Un langage")]
    new = [study.Question(section=1, kind="flashcard", question_fr="Qu'est-ce que  HTTP ?", answer_fr="Un protocole"),
           study.Question(section=2, kind="flashcard", question_fr="Qu'est-ce que CSS ?", answer_fr="Des styles")]
    kept = study.keep_answered(old, new, {("flashcard", analysis.plain("Qu'est-ce que HTTP ?"))})
    assert [question.question_fr for question in kept] == ["Qu'est-ce que HTTP ?", "Qu'est-ce que CSS ?"]


def test_made_again_the_answered_question_keeps_its_reviews(qapp, tmp_path, monkeypatch):
    # The products' queue (the AI page, R8's button): the AI sees the question you answered and writes others; that
    # question keeps its card and its reviews, the one never answered leaves practice.
    conn = db.connect(":memory:")
    web = add_subject(conn, "Web")
    (tmp_path / "Web").mkdir()
    lecture_id = add_document(conn, web, "C1.html", "cours", [30, 20])
    conn.execute("UPDATE files SET analysis = 'done', analysis_hash = sha256, analysis_provider = 'fake' WHERE id = ?",
                 (lecture_id,))
    (tmp_path / "Web" / "C1.html").write_text("<h1>Le Web</h1><p>HTTP et HTML.</p>", encoding="utf-8")
    sha = conn.execute("SELECT sha256 FROM files WHERE id = ?", (lecture_id,)).fetchone()[0]
    questions = [study.Question(section=1, kind="flashcard", question_fr="Qu'est-ce que HTTP ?",
                                answer_fr="Un protocole"),
                 study.Question(section=2, kind="flashcard", question_fr="Qu'est-ce que HTML ?",
                                answer_fr="Un langage")]
    seconds = iter(range(10, 60))
    monkeypatch.setattr(study_store, "_now", lambda: f"2026-11-30T10:00:{next(seconds)}")
    study_store.save_pack(conn, sha, study.StudyPack(questions=questions), "fake", "")
    practice_store.sync(conn)
    cards = {row["question"]: row["id"] for row in conn.execute("SELECT id, question FROM cards")}
    practice_store.record(conn, cards["Qu'est-ce que HTTP ?"], True, practice.HAND, date(2026, 11, 30))
    before = tuple(conn.execute("SELECT step, due_date FROM cards WHERE id = ?", (cards["Qu'est-ce que HTTP ?"],))
                   .fetchone())
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path, config=load_config(config_path), config_path=config_path)
    MADE.append(window)
    window.study.make_products([(study_store.document(conn, lecture_id), ["questions"])], ["en"])
    wait_until(qapp, lambda: not window.study.running and not window.study.product_queue)
    sent = window.analysis.provider.calls[-1]
    assert "Qu'est-ce que HTTP ?" in sent and "Qu'est-ce que HTML ?" not in sent
    pack = study_store.pack_for(conn, sha, "fake")
    assert pack.questions[0].question_fr == "Qu'est-ce que HTTP ?" and len(pack.questions) > 1
    assert all(question.question_fr != "Qu'est-ce que HTML ?" for question in pack.questions)
    practice_store.sync(conn)
    states = {row["id"]: row["state"] for row in conn.execute("SELECT id, state FROM cards")}
    assert states[cards["Qu'est-ce que HTTP ?"]] == "ok" and states[cards["Qu'est-ce que HTML ?"]] == "old"
    assert tuple(conn.execute("SELECT step, due_date FROM cards WHERE id = ?", (cards["Qu'est-ce que HTTP ?"],))
                 .fetchone()) == before
    window.close()


def test_a_file_analyzed_again_keeps_its_analysis_until_the_new_one(lecture):
    # R8b ("in place"): in the queue again, a file keeps its analysis (its AI and its time too); leaving the queue or
    # a failure gives it back. A file of the usual queue waits again or fails, as before.
    conn, file = lecture
    analysis_store.save_answer(conn, file, answer_with([("Limites", 1, 2)]), RealProvider(), "claude-sonnet-5-5")
    done = analysis_store.file_rows(conn)[0]
    sections = section_ids(conn, file.file_id)
    assert analysis_store.queue_again(conn, [file.file_id]) == [file.file_id]
    row = analysis_store.file_rows(conn)[0]
    assert analysis_store.state_of(row, "claude") == "queued" and row["analysis_note"] == analysis_store.AGAIN
    assert (row["analysis_provider"], row["analysis_at"]) == (done["analysis_provider"], done["analysis_at"])
    analysis_store.leave_queue(conn, [file.file_id])                     # "Stop all", "Remove", "Stop analysis"
    row = analysis_store.file_rows(conn)[0]
    assert analysis_store.state_of(row, "claude") == "done" and row["analysis_note"] is None
    assert row["analysis_at"] == done["analysis_at"]
    analysis_store.queue_again(conn, [file.file_id])
    analysis_store.set_failed(conn, [file.file_id], "claude", "unexpected answer")
    assert analysis_store.state_of(analysis_store.file_rows(conn)[0], "claude") == "done"
    assert section_ids(conn, file.file_id) == sections
    analysis_store.set_state(conn, [file.file_id], "queued")
    assert analysis_store.queue_again(conn, [file.file_id]) == []      # only a file analyzed for its content now
    analysis_store.leave_queue(conn, [file.file_id])
    assert analysis_store.state_of(analysis_store.file_rows(conn)[0], "claude") == "waiting"
    analysis_store.set_state(conn, [file.file_id], "queued")
    analysis_store.set_failed(conn, [file.file_id], "claude", "unexpected answer")
    assert analysis_store.state_of(analysis_store.file_rows(conn)[0], "claude") == "failed"


def test_the_copies_of_a_content_take_its_new_analysis(lecture, tmp_path):
    # R8b: one file of each content is sent; the copies analyzed before take its new answer, with no call.
    conn, file = lecture
    analysis_store.save_answer(conn, file, answer_with([("Limites", 1, 2)]), RealProvider(), "claude-sonnet-5-5")
    (tmp_path / "Physique").mkdir()
    (tmp_path / "Physique" / "copie.html").write_bytes((tmp_path / "Analyse" / "C1.html").read_bytes())
    scanner.scan(conn, tmp_path)
    copy = next(row for row in analysis_store.file_rows(conn) if row["rel_path"] == "Physique/copie.html")
    assert analysis_store.reuse_known_results(conn, [copy]) == 1
    analysis_store.queue_again(conn, [file.file_id])
    analysis_store.save_answer(conn, file, answer_with([("Limites", 1, 2), ("Continuité", 3, 4)]), RealProvider(),
                               "claude-opus-5-5")
    assert set(section_ids(conn, copy["id"])) == {"Limites", "Continuité"}
    assert analysis_store.state_of(analysis_store.file_rows(conn, [copy["id"]])[0], "claude") == "done"


def test_analyzed_again_its_products_wait_and_a_start_asks_nothing(qapp, tmp_path, monkeypatch):
    # R8b: a lecture analyzed again: its products kept for after its analysis wait for the new one ("Both"); after a
    # start the files analyzed again go on with no question; "Stop analysis" and a failure keep the analysis.
    lectures_only(monkeypatch)
    conn = db.connect(":memory:")
    (tmp_path / "Web").mkdir()
    for name in ("C1", "C2"):
        (tmp_path / "Web" / f"{name}.html").write_text(f"<h1>{name}</h1><h2>HTTP</h2><p>Le Web.</p>", encoding="utf-8")
    scanner.scan(conn, tmp_path)
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path, config=load_config(config_path), config_path=config_path)
    MADE.append(window)
    control, provider = window.analysis, window.analysis.provider
    control.queue(control.rows())
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    first, second = [row["id"] for row in control.rows()]
    sha = control.rows([first])[0]["sha256"]
    calls = len(provider.purposes)
    study_store.add_pending(conn, first, ["summary"], ["en"])
    assert control.queue_again(control.rows([first])) == 1
    assert study_store.pending_list(conn)[0][3] is False                # "after its analysis", not "next days"
    wait_until(qapp, lambda: study_store.pack_for(conn, sha, "fake") is not None and not window.study.running)
    assert provider.purposes[calls:] == ["analysis", "study"]           # the new analysis first, then the product
    # The queue card says it; after a start nothing is asked about it (only the usual queue's files).
    asked = []
    monkeypatch.setattr(ask_analysis, "ask_resume", lambda _parent, count: asked.append(count) or False)
    analysis_store.queue_again(conn, [first])
    analysis_store.set_state(conn, [second], "queued")
    window.ai_page.refresh_queue()
    lines = [one.text() for one in window.ai_page.queue_card.findChildren(QLabel)
             if one.isVisibleTo(window.ai_page.queue_card)]
    assert any(line.startswith("Analysis again") for line in lines)
    control.old_queue_checked = False                                     # as at a start
    control.check_old_queue()
    assert asked == [1]
    assert [control.state(row) for row in control.rows()] == ["queued", "waiting"]
    control.stop()                                                        # "Stop analysis": it keeps its analysis
    assert control.state(control.rows([first])[0]) == "done"
    provider.fail_next = BadAnswer("not the expected form")
    control.queue_again(control.rows([first]))
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    row = control.rows([first])[0]
    assert control.state(row) == "done" and row["analysis_note"] is None   # failed: the analysis it had stays
    window.close()


def test_the_same_ai_and_model_and_the_days():
    assert remake.same_maker("claude", "claude-opus-5-5", "claude", "opus")
    assert not remake.same_maker("claude", "claude-sonnet-5-5", "claude", "opus")
    assert not remake.same_maker("chatgpt", "gpt-6.1-sol", "claude", "opus")
    assert remake.same_maker("chatgpt", "gpt-6.1-sol", "chatgpt", "")   # the tool's own choice: by the AI alone
    assert remake.days_for(0, 15, 15) == 0 and remake.days_for(10, 15, 15) == 1
    assert remake.days_for(260, 15, 15) == 18 and remake.days_for(30, 0, 15) == 2


def test_the_copy_of_the_database_stays(tmp_path):
    # The user's answer: a copy before anything is made again, beside the daily copies, kept until you delete it.
    conn = db.connect(":memory:")
    add_subject(conn, "Web")
    folder = tmp_path / "backups"
    copy = remake.copy_database(conn, folder, datetime(2026, 11, 30, 22, 45, 7))
    assert copy.name == "study.before-again-2026-11-30-224507.db" and not list(folder.glob("*.part"))
    other = sqlite3.connect(copy)
    assert other.execute("SELECT name FROM subjects").fetchall() == [("Web",)]
    other.close()
    for day in ("2026-11-29", "2026-11-30"):
        (folder / f"study-{day}.db").write_bytes(b"")
    backup._keep_last(folder, 1)                                       # the daily copies' cleaning
    assert copy.exists() and not (folder / "study-2026-11-29.db").exists()


def test_what_is_left_out_and_one_file_of_each_content(lecture, tmp_path):
    # "Leave out what the same AI and model made already"; a copy of a content takes its answer (not sent twice).
    conn, file = lecture
    analysis_store.save_answer(conn, file, answer_with([("Limites", 1, 2)]), RealProvider(), "claude-sonnet-5-5")
    (tmp_path / "Physique").mkdir()
    (tmp_path / "Physique" / "copie.html").write_bytes((tmp_path / "Analyse" / "C1.html").read_bytes())
    scanner.scan(conn, tmp_path)
    analysis_store.reuse_known_results(conn, [row for row in analysis_store.file_rows(conn)
                                              if row["rel_path"] == "Physique/copie.html"])
    rows = analysis_store.file_rows(conn)

    def state(row):
        return analysis_store.state_of(row, "claude")

    assert remake.files_again(conn, rows, state, "", "claude", "sonnet", True) == ([], 2, 0)
    chosen, same, waiting = remake.files_again(conn, rows, state, "", "claude", "opus", True)
    assert [row["id"] for row in chosen] == [file.file_id] and (same, waiting) == (0, 0)
    assert remake.files_again(conn, rows, state, "Physique", "claude", "opus", True)[0][0]["subject"] == "Physique"
    # The products: the ones a lecture has; by their maker; the ones waiting already.
    web = add_subject(conn, "Web")
    lecture_id = add_document(conn, web, "C2.html", "cours", [30])
    sha = conn.execute("SELECT sha256 FROM files WHERE id = ?", (lecture_id,)).fetchone()[0]
    study_store.save_pack(conn, sha, study.StudyPack(summary="- le Web", glossary=[study.Term(term_fr="le Web")]),
                          "claude", "claude-sonnet-5-5")
    study_store.save_pack(conn, sha, study.StudyPack(summary="- le Web", glossary=[study.Term(term_fr="le Web")]),
                          "claude", "claude-opus-5-5", ["glossary"])
    chosen, same, waiting = remake.products_again(conn, "Web", "claude", "claude", "opus", True, {})
    assert [(row["id"], parts) for row, parts in chosen] == [(lecture_id, ["summary"])] and (same, waiting) == (1, 0)
    chosen, same, waiting = remake.products_again(conn, "", "claude", "claude", "opus", False, {sha: {"summary"}})
    assert [(row["id"], parts) for row, parts in chosen] == [(lecture_id, ["glossary"])] and (same, waiting) == (0, 1)


def remake_window(qapp, tmp_path, monkeypatch):
    """A window with two lectures analyzed by the pretend AI, each with a summary and questions."""
    lectures_only(monkeypatch)
    conn = db.connect(":memory:")
    (tmp_path / "Web").mkdir()
    for name in ("C1", "C2"):
        (tmp_path / "Web" / f"{name}.html").write_text(f"<h1>{name}</h1><h2>HTTP</h2><p>Le Web.</p>", encoding="utf-8")
    scanner.scan(conn, tmp_path)
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path, config=load_config(config_path), config_path=config_path)
    MADE.append(window)
    window.analysis.queue(window.analysis.rows())
    wait_until(qapp, lambda: window.analysis.thread is None and not window.analysis.queued_count())
    rows = [study_store.document(conn, row["id"]) for row in window.analysis.rows()]
    window.study.make_products([(row, ["summary", "questions"]) for row in rows], ["en"])
    wait_until(qapp, lambda: not window.study.running and not window.study.product_queue)
    return conn, window


def answer_with_choices(window, what: str, leave_out: bool, seen: list, yes: bool = True) -> None:
    """The window's answer: its choices, what it said, and "Make again" (or "Cancel")."""
    def ask(dialog):
        assert dialog.findChild(QPushButton, "remake_cancel").isDefault()        # Enter and Esc send nothing
        assert not dialog.make_button.isDefault() and not dialog.make_button.autoDefault()
        dialog.what_buttons[what].setChecked(True)
        dialog.leave_out.setChecked(leave_out)
        seen.append((dialog.text(), dialog.make_button.isEnabled()))
        return yes

    window.remake.ask = ask


def test_the_window_grows_with_its_lines_but_stays_on_the_screen(qapp):
    # A choice that adds lines makes the window taller: nothing is cut (the batch of checks saw the last lines cut);
    # never taller than the screen: then the lines scroll (in Arabic "Both" was taller than a 175 % screen).
    said = {"products": (["The products"], ["A line."], True),
            "analyses": (["The analyses"], ["A long line that wraps in the window, again and again. " * 3] * 3, True),
            "both": (["Both"], ["A long line that wraps in the window, again and again. " * 3] * 60, True)}
    dialog = RemakeDialog(["Web"], lambda what, _subject, _leave_out: said[what])
    dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    dialog.show()
    qapp.processEvents()
    small = dialog.height()
    dialog.what_buttons["analyses"].setChecked(True)
    qapp.processEvents()
    area = dialog.facts_area
    assert dialog.height() > small and area.verticalScrollBar().maximum() == 0   # all of it, with no scrolling
    assert area.geometry().bottom() < dialog.make_button.geometry().top()
    dialog.what_buttons["both"].setChecked(True)
    qapp.processEvents()
    room = dialog.screen().availableGeometry().height()
    assert dialog.height() < room and area.verticalScrollBar().maximum() > 0
    assert dialog.make_button.geometry().bottom() < dialog.height()
    dialog.close()
    dialog.deleteLater()


def test_nothing_to_make_again(qapp):
    dialog = RemakeDialog([], lambda _what, _subject, _leave_out: (["Nothing to make again."], [], False))
    assert not dialog.make_button.isEnabled() and dialog.text().startswith("Nothing to make again.")
    dialog.deleteLater()


def test_every_product_made_again_from_settings(qapp, tmp_path, monkeypatch):
    # R8c: the button under the groups' AI, model and effort; its window says what is made again, what changes, the
    # calls and the days; a copy first; nothing waiting is made twice.
    conn, window = remake_window(qapp, tmp_path, monkeypatch)
    backups = tmp_path / "data" / "backups"
    shown = []
    window.remake.done.connect(shown.append)
    button = window.settings_page.findChild(QPushButton, "remake")
    assert button.text() == "Make everything again…" and button.isVisibleTo(window.settings_page)
    seen = []
    answer_with_choices(window, "products", True, seen, yes=False)
    button.click()                                                    # the pretend AI made them all: left out
    text, possible = seen[-1]
    assert not possible and "Nothing to make again" in text and "Left out: 4 product(s) made with the same AI" in text
    answer_with_choices(window, "products", False, seen, yes=False)
    button.click()                                                    # Cancel: nothing at all
    text, possible = seen[-1]
    assert possible and "The products of 2 lecture(s) (4 product(s))" in text
    assert "Practice questions: the ones you answered stay" in text and "A copy of your data" in text
    assert "About 2 AI call(s) with Fake AI (test): at 15 a day, about 1 day(s)." in text
    assert not backups.exists() and not window.study.product_queue
    first = window.analysis.rows()[0]["id"]
    study_store.add_pending(conn, first, ["summary"], ["en"])         # waits for the next days already
    calls = len(window.analysis.provider.purposes)
    answer_with_choices(window, "products", False, seen)
    button.click()
    text, _possible = seen[-1]
    assert "(3 product(s))" in text and "Left out: 1 product(s) waiting in the AI page's queue already." in text
    copies = list(backups.glob("study.before-again-*.db"))
    assert len(copies) == 1 and copies[0].name in shown[-1] and "the products of 2 lecture(s)" in shown[-1]
    wait_until(qapp, lambda: not window.study.running and not window.study.product_queue
               and not study_store.pending_count(conn))
    assert window.analysis.provider.purposes[calls:].count("study") == 3   # the kept one, then both lectures
    window.close()


def test_both_the_analyses_then_the_products_over_the_days(qapp, tmp_path, monkeypatch):
    # "Both": the analyses first, then each lecture's products after its new analysis; past the day's calls they
    # wait for the next days.
    conn, window = remake_window(qapp, tmp_path, monkeypatch)
    control = window.analysis
    control.max_calls = 1                                             # today's one call is used already
    seen = []
    answer_with_choices(window, "both", False, seen)
    calls = len(control.provider.purposes)
    window.settings_page.findChild(QPushButton, "remake").click()
    text, _possible = seen[-1]
    assert "The analyses of 2 file(s)" in text and "The products of 2 lecture(s)" in text
    assert "Each lecture's products are made after its new analysis." in text
    assert "A part found again (the same title, or the same pages) keeps your ticks" in text
    assert "About 3 AI call(s) with Fake AI (test): at 1 a day, about 3 day(s)." in text   # one call for both files
    qapp.processEvents()
    assert control.queued_count() == 2 and len(control.provider.purposes) == calls   # nothing sent today
    assert [analyzed for *_rest, analyzed in study_store.pending_list(conn)] == [False, False]
    control.max_calls = 15                                            # the next day
    control.start()
    wait_until(qapp, lambda: control.thread is None and not control.queued_count() and not window.study.running
               and not study_store.pending_count(conn) and not window.study.product_queue)
    assert control.provider.purposes[calls:] == ["analysis", "study", "study"]
    window.close()
