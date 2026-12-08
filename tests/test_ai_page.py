"""Checks for part G3 of the second fix round (PLAN.md point 19) and O9 (stage 7: the AI page as cards): the AI page
in the sidebar; the Subjects page's button and a file's "Analyze…" lead to it; the files by subject (chips) and week
(cards), each document a card you tick; new files are only announced (no window)."""
import threading

from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from app import db, scanner
from app.ui.ai_page import AiPage
from app.ui.analysis_control import Pause
from app.ui.main_window import PAGE_AI, MainWindow
from app.ui.week_cards import TickCard, WeekCard
from app.ui.widgets import Card
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)


def shown_cards(page, kind=TickCard, prefix: str = "ai_file:") -> list:
    """The cards of that kind the page shows now (a rebuild leaves the old ones for a moment, hidden; in a window that
    is shown, Qt shows the new ones a moment later)."""
    QApplication.processEvents()
    return [card for card in page.findChildren(kind) if card.objectName().startswith(prefix) and card.isVisibleTo(page)]


def card_of(page, file_id: int) -> TickCard:
    return next(card for card in shown_cards(page) if card.objectName() == f"ai_file:{file_id}")


def test_the_ai_page_and_the_ways_to_it(qapp, tmp_path):
    for path, text in (("Web/a01/index.html", "<h1>Semaine A01</h1><p>Examen le 16.11.2026</p>"),
                       ("Web/a01/cours.html", "<h1>Cours A01</h1><p>HTML</p>"),
                       ("Web/a02/cours.html", "<h1>Cours A02</h1><p>CSS</p>"),
                       ("Analyse/serie1.html", "<h1>Série 1</h1><p>Limites</p>")):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    assert PAGE_AI in window.sidebar.buttons
    toasts = []
    window.show_done = toasts.append
    window.analysis.after_scan()                       # no window: a short message, and the badges
    assert toasts and "4 new file(s)" in toasts[0]
    window.analyze_waiting()                           # the Subjects page's "Analyze waiting files"
    page = window.ai_page
    assert window.pages.currentWidget() is page
    # O9: the subjects as chips, with how many files wait; the chosen subject's weeks as cards.
    chips = [chip.text() for chip in shown_cards(page, QPushButton, "ai_subject:")]
    assert chips == ["Analyse · 1", "Web · 3"]
    page.choose_subject("Web")
    weeks = shown_cards(page, WeekCard, "ai_week:")
    assert [card.title_label.full_text for card in weeks] == ["A01", "A02"] and weeks[0].chosen
    assert [card.line_label.text() for card in weeks] == ["2 to analyze", "1 to analyze"]
    week_page = next(card for card in shown_cards(page) if "exam dates" in " ".join(
        line.text() for line in card.line_labels))
    assert week_page.ticked()
    week_page.set_ticked(False)                        # a card's tick
    assert len(page.ticked_ids()) == 3 and page.start_button.text() == "Analyze 3 file(s)"
    # A file's "Analyze…": the page with only that file ticked, at its subject.
    serie = conn.execute("SELECT id FROM files WHERE rel_path = 'Analyse/serie1.html'").fetchone()[0]
    window.analysis.ask_files([serie])
    assert page.ticked_ids() == [serie] and page.subject == "Analyse" and card_of(page, serie).ticked()
    window.close()


def test_files_marked_not_analyzed_show_and_everything_needs_a_strong_yes(qapp, tmp_path, monkeypatch):
    # H1: the page listed only the "waiting" files: 75 files marked "not analyzed" could never be chosen.
    from app import analysis_store
    from app.ui import ai_page
    from tests.test_study import wait_until

    (tmp_path / "Programming").mkdir()
    for number in (1, 2, 3):
        (tmp_path / "Programming" / f"cours{number}.html").write_text(f"<h1>Cours {number}</h1><p>Python</p>",
                                                                      encoding="utf-8")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    ids = [row["id"] for row in conn.execute("SELECT id FROM files ORDER BY rel_path")]
    analysis_store.set_state(conn, ids[:2], "skipped")        # what the old checklist did
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    window.analysis.ask_files(ids[:1])                         # a file's "Analyze…"
    page = window.ai_page
    assert sorted(page.rows) == ids
    assert page.ticked_ids() == ids[:1] and page.focus_subject == "Programming"
    notes = [line.text() for card in shown_cards(page) for line in card.line_labels]
    assert sum(1 for note in notes if "marked “not analyzed”" in note) == 2
    answers = ["cancel", "everything"]
    monkeypatch.setattr(ai_page, "question", lambda *arguments, **keywords: answers.pop(0))
    page.analyze_everything()                                  # Cancel: nothing is sent
    assert window.analysis.queued_count() == 0
    page.analyze_everything()                                  # the strong yes: no second question
    wait_until(qapp, lambda: window.analysis.thread is None and not window.analysis.queued_count())
    assert {window.analysis.state(row) for row in window.analysis.rows()} == {"done"}
    window.close()


def test_now_and_the_queue_with_a_button_for_each(qapp, tmp_path):
    # H3: the waiting files each with "Remove"; "Stop" stops the call being sent now only.
    from PySide6.QtWidgets import QPushButton

    from app import analysis_store, study_store

    (tmp_path / "Web").mkdir()
    for number in (1, 2):
        (tmp_path / "Web" / f"cours{number}.html").write_text(f"<h1>Cours {number}</h1>", encoding="utf-8")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    ids = [row["id"] for row in conn.execute("SELECT id FROM files ORDER BY rel_path")]
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    analysis_store.set_state(conn, ids, "queued")              # as if Start had queued them (no thread yet)
    study_store.add_pending(conn, ids[1], ["summary"], ["en"])
    window.show_ai_page()
    page = window.ai_page
    assert not page.queue_card.isHidden()
    page.findChild(QPushButton, f"ai_unqueue:{ids[0]}").click()
    assert window.analysis.state(window.analysis.rows([ids[0]])[0]) == "waiting"
    page.findChild(QPushButton, f"ai_unpending:{ids[1]}").click()
    assert study_store.pending_count(conn) == 0
    stopped = []

    class Running:
        ident = 42
        stop = threading.Event()

    window.analysis.provider.cancel_thread = stopped.append   # the pretend AI has no process to kill
    window.analysis.thread, window.analysis.running = Running(), {ids[1]: "Cours 2"}
    window.analysis.stop_current()
    assert stopped == [42] and window.analysis.stopped_ids == {ids[1]} and Running.stop.is_set()
    window.analysis.thread, window.analysis.running = None, {}
    window.close()


def test_the_queue_shows_its_first_lines_then_more(qapp, tmp_path):
    # O9 (the user's answer): under "Now", the first 3 waiting, then "+N more", which opens the whole queue in place.
    from app import analysis_store

    (tmp_path / "Web").mkdir()
    for number in range(1, 7):
        (tmp_path / "Web" / f"cours{number}.html").write_text(f"<h1>Cours {number}</h1>", encoding="utf-8")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    ids = [row["id"] for row in conn.execute("SELECT id FROM files ORDER BY rel_path")]
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    analysis_store.set_state(conn, ids, "queued")
    page = window.ai_page
    page.refresh_queue()
    removes = lambda: [button for button in shown_cards(page, QPushButton, "ai_unqueue:")]  # noqa: E731
    assert len(removes()) == 3
    more = shown_cards(page, QPushButton, "ai_queue_more")[0]
    assert more.text() == "+3 more"
    more.click()
    assert len(removes()) == 6 and shown_cards(page, QPushButton, "ai_queue_more")[0].text() == "Show less"
    window.close()


def test_a_very_tall_window_does_not_stretch_the_products(qapp, tmp_path):
    # J1 (the fifth round): in a window taller than the page, the free space went inside "Study products".
    conn = db.connect(":memory:")
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    page = AiPage(window.analysis, window.study, {}, None)
    MADE.append(page)
    page.resize(1200, 2600)
    page.show()
    qapp.processEvents()
    products = page.findChild(Card, "ai_products")
    assert products.height() <= products.sizeHint().height() + 2
    page.close()
    window.close()


def test_one_file_in_the_queue_ticks_nothing_else_and_the_queue_says_why(qapp, tmp_path):
    # K21 (the user's picture: one file's "Analyze" opened the page with many files ticked): a file already in
    # the queue ticks nothing; the page says it waits. K23: the queue says why it waits, with "Try again now";
    # each waiting file with since when; the count beside "AI" is the queue's.
    from datetime import datetime, timedelta

    from PySide6.QtWidgets import QLabel, QPushButton

    from app import analysis_store
    from app.ui.main_window import PAGE_AI

    (tmp_path / "Web").mkdir()
    for number in (1, 2, 3):
        (tmp_path / "Web" / f"cours{number}.html").write_text(f"<h1>Cours {number}</h1>", encoding="utf-8")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    ids = [row["id"] for row in conn.execute("SELECT id FROM files ORDER BY rel_path")]
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    analysis_store.set_state(conn, [ids[0]], "queued")
    window.analysis.ask_files([ids[0]])
    page = window.ai_page
    assert window.pages.currentWidget() is page and page.ticked_ids() == []   # not every waiting file
    words = [label.text() for label in page.queue_card.findChildren(QLabel)]
    assert any("is in the queue already" in text for text in words)
    assert any(text.startswith("waiting since") for text in words)
    window.analysis.pauses[window.analysis.provider.name] = Pause(datetime.now() + timedelta(hours=1), "login",
                                                                  since=datetime.now())
    page.refresh_queue()
    assert page.findChild(QPushButton, "ai_queue_try") is not None
    window._show_ai_count()
    assert window.sidebar.buttons[PAGE_AI].findChild(QLabel, "count").text() == "1"   # the queue, not the 2 waiting
    window.analysis.pauses.pop(window.analysis.provider.name)
    window.close()


def test_the_product_cards_and_more_ai_tools(qapp, tmp_path, monkeypatch):
    # O9: an analyzed lecture is a green card; ticked, the product cards say for how many lectures; a product made for
    # some says so (O6: each says what it is). K10, as cards (O9): a lecture's tools (a part's explanation or summary
    # opens the lecture page at that part; a new test asks first); a click on a tool's title opens it in place.
    from app import study, study_store
    from tests.test_ai_products import analyzed
    from tests.test_planner import add_document, add_subject

    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    lecture = add_document(conn, subject, "C1.pdf", "cours", [30, 20])
    other = add_document(conn, subject, "C2.pdf", "cours", [20])
    analyzed(conn, lecture, other)
    sha = conn.execute("SELECT sha256 FROM files WHERE id = ?", (lecture,)).fetchone()[0]
    study_store.save_pack(conn, sha, study.StudyPack(summary="- le Web"), "fake", "")
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    window.show_ai_page()
    page = window.ai_page
    first = card_of(page, lecture)
    assert first.property("done") == "true" and not first.ticked()
    assert any("✓ Summary" in line.text() for line in first.line_labels)
    products = {card.objectName(): card for card in shown_cards(page, prefix="ai_product:")}
    assert list(products) == [f"ai_product:{part}" for part in study.PARTS]
    assert products["ai_product:summary"].line_labels[1].text() == "tick a lecture above"
    first.set_ticked(True)
    card_of(page, other).set_ticked(True)
    products = {card.objectName(): card for card in shown_cards(page, prefix="ai_product:")}
    assert products["ai_product:summary"].line_labels[1].text().startswith("made for 1 of 2")
    assert products["ai_product:glossary"].line_labels[1].text() == "for the 2 lecture(s) you ticked"
    products["ai_product:glossary"].set_ticked(True)
    assert page.start_button.text() == "Make 2 product(s)" and page.start_button.isEnabled()
    first.set_ticked(False)
    card_of(page, other).set_ticked(False)
    products = {card.objectName(): card for card in shown_cards(page, prefix="ai_product:")}
    assert products["ai_product:glossary"].ticked() and not page.start_button.isEnabled()
    # A tool's card opens in place, across the row; another click closes it.
    tool = page.findChild(Card, "ai_tool_lecture")
    assert not page.tool_bodies["lecture"].isVisibleTo(page) and tool.findChild(QLabel, "tool_arrow").text() == "▸"
    page.open_tool("lecture")
    assert page.tool_bodies["lecture"].isVisibleTo(page) and page.tools.values[0] == 3
    page.open_tool("lecture")
    assert not page.tool_bodies["lecture"].isVisibleTo(page) and tool is page.tool_cards["lecture"]
    # A lecture's tools.
    assert page.tool_subject.currentText() == "Web" and page.tool_lecture.currentData() == lecture
    assert page.tool_part.count() == 2
    asked = []
    monkeypatch.setattr(window.study, "summarize_part", lambda row, section, language: asked.append(
        ("summary", row["id"], section["id"], language)))
    page.tool_part.setCurrentIndex(1)
    page.findChild(QPushButton, "ai_tool_part_summary").click()
    assert window.pages.currentWidget() is window.lecture_page and window.lecture_page.file_id == lecture
    assert asked == [("summary", lecture, page.tool_part.currentData(), "en")]
    made = []
    monkeypatch.setattr(window.study, "make_again", lambda row, part: made.append((row["id"], part)))
    page.findChild(QPushButton, "ai_tool_new_test").click()
    page.findChild(QPushButton, "ai_tool_summary").click()
    assert made == [(lecture, "questions"), (lecture, "summary")]   # each asks first (StudyController)
    window.close()


def test_the_sidebar_card_only_while_it_matters(qapp, tmp_path):
    """K26: no card while nothing runs, nothing stopped and few calls today; Claude stopped: the card with "Try again
    now" and a red dot beside "AI" saying why; today's calls nearly used: the card. The week's use is on the AI
    page."""
    from datetime import datetime, timedelta

    from PySide6.QtWidgets import QLabel

    from app.i18n import t

    window = MainWindow(db.connect(":memory:"), tmp_path)
    MADE.append(window)
    window.refresh()
    dot = lambda: window.sidebar.buttons[PAGE_AI].findChild(QLabel, "alert")  # noqa: E731
    assert window.ai_card.isHidden() and (dot() is None or dot().isHidden())
    window.analysis.pauses[window.analysis.provider.name] = Pause(datetime.now() + timedelta(hours=1), "login")
    window.refresh()
    assert not window.ai_card.isHidden() and not window.try_button.isHidden() and not dot().isHidden()
    assert window.sidebar.buttons[PAGE_AI].toolTip() == window.analysis.status_text()
    window.try_button.click()
    assert window.ai_card.isHidden() and dot().isHidden() and window.sidebar.buttons[PAGE_AI].toolTip() == ""
    window.analysis.calls_used = lambda: 13            # of 15 a day
    window.refresh()
    assert not window.ai_card.isHidden() and "13" in window.ai_label.text()
    window.show_ai_page()
    line = window.ai_page.week_line.text()
    assert line == t("ai_week_line", provider=window.analysis.provider.label, calls=0, limit=105, files=0)
    window.close()
