"""Checks for part D2, the warm subject page and lecture page, and N1 (stage 7), the subject page as cards: the header
with "Continue", the weeks as cards, document cards with an icon, state tags and actions under the mouse, a
lecture's exercises inside its card, the hard parts, the circle of a section in the list, and the empty places that
say what to do."""
from datetime import date, timedelta

import pytest
import shiboken6
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QEnterEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QPushButton, QWidget

from app import analysis, analysis_store, dates_store, db, i18n, progress_store, scanner, study_store
from app.ai.fake import FakeProvider
from app.ui import study_control
from app.ui.main_window import MainWindow
from app.ui.theme import theme
from app.ui.two_panes import PaneList
from app.ui.week_cards import DocumentCard
from app.ui.widgets import KIND_ICONS, CheckMark, KindChip, ProgressRing
from tools import make_samples

ANSWER = {
    "documents": [{"source": 1, "document_type": "cours", "display_title_fr": "Cours 1 - Les limites",
                   "display_title_translated": "Lecture 1 - Limits"}],
    "sections": [
        {"source": 1, "title_fr": "Les limites", "title_translated": "Limits", "start_page": 1, "end_page": 1,
         "est_minutes": 40, "difficulty": 3, "keywords_en": ["limit"], "keywords_fr": ["limite"]},
        {"source": 1, "title_fr": "La continuité", "title_translated": "Continuity", "start_page": 2,
         "end_page": 2, "est_minutes": 30, "difficulty": 2, "keywords_en": ["continuity"], "keywords_fr": ["continuité"]},
    ],
    "deadlines": [], "grading_rules": [], "activities": [],
}


def analyze(conn, row, kind: str = "cours") -> None:
    """The pretend analysis of one file: two sections (40 and 30 minutes)."""
    answer = dict(ANSWER, documents=[dict(ANSWER["documents"][0], document_type=kind)])
    analysis_store.save_answer(conn, analysis_store.to_analyze(row), analysis.check_answer(answer), FakeProvider(),
                               "fake")


@pytest.fixture
def lecture(tmp_path, monkeypatch):
    """Analyse with one lecture (C1.pdf, 2 pages, 2 sections). Returns (conn, Etudes, file id)."""
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    monkeypatch.setattr(study_control, "ask_first", lambda *arguments: False)  # no study pack
    (tmp_path / "Analyse").mkdir()
    make_samples.make_pdf(tmp_path / "Analyse" / "C1.pdf")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    row = analysis_store.file_rows(conn)[0]
    analyze(conn, row)
    return conn, tmp_path, row["id"]


@pytest.fixture
def course(tmp_path, monkeypatch):
    """Réseaux, a website with two weeks: each has a lecture (2 sections) and a week page; a02 also
    has a TP. Returns (conn, Etudes, {short path: file id})."""
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    monkeypatch.setattr(study_control, "ask_first", lambda *arguments: False)
    site = tmp_path / "Réseaux" / "Site web"
    kinds = {"a01/index.html": "planning", "a01/arpanet/index.html": "cours",
             "a02/index.html": "planning", "a02/dns/index.html": "cours", "a02/tp02/index.html": "tp"}
    for name in kinds:
        (site / name).parent.mkdir(parents=True, exist_ok=True)
        (site / name).write_text(f"<h1>{name}</h1>", encoding="utf-8")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    ids = {}
    for row in analysis_store.file_rows(conn):
        short = row["rel_path"].removeprefix("Réseaux/Site web/")
        ids[short] = row["id"]
        if kinds[short] == "planning":
            conn.execute("UPDATE files SET document_type = 'planning' WHERE id = ?", (row["id"],))
        else:
            analyze(conn, row, kinds[short])
    return conn, tmp_path, ids


def texts(widget) -> list[str]:
    return [getattr(label, "full_text", label.text()) for label in widget.findChildren(QLabel)]


def settle(page) -> None:
    """Delete the widgets of a page's last rebuild now (only this page's: see test_study.py)."""
    for widget in page.findChildren(QWidget):
        if shiboken6.isValid(widget):
            QApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)


def click(widget) -> None:
    """A real left click in the middle of a widget (a press, then a release)."""
    point = QPointF(widget.rect().center())
    for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
        QApplication.sendEvent(widget, QMouseEvent(kind, point, QPointF(widget.mapToGlobal(point.toPoint())),
                                                   Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                                   Qt.KeyboardModifier.NoModifier))


def visible(page, kind, name: str):
    """The widget with this name that the page shows now. A rebuild leaves the old widgets there
    for a moment, hidden with their parent: isVisibleTo() looks at the parents too."""
    return next((widget for widget in page.findChildren(kind, name) if widget.isVisibleTo(page)), None)


# ----- the header -----

def test_the_header_has_the_ring_and_a_working_continue(qapp, lecture):
    conn, etudes, file_id = lecture
    first, second = study_store.sections_of(conn, file_id)
    window = MainWindow(conn, etudes)
    page = window.subject_page
    window.show_subject("Analyse")
    # N1: a white card (look A), the ring in the subject's colour.
    subject = conn.execute("SELECT id, COALESCE(color, 0) AS color FROM subjects WHERE name = 'Analyse'").fetchone()
    ring = visible(page, ProgressRing, "studied_ring")
    assert page.heading.text() == "Analyse" and ring.percent == 0 and ring.subject_color == subject["color"]
    assert not ring.on_band and page.header.isAncestorOf(ring)
    # A subject without weeks: its one group as a card, and no guide line.
    assert list(page.week_cards) == ["lectures", "exams"] and page.guide_label.isHidden()   # O13: "Exams"
    # Nothing done yet: "Start · <the first lecture>".
    button = visible(page, QPushButton, "continue")
    assert button.text() == "Start · Cours 1 - Les limites"
    button.click()
    assert window.pages.currentWidget() is window.lecture_page
    assert window.lecture_page.current_key == f"section:{first['id']}" and not window.readers

    # The reader reached page 2: "Continue" opens the lecture at that section, and the reader there.
    study_store.save_reading_page(conn, file_id, 2)
    window.show_subject("Analyse")
    button = visible(page, QPushButton, "continue")
    assert button.text() == "Continue · Cours 1 - Les limites · page 2"
    button.click()
    assert window.lecture_page.current_key == f"section:{second['id']}"
    assert window.readers[file_id].page_number == 2
    window.readers[file_id].close()

    # Everything studied: a few words in the place of the button.
    for section in (first, second):
        progress_store.mark_studied(conn, section["id"], True)
    window.show_subject("Analyse")
    assert visible(page, QPushButton, "continue") is None and "✓ All lectures studied" in texts(page.header)
    assert visible(page, ProgressRing, "studied_ring").percent == 100


def test_a_long_continue_is_shortened(qapp, lecture):
    # N1: "Continue · <where>" keeps one width; all of it under the mouse.
    conn, etudes, file_id = lecture
    conn.execute("UPDATE files SET manual_name = ? WHERE id = ?", ("Cours 1 - " + "Les limites et la continuité " * 6,
                                                                  file_id))
    window = MainWindow(conn, etudes)
    window.resize(1100, 720)
    window.show()
    window.show_subject("Analyse")
    for _ in range(3):
        qapp.processEvents()
    button = visible(window.subject_page, QPushButton, "continue")
    assert button.toolTip().startswith("Start · Cours 1 - Les limites")
    assert button.width() <= theme.size("continue-max-width") and button.text_label.text().endswith("…")
    window.close()


def test_the_header_shows_the_next_date(qapp, lecture):
    conn, etudes, _ = lecture
    window = MainWindow(conn, etudes)
    page = window.subject_page
    window.show_subject("Analyse")
    assert visible(page, QPushButton, "next_date") is None
    subject = conn.execute("SELECT id FROM subjects WHERE name = 'Analyse'").fetchone()[0]
    soon = (date.today() + timedelta(days=3)).isoformat()
    dates_store.save_deadline(conn, None, subject, "examen", "Examen final", soon, "13:00")
    dates_store.save_deadline(conn, None, subject, "rendu", "Série 1", (date.today() - timedelta(days=2)).isoformat(), "")
    page.refresh()
    tag = visible(page, QPushButton, "next_date")
    # The next date to come, not the hand-in you missed.
    assert tag.text().startswith("Exam in 3 days · ") and tag.text().endswith(" · 13:00")
    assert tag.toolTip() == "Examen final"
    # An exam: its tag opens exam mode (part 12d).
    tag.click()
    assert window.pages.currentWidget() is window.exam_page and window.exam_page.item.title == "Examen final"
    # Another kind of date: its tag brings the subject's Dates card into view.
    conn.execute("DELETE FROM own_deadlines WHERE kind = 'examen'")
    dates_store.save_deadline(conn, None, subject, "rendu", "Série 2", soon, "")
    window.show_subject("Analyse")
    page.refresh()
    shown = []
    page.scroll.ensureWidgetVisible = shown.append
    visible(page, QPushButton, "next_date").click()
    QApplication.processEvents()
    assert shown == [page.dates_card] and page.current_key == "lectures"


def test_a_date_ticked_on_the_dates_card_stays_until_you_leave(qapp, lecture):
    # R2's order on a subject's Dates card (N1): a ticked date stays in its place, green, until you leave the page;
    # then it is in "Done (1)", closed.
    conn, etudes, _ = lecture
    subject = conn.execute("SELECT id FROM subjects WHERE name = 'Analyse'").fetchone()[0]
    for title, days in (("Série 1", 3), ("Série 2", 5)):
        dates_store.save_deadline(conn, None, subject, "rendu", title, (date.today() + timedelta(days=days)).isoformat(),
                                  "")
    window = MainWindow(conn, etudes)
    page = window.subject_page
    window.show_subject("Analyse")
    first = next(item for item in page.dates if item.title == "Série 1")
    visible(page.dates_card, QWidget, f"date:{first.key}").findChild(QCheckBox, "date_done").setChecked(True)
    settle(page)
    row = visible(page.dates_card, QWidget, f"date:{first.key}")
    assert row is not None and row.property("done") == "true" and visible(page.dates_card, QPushButton,
                                                                         "dates_done") is None
    window.show_page("subjects")   # you leave the page
    window.show_subject("Analyse")
    settle(page)
    assert visible(page.dates_card, QWidget, f"date:{first.key}") is None
    toggle = visible(page.dates_card, QPushButton, "dates_done")
    assert toggle.text().endswith("Done (1)")
    toggle.click()
    settle(page)
    assert visible(page.dates_card, QWidget, f"date:{first.key}") is not None


# ----- the weeks as cards (N1) -----

def test_the_week_cards_say_how_far_you_are(qapp, course):
    conn, etudes, ids = course
    window = MainWindow(conn, etudes)
    page = window.subject_page
    window.show_subject("Réseaux")
    groups = {group.key: group for group in page.groups}
    # Only weeks, and O13's "Exams" (always there: "Add old exams…" is in it).
    assert list(page.week_cards) == ["unit:A01", "unit:A02", "exams"]
    assert [page._unit_state(groups[key]) for key in page.week_cards] == ["", "", ""]
    # "Start" goes to A01's lecture: that week is where you are.
    assert [card.line_label.text() for card in page.week_cards.values()] == ["now", "0%", "+ Add"]

    for section in study_store.sections_of(conn, ids["a01/arpanet/index.html"]):
        progress_store.mark_studied(conn, section["id"], True)
    progress_store.add_time(conn, study_store.sections_of(conn, ids["a02/tp02/index.html"])[0]["id"], 300, "hand")
    conn.execute("UPDATE study_log SET logged_at = '2099-01-01T10:00:00'")  # the last thing you did
    page.refresh()
    groups = {group.key: group for group in page.groups}
    # A01: every lecture section is studied. A02: something was done in one of its documents.
    assert [page._unit_state(groups[key]) for key in page.week_cards] == ["done", "started", ""]
    assert page.week_cards["unit:A01"].toolTip() == "1 file(s) · 1 h 10 min · Done"
    # "Continue" follows the last thing you did: the time on the TP of A02; that week says "now".
    assert page.point.row["id"] == ids["a02/tp02/index.html"]
    assert visible(page, QPushButton, "continue").text().startswith("Continue · ")
    assert [card.line_label.text() for card in page.week_cards.values()] == ["✓ done", "now", "+ Add"]
    assert page.week_cards["unit:A01"].bar.target == 100 and page.week_cards["unit:A02"].bar.target == 0


def test_an_opened_week_is_as_tall_as_its_cards(qapp, course):
    # The batch of checks of stage 7: on the real data the opened week was 0 px tall (a card put back into the board
    # kept its old height); only a window that is shown lays the page out.
    conn, etudes, _ids = course
    window = MainWindow(conn, etudes)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    window.resize(1200, 800)
    window.show()
    page = window.subject_page
    window.show_subject("Réseaux")
    for key in ("unit:A01", "unit:A02", "unit:A01"):
        page.choose(key)
        for _ in range(6):
            qapp.processEvents()
        area = page.group_area
        assert area.height() >= area.heightForWidth(area.width()) - 1 > 0, key
    window.close()


def test_a_chosen_week_card_is_painted_in_its_subjects_colour(qapp):
    from app.ui.week_cards import WeekCard

    card = WeekCard("unit:A01", "A01", "94%", 94, 3, "tip")
    card.resize(card.sizeHint())
    plain = card.grab().toImage()
    card.set_chosen(True)
    chosen = card.grab().toImage()
    assert plain != chosen and card.chosen
    # Its line in the subject's colour, its inside a faint tint of it.
    line, inside = chosen.pixelColor(1, chosen.height() // 2), chosen.pixelColor(chosen.width() // 2, 3)
    color = theme.current().subject_color(3)
    assert abs(line.red() - color.red()) + abs(line.green() - color.green()) + abs(line.blue() - color.blue()) < 40
    assert inside != plain.pixelColor(plain.width() // 2, 3)
    # A long name keeps the card at most @week-card-wide, shortened with "…".
    wide = WeekCard("unit:x", "Kirchhoff, loi d'ohm, résistances, diviseurs", "0%", 0, 3)
    assert wide.width() == theme.size("week-card-wide") and wide.title_label.full_text.startswith("Kirchhoff")


def test_the_lectures_of_a_week_hold_their_exercises(qapp, tmp_path, monkeypatch):
    # N1 (the user's answer of 2026-11-26): by their number; a week with one lecture holds them all; the others go
    # into "Exercises of this week".
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    site = tmp_path / "Réseaux" / "Site web"
    names = {"a01/c1/index.html": ("cours", "Cours 1 - Bases"), "a01/c2/index.html": ("cours", "Cours 2 - Lois"),
             "a01/s2/index.html": ("serie", "Série 2 - Exercices"), "a01/tp/index.html": ("tp", "TP3 - Montage"),
             "a01/info/index.html": ("reglement", "Règlement du labo"),
             "a02/c3/index.html": ("cours", "Cours 3 - Puissance"), "a02/s9/index.html": ("serie", "Série 9 - Autre")}
    for name in names:
        (site / name).parent.mkdir(parents=True, exist_ok=True)
        (site / name).write_text(f"<h1>{name}</h1>", encoding="utf-8")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    ids = {}
    with conn:
        for name, (kind, title) in names.items():
            path = f"Réseaux/Site web/{name}"
            conn.execute("UPDATE files SET document_type = ?, manual_name = ? WHERE rel_path = ?", (kind, title, path))
            ids[name] = conn.execute("SELECT id FROM files WHERE rel_path = ?", (path,)).fetchone()[0]
    window = MainWindow(conn, tmp_path)
    page = window.subject_page
    window.show_subject("Réseaux")
    page.week_cards["unit:A01"].clicked.emit()
    settle(page)

    def lines_in(card_name: str) -> list[str]:
        card = page.group_area.findChild(QWidget, card_name)
        return [line.objectName() for line in card.findChildren(QWidget) if line.objectName().startswith("exercise:")]

    assert lines_in(f"document:{ids['a01/c1/index.html']}") == []
    assert lines_in(f"document:{ids['a01/c2/index.html']}") == [f"exercise:{ids['a01/s2/index.html']}"]
    assert lines_in("week_exercises") == [f"exercise:{ids['a01/tp/index.html']}"]
    assert "Exercises of this week" in texts(page.group_area.findChild(QWidget, "week_exercises"))
    # The rules are a card of their own; the exercises are not.
    assert page.group_area.findChild(QWidget, f"document:{ids['a01/info/index.html']}") is not None
    assert page.group_area.findChild(QWidget, f"document:{ids['a01/tp/index.html']}") is None
    # A click on an exercise opens it, not its lecture.
    opened = []
    page.document_opened.connect(opened.append)
    click(page.group_area.findChild(QWidget, f"exercise:{ids['a01/s2/index.html']}"))
    assert opened == [ids["a01/s2/index.html"]]
    # A02 has one lecture: "Série 9" is inside it whatever its number.
    page.week_cards["unit:A02"].clicked.emit()
    settle(page)
    assert lines_in(f"document:{ids['a02/c3/index.html']}") == [f"exercise:{ids['a02/s9/index.html']}"]
    window.close()


def test_review_hard_parts_shows_them_in_the_weeks_place(qapp, lecture):
    conn, etudes, file_id = lecture
    first, second = study_store.sections_of(conn, file_id)
    window = MainWindow(conn, etudes)
    page = window.subject_page
    window.show_subject("Analyse")
    assert visible(page, QPushButton, "review_hard") is None   # no hard part, no button
    progress_store.set_hard(conn, second["id"], True)
    page.refresh()
    button = visible(page, QPushButton, "review_hard")
    assert button.text() == "Review hard parts (1)"
    # The lecture's card says it has one.
    assert visible(page, QLabel, "hard_tag").text() == "Hard part"
    button.click()
    settle(page)
    assert page.current_key == "hard" and not any(card.chosen for card in page.week_cards.values())
    card = visible(page, QWidget, f"hard:{second['id']}")
    assert card is not None and "Hard parts (1)" in texts(page.group_area)
    opened = []
    page.section_opened.connect(lambda *values: opened.append(values))
    card.findChild(QPushButton, "open_section").click()
    assert opened == [(file_id, second["id"], "")]
    # A week's card brings its documents back.
    page.week_cards["lectures"].clicked.emit()
    settle(page)
    assert page.current_key == "lectures" and visible(page, QWidget, f"document:{file_id}") is not None


def test_a_pane_list_chooses_one_item(qapp):
    panes = PaneList()
    panes.add_item("a", "Lectures")
    panes.add_item("b", "My notes")
    panes.choose("a", scroll=False)
    panes.choose("b", scroll=False)
    assert panes.current() == "b"
    panes.choose("unit:A01", scroll=False)  # C1c: a key that is not in the list changes nothing
    assert panes.current() == "b"
    panes.deleteLater()


# ----- the rows -----

def test_a_row_has_an_icon_its_state_and_actions_under_the_mouse(qapp, lecture):
    conn, etudes, file_id = lecture
    first, second = study_store.sections_of(conn, file_id)
    window = MainWindow(conn, etudes)
    window.resize(1100, 720)
    window.show()
    page = window.subject_page
    window.show_subject("Analyse")
    qapp.processEvents()
    row = visible(page, DocumentCard, f"document:{file_id}")
    assert row.findChild(KindChip).icon_name == KIND_ICONS["cours"] == "book-open"
    assert row.findChild(QLabel, "state_tag") is None  # found with the subject's first files: not "New"

    # The actions are hidden until the mouse comes, and their room is kept: the card keeps its size.
    assert row.actions.isHidden()
    height = row.height()
    point = QPointF(row.rect().center())
    QApplication.sendEvent(row, QEnterEvent(point, point, QPointF(row.mapToGlobal(point.toPoint()))))
    qapp.processEvents()
    assert not row.actions.isHidden() and row.height() == height
    names = [button.objectName() for button in row.actions.findChildren(QPushButton)]
    assert names == ["row_continue", "row_timer", "row_delete"]  # no practice questions yet: no "Practise"
    # N1: only "Start" keeps its words on a card; the others are icons with their name under the mouse.
    assert row.findChild(QPushButton, "row_continue").text() == "Start"
    assert row.findChild(QPushButton, "row_delete").text() == "" and row.findChild(QPushButton, "row_delete").toolTip()
    QApplication.sendEvent(row, QEvent(QEvent.Type.Leave))
    qapp.processEvents()
    assert row.actions.isHidden() and row.height() == height

    # "Timer": the focus timer on the next section that is not studied.
    progress_store.mark_studied(conn, first["id"], True)
    page.refresh()
    qapp.processEvents()  # in a window that is shown, Qt shows the new cards a moment later
    row = visible(page, DocumentCard, f"document:{file_id}")
    assert row.findChild(QLabel, "state_tag").text() == "In progress"
    assert row.findChild(QPushButton, "row_continue").text() == "Continue"
    row.findChild(QPushButton, "row_timer").click()
    assert window.progress.timer.phase == "focus" and window.progress.timer.section_id == second["id"]
    window.progress.timer_window.close()
    # "Continue" on the row: the lecture's page at that section.
    row.findChild(QPushButton, "row_continue").click()
    assert window.pages.currentWidget() is window.lecture_page
    assert window.lecture_page.current_key == f"section:{second['id']}"

    # Finished, with a hard part and practice questions: "Done", "Hard part", and only "Practise".
    progress_store.mark_studied(conn, second["id"], True)
    progress_store.set_hard(conn, second["id"], True)
    window.practice.files_with_cards = lambda subject_id: {file_id}
    asked = []
    page.practice_requested.connect(lambda *numbers: asked.append(numbers))
    window.show_subject("Analyse")
    qapp.processEvents()
    row = visible(page, DocumentCard, f"document:{file_id}")
    assert [tag.text() for tag in row.findChildren(QLabel) if tag.property("role") == "chip"] == ["Done", "Hard part"]
    assert [button.objectName() for button in row.actions.findChildren(QPushButton)] == ["row_practise", "row_delete"]
    row.findChild(QPushButton, "row_practise").click()
    assert asked == [(file_id, 0)]
    window.close()


def test_a_document_found_later_is_new(qapp, lecture):
    conn, etudes, file_id = lecture
    conn.execute("UPDATE files SET first_seen = '2026-01-05T10:00:00'")
    make_samples.make_pdf(etudes / "Analyse" / "C2.pdf")
    scanner.scan(conn, etudes)  # found today
    window = MainWindow(conn, etudes)
    window.show_subject("Analyse")
    page = window.subject_page
    new_id = next(row["id"] for row in study_store.documents(conn, "Analyse") if row["id"] != file_id)
    assert page.states == {file_id: "", new_id: "new"}
    assert visible(page, DocumentCard, f"document:{file_id}").findChild(QLabel, "state_tag") is None
    # It is not analyzed: its group (a card at the row's end) says what to do, and the button asks to analyze them.
    asked = []
    window.analysis.ask_files = asked.append
    assert list(page.week_cards) == ["lectures", "exams", "waiting"]
    page.week_cards["waiting"].clicked.emit()
    assert visible(page, DocumentCard, f"document:{new_id}").findChild(QLabel, "state_tag").text() == "New"
    visible(page, QPushButton, "analyze_these").click()
    assert asked == [[new_id]]


# ----- the lecture page -----

def test_a_section_is_marked_as_studied_from_the_list(qapp, lecture):
    conn, etudes, file_id = lecture
    first, second = study_store.sections_of(conn, file_id)
    window = MainWindow(conn, etudes)
    window.show_document(file_id)
    page = window.lecture_page
    scrolled = []
    page.list._scroll_to = scrolled.append
    assert visible(page, ProgressRing, "lecture_ring").percent == 0
    circle = visible(page.list, CheckMark, f"circle:{second['id']}")
    assert circle.state == "" and circle.clickable and circle.cursor().shape() == Qt.CursorShape.PointingHandCursor
    assert circle.toolTip() == "Mark as studied"
    click(circle)
    # Saved, said, and shown; the item you were looking at stays the chosen one.
    assert progress_store.section_progress(conn, [second["id"]])[second["id"]].studied
    assert window.toast.text() == "Section studied · 1 of 2 · about 40 min left in this lecture"
    assert page.current_key == "overview" and page.list.current() == "overview"
    circle = visible(page.list, CheckMark, f"circle:{second['id']}")
    assert circle.state == "done" and circle.toolTip() == "Click to mark it as not studied"
    assert visible(page, ProgressRing, "lecture_ring").percent == 50
    assert "1 of 2 sections studied · about 40 min left" in page.meta_label.text()
    qapp.processEvents()
    assert scrolled == []  # the list was built again where you had scrolled it
    click(circle)  # taken back
    assert not progress_store.section_progress(conn, [second["id"]])[second["id"]].studied
    assert visible(page.list, CheckMark, f"circle:{second['id']}").state == ""

    # The reader reached the first section: its circle shows it was started.
    study_store.save_reading_page(conn, file_id, 1)
    progress_store.add_time(conn, first["id"], 120, "hand")
    page.refresh()
    assert visible(page.list, CheckMark, f"circle:{first['id']}").state == "started"
    # A circle that is not a button keeps the click for nobody (the "done" mark of a section).
    assert not CheckMark().clickable


def test_empty_places_say_what_to_do(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    monkeypatch.setattr(study_control, "ask_first", lambda *arguments: False)
    (tmp_path / "Vide").mkdir()
    (tmp_path / "Physique").mkdir()
    (tmp_path / "Physique" / "notes.html").write_text("<h1>Notes</h1><p>Texte</p>", encoding="utf-8")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    window = MainWindow(conn, tmp_path)
    page = window.subject_page

    # A subject without files: what to do, and its folder.
    window.show_subject("Vide")
    assert "No files yet" in texts(page.group_area)
    assert visible(page, QPushButton, "open_subject_folder") is not None
    assert visible(page, QPushButton, "continue") is None and page.week_cards == {}

    # A file that is not analyzed: its page says so, and offers the analysis (which asks first).
    file_id = study_store.documents(conn, "Physique")[0]["id"]
    asked = []
    window.analysis.ask_files = asked.append
    window.show_document(file_id)
    lecture = window.lecture_page
    assert "Not analyzed yet" in texts(lecture.detail_scroll)
    visible(lecture, QPushButton, "analyze_this").click()
    assert asked == [[file_id]]
    # Analyzed, with nothing to study in it.
    conn.execute("UPDATE files SET document_type = 'autre' WHERE id = ?", (file_id,))
    lecture.show_document(file_id)
    assert "Nothing to study here" in texts(lecture.detail_scroll)
    assert visible(lecture, QPushButton, "analyze_this") is None

    # Dates, but none to come: the Dates card says so, and the past waits closed.
    subject = conn.execute("SELECT id FROM subjects WHERE name = 'Physique'").fetchone()[0]
    dates_store.save_deadline(conn, None, subject, "examen", "Examen", (date.today() - timedelta(days=30)).isoformat(), "")
    window.show_subject("Physique")
    assert any(text.startswith("No upcoming dates.") for text in texts(page.dates_card))
    assert visible(page.dates_card, QPushButton, "dates_past").text().endswith("Past (1)")


def test_a_circle_under_the_mouse_is_weaker_than_a_done_one(qapp):
    # Found in the batch of checks of 2026-11-14: the hint had a full line around it and looked
    # stronger than a section that is really studied.
    # The same in light and dark mode (another test may leave the app in dark mode).
    def picture(state: str, pointed: bool):
        mark = CheckMark(state=state, clickable=True)
        mark.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, pointed)
        return mark.grab().toImage()

    def ink(image) -> int:
        ground = image.pixelColor(0, 0)
        return sum(abs(color.red() - ground.red()) + abs(color.green() - ground.green()) + abs(color.blue() - ground.blue())
                   for x in range(image.width()) for y in range(image.height())
                   for color in (image.pixelColor(x, y),))

    assert 0 < ink(picture("", True)) < ink(picture("done", False))
    # A done circle under the mouse gets its line: a click takes it back.
    assert picture("done", True) != picture("done", False)


def test_the_header_text_is_readable_on_every_subject_colour():
    variables, _ = theme.read_theme(theme.THEME_FILE.read_text(encoding="utf-8"))
    for mode in theme.MODES:
        current = theme.Theme(mode)
        current.mode = mode
        current.values = theme.values_for(variables, mode)
        for number in range(db.SUBJECT_COLORS):
            ratio = theme.contrast(current.value("on-band"), current.band_color(number))
            assert ratio >= 4.5, f"{mode}: subject {number} = {ratio:.2f}"


def test_a_guide_line_and_short_names_of_the_weeks(qapp, course):
    # J3 to J5 (the fifth round): one line says how the page is divided; a long folder name gets a short name (N1:
    # on its week's card), and the folders that are not weeks are "Parts".
    assert study_store.units_are_weeks(["A01", "A10", "S3", "W2", "Semaine 3", "Semaine a12"])
    assert not study_store.units_are_weeks(["C1 base, appareils et composants", "Tp electronique"])
    assert study_store.short_unit_label("C1 base, appareils et composants") == "C1"
    assert study_store.short_unit_label("A01") == "A01"
    # N1: Programming's folders "Semaine a1" are weeks, named by their code on their cards.
    assert study_store.short_unit_label("Semaine a12") == "A12" and study_store.short_unit_label("Semaine 3") == "Semaine 3"
    assert study_store.short_unit_label("Tp electronique") == "Tp electronique"
    conn, etudes, _ids = course
    window = MainWindow(conn, etudes)
    window.show_subject("Réseaux")
    page = window.subject_page
    assert page.guide_label.text() == i18n.t("subject_guide_cards_weeks") and page.guide_label.isVisibleTo(page)
    window.close()
