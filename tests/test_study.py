"""Checks for Stage 8, the study view: subject page, lecture page, study pack, explanations, reader.
The AI is always the pretend one; the "ask first" questions are answered by the tests."""
import time
from datetime import date

import pytest
import shiboken6
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from app import analysis, analysis_store, db, i18n, scanner, study, study_store
from app.ai.fake import FakeProvider
from app.ai.provider import BadAnswer
from app.ui import study_control
from app.ui.main_window import MainWindow
from app.ui.reader import ReaderWindow
from app.ui.widgets import Card, ProgressRing
from tools import make_samples


def wait_until(qapp, condition, seconds=10):
    """Let Qt work (the background thread sends its messages) until `condition()` is true."""
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "took too long"
        qapp.processEvents()
        time.sleep(0.01)


@pytest.fixture
def lecture(tmp_path, monkeypatch):
    """Analyse with one lecture (C1.pdf, 2 pages, 2 sections) analyzed by the pretend AI."""
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    (tmp_path / "Analyse").mkdir()
    make_samples.make_pdf(tmp_path / "Analyse" / "C1.pdf")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    row = analysis_store.file_rows(conn)[0]
    answer = analysis.check_answer({
        "documents": [{"source": 1, "document_type": "cours", "display_title_fr": "Cours 1 - Les limites",
                       "display_title_translated": "Lecture 1 - Limits"}],
        "sections": [
            {"source": 1, "title_fr": "Les limites", "title_translated": "Limits", "start_page": 1, "end_page": 1,
             "est_minutes": 40, "difficulty": 3, "keywords_en": ["limit", "calculus"], "keywords_fr": ["limite"]},
            {"source": 1, "title_fr": "La continuité", "title_translated": "Continuity", "start_page": 2,
             "end_page": 2, "est_minutes": 30, "difficulty": 2, "keywords_en": ["continuity"], "keywords_fr": ["continuité"]},
        ],
        "deadlines": [], "grading_rules": [], "activities": [],
    })
    analysis_store.save_answer(conn, analysis_store.to_analyze(row), answer, FakeProvider(), "fake")
    return conn, tmp_path, row["id"]


class Answers:
    """Answers the "ask first" questions, and remembers them."""

    def __init__(self, monkeypatch, yes: bool = True):
        self.yes = yes
        self.asked: list[str] = []
        monkeypatch.setattr(study_control, "ask_first", self)

    def __call__(self, parent, title, text, details, yes, no) -> bool:
        self.asked.append(title)
        return self.yes


def texts(widget) -> list[str]:
    return [getattr(label, "full_text", label.text()) for label in widget.findChildren(QLabel)]


def settle(page) -> None:
    """Delete the widgets of a page's last rebuild now (Qt deletes them "later"). Only this page's
    widgets: deleting everything that waits (objects of earlier tests too) crashed the tests."""
    for widget in page.findChildren(QWidget):
        if shiboken6.isValid(widget):  # not deleted with its parent just before
            QApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)


# ----- the study pack and the explanation calls (no windows) -----

def test_study_pack_schema_and_checking():
    schema = study.pack_schema("en")
    question = schema["$defs"]["Question"]
    assert "question_translated" in question["required"]
    assert "question_translated" not in study.pack_schema("none")["$defs"]["Question"]["properties"]

    pack = study.check_pack({
        "goals": [{"text_fr": "Calculer une limite", "text_translated": "Compute a limit"}, {"text_fr": " "}],
        "glossary": [{"term_fr": "limite", "english": "limit", "arabic": "نهاية"}],
        "questions": [
            {"section": 9, "kind": "flashcard", "question_fr": "Qu'est-ce qu'une limite ?", "answer_fr": "Une valeur"},
            {"section": 1, "kind": "choice", "question_fr": "Laquelle ?", "answer_fr": "A",
             "choices_fr": ["A", "B", "C", "D"], "correct": 7},   # no right answer: dropped
        ],
    }, section_count=2)
    assert [goal.text_fr for goal in pack.goals] == ["Calculer une limite"]
    assert len(pack.questions) == 1 and pack.questions[0].section == 2  # kept inside the list
    with pytest.raises(BadAnswer):
        study.check_pack({"goals": [], "glossary": [], "questions": []}, section_count=2)


def test_an_explanation_reads_the_pages_of_its_section():
    text = "\n\n".join(f"=== Page {number} ===\nTexte de la page {number}" for number in range(1, 7))
    part = study.section_text(text, 3, 4, 10_000)
    # Its pages, with one page before and one after.
    assert "page 2" in part and "page 5" in part and "page 1" not in part and "page 6" not in part
    assert study.section_text(text, None, None, 10_000) == text  # pages unknown: the whole lecture
    assert study.search_url("youtube", ["Linux kernel", "Git"]) == "https://www.youtube.com/results?search_query=Linux+kernel+Git"
    assert study.search_url("google", ["limite"]) == "https://www.google.com/search?q=limite"


def test_study_times_and_repeated_translations(monkeypatch):
    from app.ui.subject_page import study_time

    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    assert [study_time(45), study_time(60), study_time(265)] == ["45 min", "1 h", "4 h 25 min"]
    # A translation that only repeats the title is not shown twice.
    assert study_store.useful_translation("A03 - Linux", "A03 -  linux") == ""
    assert study_store.useful_translation("Les limites", "Limits") == "Limits"


def test_arabic_lines_read_right_to_left(monkeypatch):
    # Seen on 2026-11-09: "Cours · 8 قسم · ..." was mixed up (a line takes the direction of its
    # first letter), and an Arabic list item starting with code turned left to right.
    from app.ui.lecture_page import right_to_left

    monkeypatch.setattr(i18n, "LANGUAGE", "ar")
    line = i18n.facts("Cours", "", "8 قسم")
    assert line == "‏⁨Cours⁩ · ⁨8 قسم⁩"
    assert i18n.lines("Introduction to Linux", "") == "‏⁨Introduction to Linux⁩"
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    assert i18n.facts("Cours", "", "8 section(s)") == "Cours · 8 section(s)"
    text = "## Titre\n\n1. `ls -l` يسرد\n- **tube**: أنبوب\n\n```\nls -l\n```\n---\n| a | b |"
    assert right_to_left(text).splitlines() == [
        "## ‏Titre", "", "1. ‏`ls -l` يسرد", "- ‏**tube**: أنبوب", "",
        "```", "ls -l", "```", "---", "| a | b |"]


def test_the_estimate_counts_the_long_answer_of_a_study_pack():
    # Asked on 2026-11-09: a study pack's answer (goals, glossary in 2 languages, questions) is
    # long, so it is not estimated as 10 % of what is read.
    provider = FakeProvider()  # 3.5 characters per token, 3,000 tokens of fixed cost, answers 15 %
    # Read: 17,500 / 3.5 = 5,000 + 3,000 = 8,000. Answer: 15 % = 1,200, or for 6 sections (O11 and O12: the pack's
    # Before studying, glossary, questions and formulas): introduction 2 x 300 + goals 300 + glossary 500 + 2 x 300
    # + questions 6 x 300 + formulas 600 = 4,400.
    assert provider.estimate(17_500).tokens == 9_200
    assert provider.estimate(17_500, study.pack_answer_tokens(6)).tokens == 12_400


def test_documents_are_grouped_and_in_natural_order(tmp_path):
    (tmp_path / "Réseaux").mkdir()
    for name in ("A10.html", "A2.html", "TP1.html", "Planning.html", "Nouveau.html"):
        (tmp_path / "Réseaux" / name).write_text(f"<h1>{name}</h1>", encoding="utf-8")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    kinds = {"A10.html": "cours", "A2.html": "cours", "TP1.html": "tp", "Planning.html": "planning"}
    with conn:
        for name, kind in kinds.items():
            conn.execute("UPDATE files SET document_type = ? WHERE rel_path = ?", (kind, f"Réseaux/{name}"))
    groups = {}
    for row in study_store.documents(conn, "Réseaux"):
        groups.setdefault(study_store.group_of(row), []).append(row["rel_path"].split("/")[-1])
    assert groups == {"lectures": ["A2.html", "A10.html"], "exercises": ["TP1.html"], "info": ["Planning.html"],
                      "waiting": ["Nouveau.html"]}


def test_a_lecture_and_its_exercises_share_their_number():
    # N1 (the user's answer of 2026-11-26): the number after "Cours", "Chapitre", "Série"...; the week's own is no one's.
    assert study_store.chapter_number("Série 2 - Corrigé : circuits") == "2"
    assert study_store.chapter_number("Chapitre 09 - Routage") == "9"
    assert study_store.chapter_number("Cours A5.1 - Langage C - Tableaux à 1 dimension") == "5.1"
    assert study_store.chapter_number("TP3 - Langage C") == "" and study_store.chapter_number("Révisions TE1") == ""
    assert study_store.chapter_number("Cours A01 - DNS", "A01") == ""
    assert study_store.chapter_number("Série A1", "Semaine a1") == ""
    assert study_store.chapter_number("Cours 2 - Lois", "C1  base") == "2"

    def row(number: int, kind: str, name: str) -> dict:
        return {"id": number, "document_type": kind, "display_name": name, "rel_path": f"S/{number}.pdf"}

    handout, slides = row(1, "cours", "Chapitre 9 - Routage"), row(2, "cours", "Cours 9 - Routage")
    other, series = row(3, "cours", "Chapitre 10 - TCP"), row(4, "serie", "Chapitre 9 - Routage")
    revisions, rules = row(5, "serie", "Révisions TE1"), row(6, "reglement", "Règlements")
    cards, others = study_store.lecture_cards([handout, slides, other, series, revisions, rules], "Lectures")
    # The first lecture with its number takes it (TeleInfo's handout and slides of one chapter).
    assert [(card.lecture and card.lecture["id"], [found["id"] for found in card.exercises]) for card in cards] == [
        (1, [4]), (2, []), (3, []), (None, [5])]
    assert others == [rules]
    # One lecture: every exercise of the week is its own; none: the exercises are cards of their own.
    cards, others = study_store.lecture_cards([other, series, revisions], "A3")
    assert [len(card.exercises) for card in cards] == [2] and others == []
    assert study_store.lecture_cards([series, rules], "A3") == ([], [series, rules])


def test_a_website_subject_is_shown_by_week(tmp_path):
    # Asked on 2026-11-09: the weekly overview pages were 15 empty cards. Now each week folder of
    # the website is a unit (A01...), its overview page is the unit's "Week page" button, and pages
    # with nothing to study are in "Course information".
    site = tmp_path / "Réseaux" / "Site web"
    kinds = {"a01/index.html": "planning", "a01/arpanet/index.html": "cours", "a01/tp01/index.html": "tp",
             "a06/index.html": "planning", "index.html": "autre", "Autres sites/ee.ch/article.html": "cours"}
    for name in kinds:
        (site / name).parent.mkdir(parents=True, exist_ok=True)
        (site / name).write_text(f"<h1>{name}</h1>", encoding="utf-8")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    with conn:
        for name, kind in kinds.items():
            conn.execute("UPDATE files SET document_type = ? WHERE rel_path = ?", (kind, f"Réseaux/Site web/{name}"))
    groups = study_store.page_groups(study_store.documents(conn, "Réseaux"))

    def short(row) -> str:
        return row["rel_path"].removeprefix("Réseaux/Site web/")

    assert [(group.kind, group.label) for group in groups] == [("unit", "A01"), ("lectures", ""), ("info", "")]
    week = groups[0]
    assert short(week.overview) == "a01/index.html"
    assert [short(row) for row in week.rows] == ["a01/arpanet/index.html", "a01/tp01/index.html"]
    assert [short(row) for row in groups[1].rows] == ["Autres sites/ee.ch/article.html"]
    assert sorted(short(row) for row in groups[2].rows) == ["a06/index.html", "index.html"]


# ----- in the window -----

def test_a_subject_card_opens_its_lectures(qapp, lecture, monkeypatch):
    conn, etudes, file_id = lecture
    Answers(monkeypatch, yes=False)
    window = MainWindow(conn, etudes)
    window.show_subject("Analyse")
    card = window.subject_page.findChild(Card, f"document:{file_id}")
    assert card is not None
    page = texts(window.subject_page)
    # Part D2: the header says the files and the study time; its ring says how much is studied.
    assert "Lectures" in page and "1 file(s) · about 1 h 10 min of study" in page
    assert window.subject_page.findChild(ProgressRing, "studied_ring").percent == 0
    # N1: one group only, as a card in the weeks' row, chosen; no marks on a subject's page (the Marks page has them).
    assert list(window.subject_page.week_cards) == ["lectures", "exams"]   # O13: "Exams" is always there
    assert window.subject_page.current_key == "lectures" and window.subject_page.week_cards["lectures"].chosen
    # 40 + 30 minutes; difficulty 3 and 2 make 2.5, rounded to 3.
    assert "2 section(s) · 1 h 10 min · difficulty 3/5" in texts(card)

    card.clicked.emit()
    page = texts(window.lecture_page)
    assert "Sections (2)" in page and "1. Les limites" in page and "2. La continuité" in page
    assert window.lecture_page.heading.text() == "Cours 1 - Les limites"
    assert window.pages.currentWidget() is window.lecture_page


def test_a_website_subject_shows_one_week_at_a_time(qapp, tmp_path, monkeypatch):
    # Mockup C (chosen on 2026-11-09): one week at a time. The first time, the newest week; then
    # the week you looked at last. N1 (stage 7): the weeks are cards in a row, and the files in no week
    # are cards at its end.
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    site = tmp_path / "Réseaux" / "Site web"
    kinds = {"a01/index.html": "planning", "a01/arpanet/index.html": "cours", "a01/tp01/index.html": "tp",
             "a02/index.html": "planning", "a02/dns/index.html": "cours", "a02/tp02/index.html": "tp",
             "index.html": "autre"}
    for name in kinds:
        (site / name).parent.mkdir(parents=True, exist_ok=True)
        (site / name).write_text(f"<h1>{name}</h1>", encoding="utf-8")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    with conn:
        for name, kind in kinds.items():
            conn.execute("UPDATE files SET document_type = ? WHERE rel_path = ?", (kind, f"Réseaux/Site web/{name}"))
    window = MainWindow(conn, tmp_path)
    page = window.subject_page
    window.show_subject("Réseaux")
    assert list(page.week_cards) == ["unit:A01", "unit:A02", "exams", "info"]
    assert page.guide_label.text().startswith("Weeks:") and page.guide_label.isVisibleTo(page)
    assert page.current_key == "unit:A02" and page.week_cards["unit:A02"].chosen  # the newest
    assert not page.week_cards["info"].chosen   # one card is chosen at a time
    assert "A02" in texts(page.group_area)
    assert "Week page" in [button.text() for button in page.group_area.findChildren(QPushButton)]

    page.week_cards["unit:A01"].clicked.emit()  # you choose A01
    settle(page)
    assert page.current_key == "unit:A01"
    cards = [card.objectName() for card in page.group_area.findChildren(QWidget) if card.isVisibleTo(page)]
    ids = {row["rel_path"].removeprefix("Réseaux/Site web/"): row["id"] for row in study_store.documents(conn, "Réseaux")}
    assert f"document:{ids['a01/arpanet/index.html']}" in cards and f"document:{ids['a02/dns/index.html']}" not in cards
    # N1: the week's only lecture holds its TP, as a line inside its card (its tooltip says its kind).
    line = page.group_area.findChild(QWidget, f"exercise:{ids['a01/tp01/index.html']}")
    assert line is not None and line.toolTip().startswith("TP · ")
    assert page.findChild(Card, f"document:{ids['a01/arpanet/index.html']}").isAncestorOf(line)
    window.show_page("subjects")
    window.show_subject("Réseaux")  # back again: still A01
    assert page.week_cards["unit:A01"].chosen
    page.week_cards["info"].clicked.emit()
    assert page.current_key == "info"
    assert page.week_cards["info"].chosen and not page.week_cards["unit:A01"].chosen  # only one is chosen


def test_the_study_pack_is_offered_once_and_kept(qapp, lecture, monkeypatch):
    conn, etudes, file_id = lecture
    answers = Answers(monkeypatch, yes=True)
    window = MainWindow(conn, etudes)
    window.show_document(file_id)
    assert answers.asked == ["Prepare the study pack?"]  # asked the first time
    wait_until(qapp, lambda: not window.study.running)
    row = study_store.document(conn, file_id)
    pack = study_store.pack_for(conn, row["sha256"], "fake")
    assert pack is not None and len(pack.questions) == 4 and len(pack.goals) == 2
    assert "What you should know" in texts(window.lecture_page)
    # The call counts in today's AI calls.
    assert analysis_store.calls_today(conn, date.today(), "fake") == 1

    window.show_document(file_id)  # opened again: no new question
    assert answers.asked == ["Prepare the study pack?"]


def test_later_means_no_question_by_itself(qapp, lecture, monkeypatch):
    conn, etudes, file_id = lecture
    answers = Answers(monkeypatch, yes=False)
    window = MainWindow(conn, etudes)
    window.show_document(file_id)
    window.show_document(file_id)
    assert answers.asked == ["Prepare the study pack?"]  # "Later" once: not asked again
    assert window.analysis.provider.calls == []
    # The button still prepares it (after asking).
    answers.yes = True
    window.study.make_pack(window.lecture_page.row)
    wait_until(qapp, lambda: not window.study.running)
    assert study_store.pack_status(conn, window.lecture_page.row["sha256"], "fake") == "ready"


def test_explanations_are_kept_and_made_again_only_when_asked(qapp, lecture, monkeypatch):
    conn, etudes, file_id = lecture
    answers = Answers(monkeypatch, yes=False)
    window = MainWindow(conn, etudes)
    window.show_document(file_id)  # "Later" for the study pack
    row = window.lecture_page.row
    section = study_store.sections_of(conn, file_id)[1]

    answers.yes = True
    window.study.explain(row, section, "ar")
    wait_until(qapp, lambda: not window.study.running)
    assert study_store.explanation_for(conn, section["id"], "ar", "fake") == "[fake] La continuité"
    # Shown inside the page, in its section (chosen on 2026-11-09).
    page = window.lecture_page
    settle(page)
    assert page.list.current() == f"section:{section['id']}"
    shown = page.findChild(QLabel, "explanation")
    assert shown.text() == "‏[fake] La continuité" and shown.layoutDirection().name == "RightToLeft"
    # Only the section's pages were sent (page 2, and page 1 before it).
    assert "Section to explain: La continuité" in window.analysis.provider.calls[-1]

    calls = len(window.analysis.provider.calls)
    window.study.explain(row, section, "ar")  # saved: shown again, no new call
    assert len(window.analysis.provider.calls) == calls
    window.study.explain_again(row, section, "ar")
    wait_until(qapp, lambda: not window.study.running)
    assert len(window.analysis.provider.calls) == calls + 1

    # A second language: buttons switch between the two.
    window.study.explain(row, section, "en")
    wait_until(qapp, lambda: not window.study.running)
    settle(page)
    switch = {button.text(): button for button in page.detail_scroll.findChildren(QPushButton)
              if button.property("role") == "segment"}
    assert set(switch) == {"English", "العربية"} and switch["English"].isChecked()
    switch["العربية"].click()
    settle(page)
    assert page.findChild(QLabel, "explanation").layoutDirection().name == "RightToLeft"


def test_the_lecture_page_shows_one_item_at_a_time(qapp, lecture, monkeypatch):
    # Mockup C: "Goals and glossary" and the sections on one side, the chosen one beside them.
    conn, etudes, file_id = lecture
    Answers(monkeypatch, yes=False)
    window = MainWindow(conn, etudes)
    window.show_document(file_id)
    page = window.lecture_page
    sections = study_store.sections_of(conn, file_id)
    # M5: "My notes" between them (O14: after "Exercises like the exam").
    assert list(page.list.items) == ["overview", "exercises", "notes"] + [f"section:{section['id']}"
                                                                           for section in sections]
    assert page.current_key == "overview" and "No study pack yet" in texts(page.detail_scroll)

    page.list.items[f"section:{sections[1]['id']}"].click()
    settle(page)
    detail = texts(page.detail_scroll)
    assert "La continuité" in detail and "Section 2 of 2 · ≈ 30 min · difficulty 2/5 · page 2" in detail
    assert "continuité" in detail  # its keyword, as a chip
    window.show_document(file_id)  # opened again: the same section
    assert page.current_key == f"section:{sections[1]['id']}"

    # A PDF you read before opens at the section where you stopped.
    study_store.save_reading_page(conn, file_id, 2)
    window = MainWindow(conn, etudes)
    window.show_document(file_id)
    assert window.lecture_page.current_key == f"section:{sections[1]['id']}"


def test_the_reader_opens_at_a_page_and_remembers_it(qapp, lecture, monkeypatch):
    conn, etudes, file_id = lecture
    Answers(monkeypatch, yes=False)
    window = MainWindow(conn, etudes)
    window.show_document(file_id)
    assert window.lecture_page.read_button.text() == "Read"

    window.open_reader(file_id, 2)
    reader = window.readers[file_id]
    assert reader.page_number == 2 and not reader.next_button.isEnabled()
    reader.go_to(99, by_you=True)  # kept inside the document; P37: a page you typed is remembered at once
    assert reader.page_number == 2 and study_store.reading_page(conn, file_id) == 2
    reader.close()
    window.lecture_page.refresh()
    assert window.lecture_page.read_button.text() == "Continue reading (page 2)"


def test_the_reader_shows_the_whole_page_or_the_width(qapp, lecture):
    # Asked on 2026-11-09: drawn as wide as a maximized window, a slide was taller than the screen.
    conn, etudes, file_id = lecture
    reader = ReaderWindow(conn, file_id, etudes / "Analyse" / "C1.pdf", "C1", 1)
    reader.resize(1400, 600)
    reader.show()
    qapp.processEvents()
    reader.draw()
    viewport = reader.scroll.viewport()
    picture = reader.picture.pixmap()
    whole = picture.deviceIndependentSize()
    assert whole.height() <= viewport.height() and whole.width() < viewport.width()  # the whole page fits
    reader.toggle_fit()
    wide = reader.picture.pixmap().deviceIndependentSize()
    assert wide.width() > whole.width() and wide.height() > viewport.height()  # as wide as the window
    reader.close()


def test_the_page_number_is_visible_with_the_theme(qapp, lecture):
    # Bug of 2026-11-09: with the theme, the number box we had left its inner text field 1 pixel
    # wide, so the page number was invisible. Now: is there room for "999" inside the field, after
    # its border and padding? (Qt also keeps 2 pixels free on each side of the text.)
    from PySide6.QtWidgets import QStyle, QStyleOptionFrame

    from app.ui.theme import theme

    conn, etudes, file_id = lecture
    theme.Theme("dark").apply(qapp)
    try:
        reader = ReaderWindow(conn, file_id, etudes / "Analyse" / "C1.pdf", "C1", 2)
        reader.show()
        qapp.processEvents()
        field = reader.page_box
        assert field.text() == "2"
        option = QStyleOptionFrame()
        field.initStyleOption(option)
        room = field.style().subElementRect(QStyle.SubElement.SE_LineEditContents, option, field)
        assert room.width() - 4 >= field.fontMetrics().horizontalAdvance("999")
        assert room.height() >= field.fontMetrics().height()
        reader.close()
    finally:
        qapp.setStyleSheet("")


def test_the_reader_goes_to_a_typed_page_and_turns_with_the_keys(qapp, lecture):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    conn, etudes, file_id = lecture
    reader = ReaderWindow(conn, file_id, etudes / "Analyse" / "C1.pdf", "C1", 2)
    reader.show()
    reader.activateWindow()
    qapp.processEvents()
    reader.page_box.selectAll()
    QTest.keyClicks(reader.page_box, "1")
    QTest.keyClick(reader.page_box, Qt.Key.Key_Return)
    assert reader.page_number == 1 and reader.page_box.text() == "1"
    reader.page_box.setText("75")  # past the end: the last page
    QTest.keyClick(reader.page_box, Qt.Key.Key_Return)
    assert reader.page_number == 2
    # The keys turn the pages, even when a button has the focus (it used them itself before).
    QTest.keyClick(reader.fit_button, Qt.Key.Key_Left)
    assert reader.page_number == 1
    QTest.keyClick(reader.scroll, Qt.Key.Key_PageDown)
    assert reader.page_number == 2
    reader.close()


def test_a_click_on_a_section_opens_the_pdf_at_its_page(qapp, lecture, monkeypatch):
    # J7 (the fifth round): the section list works like a table of contents: a click also opens the whole PDF in the
    # app's reader at the section's first page (only on a click, not when the page is built).
    conn, etudes, file_id = lecture
    Answers(monkeypatch, yes=False)
    window = MainWindow(conn, etudes)
    opened = []
    window.lecture_page.read_requested.connect(lambda *values: opened.append(values))
    window.show_document(file_id)
    assert opened == []
    section = [section for section in study_store.sections_of(conn, file_id) if section["start_page"]][-1]
    window.lecture_page.list.items[f"section:{section['id']}"].click()
    assert opened == [(file_id, section["start_page"])]
    assert window.lecture_page.current_key == f"section:{section['id']}"   # its card shows too
    window.close()


def test_one_ai_menu_for_this_part_or_the_whole_lecture(qapp, lecture, monkeypatch):
    # J8 (the fifth round): one AI button in a section's card: this part (explain, summary) or the whole lecture
    # (new practice questions, its summary); a part's summary is saved and shown under the explanation.
    conn, etudes, file_id = lecture
    Answers(monkeypatch, yes=True)
    window = MainWindow(conn, etudes)
    page = window.lecture_page
    window.show_document(file_id)
    section = study_store.sections_of(conn, file_id)[0]
    page.choose(f"section:{section['id']}")
    (button,) = [found for found in page.findChildren(QPushButton) if found.objectName() == "ai_menu"
                 and found.isVisibleTo(page)]
    texts = [action.text() for action in button.menu().actions()]
    assert texts == ["This part", "Explain", "Summary of this part", "The whole lecture",
                     "New practice questions (new test)", "Summary of the whole lecture"]
    window.study.summarize_part(page.row, section, "en")
    wait_until(qapp, lambda: not window.study.running)
    summaries = study_store.part_summaries_of(conn, [section["id"]], "fake")
    assert summaries[section["id"]]["en"]
    page.refresh()
    assert [found for found in page.findChildren(QLabel) if found.objectName() == "part_summary:en"
            and found.isVisibleTo(page)]
    window.close()
