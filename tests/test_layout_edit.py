"""Checks for N2 (stage 7), "Edit layout": a page's cards in your order, size and place, kept in config.json; the
user's answer of 2026-11-26: every card of Today moves and changes its size, all may hide but the dates and the
blocks."""
from PySide6.QtWidgets import QPushButton

from app import db
from app.ui.layout_edit import Slot, layout_of
from app.ui.main_window import MainWindow
from app.ui.today_page import TODAY_CARDS, TODAY_HIDEABLE, TodayPage
from tests.test_planner import add_document, add_subject
from tests.test_today_page import EVENING, MADE, Practice, Progress, visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)


def test_a_saved_layout_is_read_with_care():
    original = [("dates", "main"), ("blocks", "side"), ("reviews", "side")]
    # An unknown card is left out, a card twice once, a bad entry skipped, a missing card where the original has it,
    # and a card that may not hide is shown.
    saved = [["reviews", "full", True], ["old", "main", False], ["dates", "side", True], ["reviews", "main", False],
             "wrong", ["blocks", "huge", False]]
    assert layout_of(saved, original, {"reviews"}) == [Slot("reviews", "full", True), Slot("blocks", "side"),
                                                        Slot("dates", "side")]
    assert layout_of([], original, set()) == [Slot("dates", "main"), Slot("blocks", "side"), Slot("reviews", "side")]
    assert layout_of(None, original, set()) == layout_of([], original, set())


def edit_page(conn) -> tuple[TodayPage, dict, list]:
    layouts: dict = {"today": []}
    page = TodayPage(conn, Progress(), Practice(0, None), layouts=layouts)
    MADE.append(page)
    page.clock = lambda: EVENING
    kept = []
    page.layout_editor.keep = lambda path, value: kept.append((path, value))
    page.refresh()
    return page, layouts, kept


def cards_of(page) -> list[tuple[str, str]]:
    board = page.board
    return [(board.itemAt(number).widget().objectName(), board.values[number]) for number in range(board.count())
            if board.itemAt(number).widget().isVisibleTo(page)]


def test_today_cards_move_change_their_size_and_hide(qapp):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    add_document(conn, subject, "C1.pdf", "cours", [40, 30])
    page, layouts, kept = edit_page(conn)
    assert cards_of(page) == [("dates", "main"), ("blocks", "side"), ("subjects", "main"), ("reviews", "side"),
                              ("vacations", "side")]   # the original (no exam in its revision days)
    assert not visible(page, QPushButton, "layout_before")   # no bar until "Edit layout"
    page.edit_button.click()
    assert page.edit_button.isChecked() and page.edit_button.text() == "Done"
    assert visible(page, QPushButton, "layout_original")
    # The dates and the blocks have no "Hide"; the others do.
    hides = {button.parentWidget().parentWidget().objectName() for button in visible(page, QPushButton, "layout_hide")}
    assert hides == {"subjects", "reviews", "vacations"} == TODAY_HIDEABLE - {"exams"}
    # The vacations before the reviews: they swap in their track.
    page.layout_editor.move("vacations", -1)
    assert [card for card, _place in cards_of(page)][-2:] == ["vacations", "reviews"]
    # The blocks in the big place, the dates beside them: the dates smaller, the blocks bigger.
    page.layout_editor.resize("dates", -1)
    page.layout_editor.resize("blocks", 1)
    assert cards_of(page)[:2] == [("dates", "side"), ("blocks", "main")]
    page.layout_editor.resize("subjects", 1)
    assert ("subjects", "full") in cards_of(page)
    # Hidden: shown while you edit (with "Show this card again"), gone once you are done.
    page.layout_editor.set_hidden("reviews", True)
    assert ("reviews", "side") in cards_of(page) and visible(page, QPushButton, "layout_show")
    page.edit_button.click()
    assert "reviews" not in [card for card, _place in cards_of(page)] and not visible(page, QPushButton, "layout_hide")
    # Kept in config.json (quietly), and still so after the page is built again.
    assert kept[-1][0] == ("layouts", "today") and ["reviews", "side", True] in layouts["today"]
    page.refresh()
    page._shown = None
    page.refresh()
    assert "reviews" not in [card for card, _place in cards_of(page)] and cards_of(page)[0] == ("dates", "side")
    # "Back to the original".
    page.edit_button.click()
    page.original_button.click()
    assert layouts["today"] == [] and cards_of(page)[:2] == [("dates", "main"), ("blocks", "side")]
    page.edit_button.click()


def test_a_subjects_dates_beside_under_or_hidden(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    add_document(conn, subject, "C1.pdf", "cours", [40, 30])
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    page = window.subject_page
    window.show_subject("Analyse")
    editor = page.layout_editor
    assert [(slot.card, slot.place) for slot in editor.slots] == [("week", "main"), ("dates", "side")]
    page.edit_button.click()
    # The week cannot hide; the dates can, and go under the week across the whole width.
    week_bar = [button for button in page.group_area.findChildren(QPushButton) if button.objectName().startswith(
        "layout_") and button.isVisibleTo(page)]
    assert "layout_hide" not in [button.objectName() for button in week_bar]
    editor.resize("dates", 1)
    editor.resize("dates", 1)
    assert [(slot.card, slot.place) for slot in editor.slots] == [("week", "main"), ("dates", "full")]
    editor.set_hidden("dates", True)
    page.edit_button.click()
    assert page.dates_card.isHidden() and window.config["layouts"]["subject"][1] == ["dates", "full", True]
    window.show_subject("Analyse")   # another refresh: still hidden
    assert page.dates_card.isHidden()
    window.close()


def test_the_original_layout_of_today_is_the_one_before(qapp):
    # K24: the dates in the big place and the blocks beside them; the subjects under the dates, the others beside.
    assert TODAY_CARDS[:3] == [("dates", "main"), ("blocks", "side"), ("subjects", "main")]
