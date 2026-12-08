"""Checks for stage 5's AI requests: Q1 a long lecture's products in pieces, then joined; Q2 two efforts (the
analysis, the study help); Q5 a part's explanation with its pages as pictures; Q6 your own lines for each kind of
request. All with the pretend AI (no real call)."""
import pymupdf
import pytest
from PySide6.QtWidgets import QComboBox, QPushButton

from app import (ai, analysis, analysis_store, config, db, extract, i18n, own_lines, read, scanner, study,
                 study_store)
from app.ai.claude_cli import THINKING_TOKENS, ClaudeCliProvider
from app.ai.fake import FakeProvider
from app.ai.provider import NotAvailable
from app.ui import study_control
from app.ui.main_window import MainWindow
from app.ui.study_control import StudyThread
from tests.test_settings_page import make_window, on_disk
from tests.test_study import Answers, wait_until
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

SECTIONS = [{"source": 1, "title_fr": title, "title_translated": title, "start_page": start, "end_page": start + 1,
             "est_minutes": 30, "difficulty": 2, "keywords_en": [], "keywords_fr": []}
            for title, start in (("Partie A", 1), ("Partie B", 3), ("Partie C", 5))]
SMALL_CALL = 11_000   # a pretend AI whose calls hold 1,000 characters of a lecture (study.PIECE_ROOM: 10,000)


@pytest.fixture
def long_lecture(tmp_path, monkeypatch):
    """Analyse with one 6-page lecture (about 450 characters a page) and its 3 parts (pages 1, 3 and 5): longer than
    one call of a pretend AI with SMALL_CALL. Returns (conn, Etudes, file id)."""
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    (tmp_path / "Analyse").mkdir()
    path = tmp_path / "Analyse" / "C1.pdf"
    document = pymupdf.open()
    for number in range(1, 7):
        page = document.new_page()
        for line in range(6):
            page.insert_text((72, 72 + 20 * line), f"Page {number}, ligne {line} : " + "la limite " * 5, fontsize=10)
    document.save(path)
    document.close()
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    row = analysis_store.file_rows(conn)[0]
    answer = {"documents": [{"source": 1, "document_type": "cours", "display_title_fr": "Cours 1",
                             "display_title_translated": "Lecture 1"}],
              "sections": SECTIONS, "deadlines": [], "grading_rules": [], "activities": []}
    analysis_store.save_answer(conn, analysis_store.to_analyze(row), analysis.check_answer(answer), FakeProvider(),
                               "fake")
    with conn:   # measured, as a search for files does
        conn.execute("UPDATE files SET text_chars = ?, text_hash = sha256 WHERE id = ?",
                     (len(extract.extract(path).text), row["id"]))
    return conn, tmp_path, row["id"]


# ----- Q1, long lectures -----

def test_a_long_text_is_cut_into_pieces_between_pages():
    pages = "".join(f"=== Page {number} ===\n" + "x" * 380 + "\n" for number in range(1, 9))   # 8 pages of 400
    pieces = study.split_text(pages, 1_000, starts={1, 4, 7})
    assert len(pieces) == 4 and all(len(piece.text) <= 1_000 for piece in pieces)   # as few as fit: 3,200 / 1,000
    assert [(piece.first, piece.last) for piece in pieces] == [(1, 2), (3, 4), (5, 6), (7, 8)]
    assert "".join(piece.text for piece in pieces) == pages            # nothing lost, nothing twice
    # A section's first page a little before the cut is where it cuts (pages of about 100 characters).
    small = "".join(f"=== Page {number} ===\n" + "x" * 84 + "\n" for number in range(1, 31))
    assert [(piece.first, piece.last) for piece in study.split_text(small, 1_300)] == [(1, 10), (11, 20), (21, 30)]
    pieces = study.split_text(small, 1_300, starts={1, 10, 21})
    assert [(piece.first, piece.last) for piece in pieces] == [(1, 9), (10, 20), (21, 30)]
    # The batch of stage 5: early cuts at the parts' starts made the user's longest lecture 5 pieces when the question
    # said 4; a cut that is not needed is made only when the rest still fits in the pieces left.
    pages_of_110 = "".join(f"=== Page {number} ===\n" + "x" * 94 + "\n" for number in range(1, 37))   # 3,987
    pieces = study.split_text(pages_of_110, 1_000, starts={1, 9, 17, 25})
    assert [(piece.first, piece.last) for piece in pieces] == [(1, 9), (10, 18), (19, 27), (28, 36)]
    assert len(pieces) == study.pack_calls(len(pages_of_110), 11_000)
    # A page longer than the room left (the longest lecture had one): the cut goes inside it, at a line (else between
    # two words).
    big_page = "=== Page 1 ===\n" + "a" * 850 + "\n=== Page 2 ===\n" + ("b" * 49 + " " + "b" * 49 + "\n") * 20 + \
        "=== Page 3 ===\n" + "c" * 900 + "\n"
    pieces = study.split_text(big_page, 1_000)
    assert len(pieces) == study.pack_calls(len(big_page), 11_000) == 4 and all(len(piece.text) <= 1_000
                                                                              for piece in pieces)
    assert "".join(piece.text for piece in pieces) == big_page and [piece.first for piece in pieces] == [1, 2, 2, 2]
    assert all(piece.text.startswith(("=== Page", "b")) and piece.text[-1] in "\n " for piece in pieces[:3])
    # A text without page marks (a web page) is cut between paragraphs; a page longer than a call, at a line.
    plain_text = "\n\n".join("Paragraphe " + "y" * 300 for _ in range(6))
    pieces = study.split_text(plain_text, 1_000)
    assert len(pieces) == 2 and "".join(piece.text for piece in pieces) == plain_text and pieces[0].first == 0
    huge = "=== Page 1 ===\n" + ("z" * 99 + "\n") * 30                 # 3,015 characters on one page
    pieces = study.split_text(huge, 1_000)
    assert len(pieces) == 4 and all(len(piece.text) <= 1_000 for piece in pieces) and "".join(
        piece.text for piece in pieces) == huge
    assert study.split_text("court", 1_000)[0].text == "court"
    assert study.pack_calls(3_200, 11_000) == 4 and study.pack_calls(500, 150_000) == 1


def test_each_piece_says_which_part_it_holds():
    text = "".join(f"=== Page {number} ===\n" + "x" * 380 + "\n" for number in range(1, 7))
    pieces = study.pack_pieces("Analyse", "Cours 1", text, [(1, "Partie A"), (2, "Partie B"), (3, "Partie C")],
                               SMALL_CALL, "\n=== Questions the student already has ===", {1: 1, 2: 3, 3: 5})
    assert [held for _text, held in pieces] == [[1], [2], [3]]
    first, _held = pieces[0]
    assert "Sections of the lecture:\n1. Partie A\n2. Partie B\n3. Partie C" in first   # every piece lists them all
    assert "This call holds part 1 of 3 of the lecture's text (pages 1 to 2): its sections 1." in first
    assert "=== The lecture (part 1 of 3) ===" in first and first.endswith("already has ===")
    assert "=== Page 3 ===" not in first and "=== Page 3 ===" in pieces[1][0]
    # A piece that starts inside a part holds that part too (its end is in it).
    inside = study.pack_pieces("Analyse", "Cours 1", text, [(1, "Partie A"), (2, "Partie B")], SMALL_CALL, "",
                               {1: 1, 2: 4})
    assert [held for _text, held in inside] == [[1], [1, 2], [2]]
    short = study.pack_pieces("Analyse", "Cours 1", "court", [(1, "Partie A")], 150_000)
    assert short == [(study.pack_text("Analyse", "Cours 1", "court", [(1, "Partie A")], 150_000), [])]   # as before


def test_a_pieces_request_and_the_joined_pack():
    instructions = study.pack_instructions("en", ["before", "glossary"], ["en"], piece=(2, 3))
    assert "The lecture is long: this call holds one part" in instructions and "introduction:" not in instructions
    assert "2 to 4 learning goals" in instructions and "the 4 to 10 most important" in instructions
    assert "introduction" not in study.pack_schema("en", ["before"], ["en"], piece=(2, 3))["properties"]
    assert "introduction" in study.pack_schema("en", ["before"], ["en"], piece=(1, 3))["properties"]
    assert study.pack_instructions("en", piece=(1, 1)) == study.pack_instructions("en")   # one call: as before
    question = study.Question(section=1, kind="flashcard", question_fr="Q", answer_fr="A")
    packs = [study.StudyPack(introduction="Intro", summary="### English\n\n#### 1. A\n- a (p. 1)\n\n### Arabic\n\n- أ",
                             goals=[study.Goal(text_fr="Calculer", section=1)],
                             glossary=[study.Term(term_fr="limite")], questions=[question], no_formulas=True),
             study.StudyPack(summary="### English\n\n#### 2. B\n- b (p. 3)\n\n### العربية\n\n- ب",
                             goals=[study.Goal(text_fr="Calculer", section=2), study.Goal(text_fr="Montrer")],
                             glossary=[study.Term(term_fr="Limite"), study.Term(term_fr="dérivée")],
                             questions=[question], formulas=[study.Formula(section=2, name_fr="f", formula="x")])]
    joined = study.join_packs(packs, ["en", "ar"])
    assert joined.introduction == "Intro"
    assert joined.summary == "### English\n\n#### 1. A\n- a (p. 1)\n\n#### 2. B\n- b (p. 3)\n\n### Arabic\n\n- أ\n\n- ب"
    assert [goal.text_fr for goal in joined.goals] == ["Calculer", "Montrer"]          # once each
    assert [term.term_fr for term in joined.glossary] == ["limite", "dérivée"]
    assert len(joined.questions) == 2 and len(joined.formulas) == 1 and not joined.no_formulas
    assert study.join_packs([packs[0]], ["en"]) is packs[0]
    assert study.join_packs([study.StudyPack(summary="a"), study.StudyPack(summary="b")], ["en"]).summary == "a\n\nb"


def test_a_long_lectures_products_are_made_in_pieces(qapp, long_lecture, monkeypatch):
    conn, etudes, file_id = long_lecture
    answers = Answers(monkeypatch, yes=True)
    details = []
    monkeypatch.setattr(study_control, "ask_first",
                        lambda parent, title, text, detail, yes, no: details.append(detail) or answers(
                            parent, title, text, detail, yes, no))
    provider = FakeProvider(max_chars_per_call=SMALL_CALL)
    window = MainWindow(conn, etudes, provider=provider)
    MADE.append(window)
    row = study_store.document(conn, file_id)
    assert window.study.pack_calls(row) == 3
    window.study.make_again(row, "questions")
    assert details[-1].startswith("3 AI call(s)")                     # said before asking
    wait_until(qapp, lambda: not window.study.running)
    assert len(provider.calls) == 3
    assert [f"part {number} of 3" in text for number, text in enumerate(provider.calls, start=1)] == [True] * 3
    pack = study_store.pack_for(conn, row["sha256"], "fake")
    assert {question.section for question in pack.questions} == {1, 2, 3}   # each piece's, on its own parts
    calls = conn.execute("SELECT outcome FROM ai_calls WHERE detail = 'study pack'").fetchall()
    assert [call["outcome"] for call in calls] == ["ok"] * 3          # each piece counts in the daily limit
    # The AI page counts them too.
    assert window.ai_page._products_calls([(row, ["summary"])]) == 3


def test_a_try_again_makes_only_the_pieces_left(qapp, long_lecture):
    conn, etudes, file_id = long_lecture
    provider = FakeProvider(max_chars_per_call=SMALL_CALL)
    window = MainWindow(conn, etudes, provider=provider)
    MADE.append(window)
    row = study_store.document(conn, file_id)
    request = window.study._pack_request(row, window.study.lecture(row), ["questions"], ["en"], "en",
                                         {"parts": ["questions"]})
    provider.fail_on_call = {2: NotAvailable("offline")}
    done = []
    thread = StudyThread(request, provider)
    thread.request_done.connect(lambda request, reply, error: done.append(error))
    thread.run()                                                       # here, not in a thread: the test waits
    assert isinstance(done[-1], NotAvailable) and list(request.made) == [1] and len(provider.calls) == 2
    assert [reply is not None for _chars, reply in request.calls] == [True, False]
    request.calls = []
    thread.run()                                                       # after the pause: pieces 2 and 3 only
    assert done[-1] is None and len(provider.calls) == 4 and sorted(request.made) == [1, 2, 3]
    assert len(request.result.questions) == len(request.made[1].questions) * 3


# ----- Q2, two efforts -----

def test_claude_has_an_effort_for_the_analysis_and_one_for_the_study_help(tmp_path):
    claude = ai.get_provider({"ai": {"provider": "claude", "claude": {"model": "sonnet", "effort": "low"}}})
    assert (claude.effort, claude.study_effort) == ("low", "high")    # a config.json made before: high
    assert config.DEFAULTS["ai"]["claude"]["study_effort"] == "high"
    provider = ClaudeCliProvider({"effort": "medium", "study_effort": "low"}, tmp_path, command=["claude"])
    assert provider.effort_for("analysis") == "medium" and provider.effort_for("study") == "low"
    command = provider.build_command("RULES", {"type": "object"}, effort=provider.effort_for("study"))
    assert command[command.index("--effort") + 1] == "low"
    assert provider.build_command("RULES", {})[provider.build_command("RULES", {}).index("--effort") + 1] == "medium"
    # The estimate counts the thinking of each call's effort (a guess per effort, the same for every call).
    provider.study_effort = "high"
    plain_estimate = provider.estimate(35_000, 1_000)
    study_estimate = provider.estimate(35_000, 1_000, "study")
    assert study_estimate.tokens - plain_estimate.tokens == THINKING_TOKENS["high"] - THINKING_TOKENS["medium"]
    assert FakeProvider().estimate(35_000, 1_000, "study") == FakeProvider().estimate(35_000, 1_000)


def test_each_request_says_its_purpose(qapp, long_lecture, monkeypatch):
    conn, etudes, file_id = long_lecture
    Answers(monkeypatch, yes=True)
    provider = FakeProvider()
    window = MainWindow(conn, etudes, provider=provider)
    MADE.append(window)
    row = study_store.document(conn, file_id)
    section = study_store.sections_of(conn, file_id)[0]
    window.study.explain_again(row, section, "en")
    wait_until(qapp, lambda: not window.study.running)
    window.study.summarize_part(row, section, "en")
    wait_until(qapp, lambda: not window.study.running)
    window.study.make_again(row, "summary")
    wait_until(qapp, lambda: not window.study.running)
    window.study.translate_titles("en")
    wait_until(qapp, lambda: not window.study.running and not window.study.translations)
    assert provider.purposes == ["study", "study", "study", "analysis"]


def test_the_study_effort_in_settings(qapp, tmp_path):
    conn = db.connect(":memory:")
    window = make_window(conn, tmp_path)
    page = window.settings_page
    window.analysis.provider = ClaudeCliProvider({}, tmp_path, command=["claude"])
    box = next(box for box in page.findChildren(QComboBox, "study_effort") if box.isVisibleTo(page))
    assert box.currentData() == "high"
    box.setCurrentIndex(box.findData("medium"))
    assert window.config["ai"]["claude"]["study_effort"] == "medium" and window.analysis.provider.study_effort == \
        "medium"
    assert window.analysis.provider.effort == "low"                    # the analysis keeps its own
    window.close()


# ----- Q5, a part's pages as pictures -----

def test_the_pages_of_a_part_drawn_as_pictures(tmp_path):
    assert study.explain_pages(4, 9) == [4, 5, 6, 7, 8, 9] and study.explain_pages(4, 12) == [4, 5, 6, 7, 8, 9]
    assert study.explain_pages(5, None) == [5] and study.explain_pages(None, 3) == [] and study.explain_pages(5, 2) == [5]
    document = pymupdf.open()
    for _ in range(4):
        document.new_page()
    document.save(tmp_path / "C1.pdf")
    document.close()
    names, count = read.save_page_images(tmp_path / "C1.pdf", tmp_path, 6, [2, 3, 9])
    assert names == ["page-02.png", "page-03.png"] and count == 4 and (tmp_path / "page-03.png").is_file()
    assert read.save_page_images(tmp_path / "C1.pdf", tmp_path, 2)[0] == ["page-01.png", "page-02.png"]   # as before
    text = study.pictures_text(["page-02.png", "page-03.png"], [2, 3])
    assert "pages 2 to 3" in text and "page-02.png, page-03.png" in text and "Read tool" in text


def test_a_parts_explanation_sends_its_pages_as_pictures(qapp, long_lecture, monkeypatch):
    conn, etudes, file_id = long_lecture
    details = []
    monkeypatch.setattr(study_control, "ask_first",
                        lambda parent, title, text, detail, yes, no: details.append(detail) or True)
    provider = FakeProvider()
    window = MainWindow(conn, etudes, provider=provider)
    MADE.append(window)
    row = study_store.document(conn, file_id)
    second = study_store.sections_of(conn, file_id)[1]               # pages 3 and 4
    folders = []
    monkeypatch.setattr(study_control.tempfile, "mkdtemp", lambda prefix: folders.append(
        str(etudes / f"pictures{len(folders)}")) or (etudes / f"pictures{len(folders) - 1}").mkdir() or folders[-1])
    window.study.explain_again(row, second, "en")
    assert i18n.t("study_with_pictures", count=2) in details[-1]
    wait_until(qapp, lambda: not window.study.running)
    assert provider.image_calls == [["page-03.png", "page-04.png"]] and provider.purposes == ["study"]
    assert "The section's pages 3 to 4 as pictures" in provider.calls[-1]
    assert not any((etudes / f"pictures{number}").exists() for number in range(len(folders)))   # removed after
    assert study_store.explanation_for(conn, second["id"], "en", "fake")
    # Pages that cannot be drawn: the explanation has its text only.
    monkeypatch.setattr(study_control.reading.Reader, "images",
                        lambda self, *arguments: (_ for _ in ()).throw(study_control.reading.ReadFailed("no")))
    window.study.explain_again(row, second, "fr")
    wait_until(qapp, lambda: not window.study.running)
    assert len(provider.image_calls) == 1 and "as pictures" not in provider.calls[-1]
    assert study_store.explanation_for(conn, second["id"], "fr", "fake")
    # A part's summary (J8) gets no pictures (the user's answer: only the explanation).
    window.study.summarize_part(row, second, "en")
    wait_until(qapp, lambda: not window.study.running)
    assert len(provider.image_calls) == 1


# ----- Q6, your own lines -----

def test_your_lines_follow_the_apps_message():
    assert set(config.DEFAULTS["ai"]["own_lines"]) == set(own_lines.KINDS)
    settings = {"own_lines": {"explain": "  Plus d'exemples.  ", "pack": "x" * 5_000}}
    assert own_lines.with_own_lines("RULES", settings, "titles") == "RULES"           # none for this kind
    explained = own_lines.with_own_lines("RULES", settings, "explain")
    assert explained.startswith("RULES\n\nThe student's own wishes") and explained.endswith("\nPlus d'exemples.")
    assert len(own_lines.lines_of(settings, "pack")) == own_lines.MAX_CHARS            # kept short
    assert own_lines.lines_of(None, "pack") == "" and own_lines.lines_of({"own_lines": "?"}, "pack") == ""


def test_each_kind_of_request_sends_your_lines(qapp, long_lecture, monkeypatch):
    conn, etudes, file_id = long_lecture
    Answers(monkeypatch, yes=True)
    provider = FakeProvider()
    window = MainWindow(conn, etudes, provider=provider)
    MADE.append(window)
    lines = window.config["ai"]["own_lines"]
    lines.update({kind: f"[{kind}] mes lignes" for kind in own_lines.KINDS})
    row = study_store.document(conn, file_id)
    section = study_store.sections_of(conn, file_id)[0]
    window.study.explain_again(row, section, "en")
    wait_until(qapp, lambda: not window.study.running)
    window.study.make_again(row, "summary")
    wait_until(qapp, lambda: not window.study.running)
    window.study.summarize_part(row, section, "en")
    wait_until(qapp, lambda: not window.study.running)
    window.study.translate_titles("en")
    wait_until(qapp, lambda: not window.study.running and not window.study.translations)
    kinds = ["explain", "pack", "part_summary", "titles"]
    assert [instructions.endswith(f"\n[{kind}] mes lignes") for kind, instructions in zip(kinds, provider.instructions)]\
        == [True] * 4
    # The analysis too.
    analysis_store.set_state(conn, [file_id], None)
    with conn:
        conn.execute("UPDATE files SET analysis = NULL, analysis_hash = NULL WHERE id = ?", (file_id,))
    window.analysis.queue(window.analysis.rows([file_id]))
    wait_until(qapp, lambda: window.analysis.thread is None and not window.analysis.queued_count())
    assert provider.instructions[-1].endswith("\n[analysis] mes lignes")


def test_your_lines_in_settings(qapp, tmp_path):
    conn = db.connect(":memory:")
    window = make_window(conn, tmp_path)
    page = window.settings_page
    messages = page.ai_messages()
    assert set(messages) == set(own_lines.KINDS) and all(messages.values())
    assert messages["pack"] == study.pack_instructions("en", study.PARTS, ["en"])     # as it would be sent now
    seen = []

    def answer(dialog):
        assert dialog.message_box.isReadOnly() and dialog.message_box.toPlainText() == messages["analysis"]
        assert not dialog.findChild(QPushButton, "own_default").autoDefault()   # Enter never empties your lines
        assert dialog.tips.text() == i18n.t("own_tips_analysis")
        dialog.lines_box.setPlainText("TE veut dire test.")
        dialog.kind_box.setCurrentIndex(own_lines.KINDS.index("explain"))
        assert dialog.lines_box.toPlainText() == "" and dialog.tips.text() == i18n.t("own_tips_explain")
        dialog.lines_box.setPlainText("Un exemple de plus.")
        dialog.kind_box.setCurrentIndex(own_lines.KINDS.index("analysis"))
        assert dialog.lines_box.toPlainText() == "TE veut dire test."              # kept while you switch
        seen.append(dialog)
        return True

    page.ask_window = answer
    next(button for button in page.findChildren(QPushButton, "own_lines_button") if button.isVisibleTo(page)).click()
    assert window.config["ai"]["own_lines"]["analysis"] == "TE veut dire test."
    assert window.config["ai"]["own_lines"]["explain"] == "Un exemple de plus."
    assert on_disk(window)["ai"]["own_lines"]["explain"] == "Un exemple de plus."
    # "Back to the default" empties the kind shown.

    def back(dialog):
        dialog.findChild(QPushButton, "own_default").click()
        return True

    page.ask_window = back
    next(button for button in page.findChildren(QPushButton, "own_lines_button") if button.isVisibleTo(page)).click()
    assert window.config["ai"]["own_lines"]["analysis"] == "" and window.config["ai"]["own_lines"]["explain"] == \
        "Un exemple de plus."
    window.close()
