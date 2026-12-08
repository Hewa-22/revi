"""Checks for step 5b of the tenth round (PLAN.md point 27): O3 no lag while the AI works (only the page shown, only
the rows that changed, a burst of changes is one refresh), O8 a list's buttons only when it has something, O10 the
explanations under the mouse as big as their text, under the thing they explain. Nothing is shown on the screen."""
from datetime import date, datetime, timedelta

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QLabel, QTableWidget, QTableWidgetItem

from app import analysis_store, db, popups
from app.ui import main_window, widgets
from app.ui.main_window import PAGE_ACTIVITIES, PAGE_AI, PAGE_FILES, PAGE_SUBJECTS, PAGE_TODAY, MainWindow
from app.ui.theme import theme
from tests.test_analysis_control import course, wait_until  # noqa: F401  (course: two files found by a scan)
from tests.test_planner import add_date, add_document, add_subject
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the windows are deleted after each test)


def shown_window(qapp, conn, folder) -> MainWindow:
    """A main window that is shown (as in the app) but never on the screen."""
    window = MainWindow(conn, folder)
    MADE.append(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    window.show()
    qapp.processEvents()
    return window


def change(window) -> None:
    """One job started or ended, the first one for a while."""
    window.refresh_timer.stop()
    window._refresh_waiting = False
    window.analysis.changed.emit()


def test_the_files_table_follows_when_shown_and_only_its_changed_rows(qapp, course):
    conn, etudes = course
    window = shown_window(qapp, conn, etudes)
    first, second = [row["id"] for row in window.analysis.rows()]
    window.show_page(PAGE_TODAY)
    analysis_store.set_state(conn, [first], "queued")
    change(window)
    assert window._table_dirty and window._cards_dirty                # not built for pages that are not shown
    window.show_page(PAGE_FILES)
    state = {window.files[number]["id"]: window.table.item(number, 3).data(main_window.BADGE_ROLE) for number in (0, 1)}
    assert state == {first: "queued", second: "waiting"} and not window._table_dirty
    kept = {window.files[number]["id"]: window.table.item(number, 3) for number in (0, 1)}
    analysis_store.set_state(conn, [second], "queued")
    change(window)
    rows = {window.files[number]["id"]: window.table.item(number, 3) for number in (0, 1)}
    assert rows[first] is kept[first] and rows[second] is not kept[second]   # only the changed row is written again
    assert rows[second].data(main_window.BADGE_ROLE) == "queued"
    window.show_page(PAGE_SUBJECTS)
    assert not window._cards_dirty
    window.close()


def test_in_the_tray_a_change_builds_nothing_until_the_window_shows(qapp, course, monkeypatch):
    """32c: hidden in the tray, a change only marks the cards, the table and the page it touches; showing the window
    builds what its page shows, before the first paint; the rest waits for its page."""
    monkeypatch.setattr(MainWindow, "build_while_hidden", False)   # the app (conftest builds at once for the tests)
    conn, etudes = course
    window = shown_window(qapp, conn, etudes)
    first, second = [row["id"] for row in window.analysis.rows()]
    window.show_page(PAGE_FILES)
    window.hide()                                                   # closed to the tray
    analysis_store.set_state(conn, [first], "queued")
    change(window)
    states = {window.files[number]["id"]: window.table.item(number, 3).data(main_window.BADGE_ROLE) for number in (0, 1)}
    assert states == {first: "waiting", second: "waiting"}         # not built in the tray
    assert window._table_dirty and window._cards_dirty
    pages = []
    monkeypatch.setattr(window.activities_page, "refresh", lambda *args: pages.append("activities"))
    window._refresh_pages(window.activities_page)
    assert pages == [] and window._stale_pages == {window.activities_page}
    window.show()
    qapp.processEvents()
    states = {window.files[number]["id"]: window.table.item(number, 3).data(main_window.BADGE_ROLE) for number in (0, 1)}
    assert states == {first: "queued", second: "waiting"} and not window._table_dirty
    assert window._cards_dirty and pages == [] and not window._stale_pages   # not shown: built when it opens
    window.show_page(PAGE_SUBJECTS)
    assert not window._cards_dirty
    window.show_page(PAGE_ACTIVITIES)
    window.hide()
    window._refresh_pages(window.activities_page)
    window.show()
    qapp.processEvents()
    assert pages == ["activities", "activities"]                    # opening it, then the window shown on it
    window.close()


def test_a_burst_of_changes_is_one_refresh_now_and_one_after_the_gap(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(main_window, "REFRESH_GAP_MS", 20)
    window = shown_window(qapp, db.connect(":memory:"), tmp_path)
    calls = []
    monkeypatch.setattr(window, "refresh", lambda pages=True: calls.append(pages))
    window.refresh_timer.stop()
    for _ in range(5):
        window.analysis.changed.emit()
    assert calls == [False] and window._refresh_waiting                 # no new results: not Today's plan again
    wait_until(qapp, lambda: len(calls) == 2)
    window.analysis.saved_results += 1                                  # a job saved its answers
    change(window)
    assert calls == [False, False, True]
    window.close()


def test_the_pages_of_results_follow_only_new_results(qapp, tmp_path, monkeypatch):
    window = shown_window(qapp, db.connect(":memory:"), tmp_path)
    window.show_page(PAGE_TODAY)
    today, queue = [], []
    monkeypatch.setattr(window.today_page, "refresh", lambda *args: today.append(1))
    monkeypatch.setattr(window.ai_page, "refresh_queue", lambda rows=None: queue.append(1))   # C2b: refresh()'s rows
    change(window)
    assert today == [] and queue == []                                  # Today's plan and the hidden AI page wait
    window.refresh()
    assert today == [1]
    window.show_page(PAGE_AI)
    change(window)
    assert queue == [1, 1]                                              # when it opens, then at the change
    window.close()


def test_a_hidden_page_is_built_again_when_it_opens(qapp, tmp_path, monkeypatch):
    """C2c: with the window shown, a change builds again only the page shown; the lecture, subject, practice,
    activities and deadlines pages are built when they open."""
    window = shown_window(qapp, db.connect(":memory:"), tmp_path)
    window.show_page(PAGE_TODAY)
    built = []
    pages = (window.lecture_page, window.subject_page, window.practice_page, window.activities_page,
             window.deadlines_page)
    for page in pages:
        monkeypatch.setattr(page, "refresh", lambda *args, page=page: built.append(page))
    window._study_changed()
    window._practice_changed()
    window._dates_changed()
    assert built == []
    window.show_page(main_window.PAGE_LECTURE)
    assert built == [window.lecture_page]
    window._dates_changed()
    window._practice_changed()
    assert len(built) > 1 and set(built) == {window.lecture_page}   # the page shown at once; the subject page waits
    window.show_page(main_window.PAGE_SUBJECT)
    assert built[-1] is window.subject_page
    window.close()


def test_the_buttons_of_an_empty_list_are_hidden(qapp, tmp_path, course):
    window = MainWindow(db.connect(":memory:"), tmp_path)
    MADE.append(window)
    page, inbox, dates = window.ai_page, window.inbox_page, window.deadlines_page
    page.refresh()
    inbox.refresh()
    dates.refresh()
    assert not any(button.isVisibleTo(page) for button in page.tick_buttons)
    assert not page.everything_button.isVisibleTo(page)
    assert not inbox.delete_read_button.isVisibleTo(inbox) and not dates.export_button.isVisibleTo(dates)
    window.close()

    conn, etudes = course                                               # two files to analyze, a date, a read message
    lecture = add_document(conn, add_subject(conn, "Web"), "C1.html", "cours", [30])
    add_date(conn, lecture, "examen", date.today() + timedelta(days=5), "Examen")
    (message,) = popups.save(conn, [popups.Candidate("quiet:x", "quiet", None, {"subject": "Web", "days": 3})],
                             datetime.now())
    popups.mark_read(conn, message.id, datetime.now())
    window = MainWindow(conn, etudes)
    MADE.append(window)
    page, inbox, dates = window.ai_page, window.inbox_page, window.deadlines_page
    page.refresh()
    inbox.refresh()
    dates.refresh()
    assert all(button.isVisibleTo(page) for button in page.tick_buttons) and page.everything_button.isVisibleTo(page)
    assert inbox.delete_read_button.isVisibleTo(inbox) and dates.export_button.isVisibleTo(dates)
    window.close()


def test_a_tooltip_is_as_big_as_its_text(qapp):
    widest = theme.size("tooltip-max-width")
    for text in ("<p>60 files</p>", "<p>" + "word " * 80 + "</p>", "A plain explanation " * 30):
        tip = QLabel(text)
        tip.setWordWrap(False)
        natural = tip.sizeHint()                                        # its text on one line
        widgets.fit_tip(tip)
        assert tip.wordWrap() and tip.width() == min(natural.width(), widest)
        assert tip.height() == tip.heightForWidth(tip.width())
        if natural.width() <= widest:
            assert tip.height() == natural.height()                     # one line, no empty space around it
        else:
            assert tip.height() > natural.height()                      # wrapped at the widest, not across the screen


def test_a_tooltip_goes_under_the_thing_it_explains():
    screen, size = QRect(0, 0, 1000, 800), QSize(200, 50)
    under = widgets.tip_position(QRect(100, 100, 80, 30), size, screen, right_to_left=False)
    assert under.x() == 100 and under.y() == 130 + theme.size("space-xs")
    arabic = widgets.tip_position(QRect(500, 100, 80, 30), size, screen, right_to_left=True)
    assert arabic.x() + size.width() == 580                             # from its start: its right end
    low = widgets.tip_position(QRect(100, 760, 80, 30), size, screen, right_to_left=False)
    assert low.y() + size.height() <= 760                               # no room under it: above it
    edge = widgets.tip_position(QRect(950, 100, 40, 30), size, screen, right_to_left=False)
    assert edge.x() + size.width() <= 1000                              # always on the screen


def test_in_a_table_the_tooltip_belongs_to_its_cell(qapp):
    table = QTableWidget(3, 2)
    for row in range(3):
        table.setItem(row, 1, QTableWidgetItem(f"row {row}"))
    table.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    table.show()
    qapp.processEvents()
    cell = table.visualRect(table.model().index(2, 1))
    rect = widgets.anchor_rect((table.viewport(), cell.center()))
    assert rect.size() == cell.intersected(table.viewport().rect()).size()
    assert rect.topLeft() == table.viewport().mapToGlobal(cell.topLeft())
    table.hide()
    assert widgets.anchor_rect((table.viewport(), QPoint(1, 1))) is None   # nothing shown: Qt's own place
    table.deleteLater()
