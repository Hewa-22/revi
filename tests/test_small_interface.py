"""Checks for part 5m (stage 4), P43: the page's "?" reads its text when clicked and keeps its size when pressed; Enter
opens the search result chosen with the arrows; a tick keeps an activity with two hand-ins in its place; nothing
runs while the window is hidden; new website settings reach the school account at once; a second start opens the
first copy's window; windows used once are deleted; the calendar's reading is waited for at quit."""
import time

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QStyle, QStyleOptionButton, QWidget

from app import dates_store, db, single_copy
from app.ui import calendar_control, motion, widgets
from app.ui.main_window import PAGE_TODAY, MainWindow
from app.ui.search_box import SearchBox
from app.ui.theme import theme
from app.ui.two_panes import TwoPanePage
from app.ui.work_progress import Work, WorkRing
from tests.test_dates import EXAM, RENDU, course, day  # noqa: F401  (course: a pytest fixture)
from tests.test_planner import add_document
from tests.test_search import course as search_course
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)


def test_the_pages_question_mark_shows_the_text_it_got_later_and_keeps_its_size(qapp, monkeypatch):
    from app.ui.theme import theme

    page = TwoPanePage()
    MADE.append(page)
    page.set_help("What this page is for")
    shown = []
    monkeypatch.setattr(widgets.QToolTip, "showText", lambda _where, text, _widget=None: shown.append(text))
    page.help.click()
    assert shown and "What this page is for" in shown[0]
    # Pressed, the "?" keeps its room for its sign (the general pressed rule gave it a padding of 16 px).
    look = theme.Theme("light")
    look.apply(qapp)
    monkeypatch.setattr(theme, "_current", look)
    button = widgets.help_button("Help")
    MADE.append(button)
    button.ensurePolished()
    option = QStyleOptionButton()
    button.initStyleOption(option)
    option.state |= QStyle.StateFlag.State_Sunken
    contents = button.style().subElementRect(QStyle.SubElement.SE_PushButtonContents, option, button)
    assert contents.width() >= button.fontMetrics().horizontalAdvance("?")


def test_enter_opens_the_result_chosen_with_the_arrows(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject, _lecture = search_course(conn)
    other = add_document(conn, subject, "C4.pdf", "cours", [30])
    conn.execute("UPDATE files SET ai_name = 'Cours 4 - Thévenin et Norton' WHERE id = ?", (other,))
    box = SearchBox(conn)
    MADE.append(box)
    opened = []
    box.chosen.connect(opened.append)
    box.setText("thevenin")   # two lectures
    box.run()
    assert len(box.hits) >= 2
    box.completer.popup().setCurrentIndex(box.model.index(1, 0))   # the arrow down, twice
    second = box.hits[1]
    box._first()                                                 # Enter
    assert opened == [second]
    box.completer.popup().hide()


def test_a_tick_keeps_an_activity_with_two_hand_ins_where_it_was(course):  # noqa: F811
    conn, _, answer = course
    answer("a01/index.html", deadlines=[EXAM, RENDU, dict(RENDU, title_fr="TP01 : site en ligne", date=day(3))])
    tp = next(each for each in dates_store.activity_items(conn) if each.work == ("tp", "1"))
    assert tp.due_date == day(1) and len(tp.hand_ins) == 2
    dates_store.set_done(conn, tp, True)                      # the TP itself: both hand-ins at once
    tp = next(each for each in dates_store.activity_items(conn) if each.work == ("tp", "1"))
    assert tp.done and tp.due_date == day(1)                  # not day(3): the row stays where it was


def test_nothing_runs_while_the_window_is_hidden(qapp, tmp_path, monkeypatch):
    conn = db.connect(":memory:")
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    window.show_page(PAGE_TODAY)
    made = []
    monkeypatch.setattr(window.today_page, "refresh", lambda: made.append(True))
    window._today_tick()                       # the 5 minutes' clock, the window in the tray
    assert made == []
    window.show()
    qapp.processEvents()                       # back from the tray: Today follows the clock at once
    assert made
    made.clear()
    window._today_tick()
    assert made == [True]
    window.close()
    # The moving line of a long work stops while nobody sees it, and goes on when its window comes back.
    motion.set_enabled(True)
    try:
        holder = QWidget()
        MADE.append(holder)
        button = QPushButton("Check", holder)
        work = Work("Check")
        ring = WorkRing(button, work)
        holder.show()
        work.begin(lambda: None, "busy")
        assert ring.timer.isActive()
        holder.hide()
        ring._step()
        assert not ring.timer.isActive()
        holder.show()
        assert ring.timer.isActive()
        work.end()
    finally:
        motion.set_enabled(False)


def test_new_website_settings_reach_the_school_account_at_once(qapp, tmp_path):
    conn = db.connect(":memory:")
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    window.config["websites"]["delay_seconds"] = 9
    window._setting_changed(("websites", "delay_seconds"))
    assert window.cyberlearn.settings.delay_seconds == 9 == window.crawl_settings.delay_seconds
    assert window.running_threads() == []
    window.close()


def test_a_second_start_opens_the_first_copys_window(qapp, tmp_path):
    """Both ends in one process cannot wait for each other: the second copy's own call (ask_first_copy) was tried
    with the first copy in another process (the batch of checks of stage 4)."""
    from PySide6.QtNetwork import QLocalSocket

    first = single_copy.FirstCopy(tmp_path / "app.lock")
    assert first.listening
    asked = []
    first.open_requested.connect(lambda: asked.append(True))
    second = QLocalSocket()
    second.connectToServer(single_copy.pipe_name(tmp_path / "app.lock"))
    assert second.waitForConnected(2000)
    second.write(single_copy.OPEN)
    for _ in range(50):
        qapp.processEvents()
        if asked:
            break
        time.sleep(0.01)
    assert asked == [True]
    # Both ends closed and deleted here, with Qt's events let through: left to Python's collector, a read Windows
    # still had waiting on the pipe ended in freed memory during a later test.
    second.disconnectFromServer()
    for _ in range(20):
        qapp.processEvents()
    first.server.close()
    for made in (second, first):
        made.deleteLater()
        QCoreApplication.sendPostedEvents(made, QEvent.Type.DeferredDelete)
    for _ in range(5):
        qapp.processEvents()
    # Another copy of the app (a check's, with its own lock) never reaches this one.
    assert not single_copy.ask_first_copy(tmp_path / "other" / "app.lock")
    assert single_copy.pipe_name(tmp_path / "app.lock") != single_copy.pipe_name(tmp_path / "other" / "app.lock")


def test_every_pop_up_has_the_pop_up_cards_look(qapp, monkeypatch):
    """39: the tour's card, the help and work panels, the done message and a question are pop-up cards (`Card`: their
    colours, corners and shadow), as the pop-up cards themselves; a panel's card lines up under its button."""
    from app.ui.toast import Toast
    from app.ui.tour import TourCard
    from app.ui.work_progress import WorkPanel

    parent = QWidget()
    MADE.append(parent)
    parent.resize(600, 400)
    button = QPushButton("?", parent)
    button.setGeometry(100, 50, 30, 30)
    anchor = QWidget(parent)
    assert isinstance(TourCard(parent), widgets.Card) and isinstance(Toast(anchor).card, widgets.Card)
    panels = [widgets.HelpPanel("What this page is for.", lambda: None, parent), WorkPanel(Work("W", parent), parent)]
    for panel in panels:
        assert isinstance(panel.body, widgets.Card)
        panel.place_under(button, at_end=False)
        body = panel.body.geometry().translated(panel.pos())
        start = button.mapToGlobal(button.rect().topLeft())
        assert body.top() == start.y() + button.height() + theme.size("space-xs")
        assert body.left() == start.x() or body.left() == QApplication.primaryScreen().availableGeometry().left()
        panel.close()
    found = []
    monkeypatch.setattr(QDialog, "exec", lambda dialog: found.append(dialog.findChild(widgets.Card, "question_card"))
                        or 1)
    widgets.question(parent, "Title", "Sure?", "", [("no", "No", False), ("yes", "Yes", True)])
    assert isinstance(found[0], widgets.Card)


def test_a_window_used_once_is_deleted(qapp, monkeypatch):
    parent = QWidget()
    MADE.append(parent)
    # The question is answered "Yes" as it opens (the tests never wait for a window).
    monkeypatch.setattr(QDialog, "exec", lambda dialog: dialog.findChild(QPushButton, "answer:yes").click() or 1)
    assert widgets.question(parent, "Title", "Sure?", "", [("no", "No", False), ("yes", "Yes", True)]) == "yes"
    (dialog,) = parent.findChildren(QDialog)
    QCoreApplication.sendPostedEvents(dialog, QEvent.Type.DeferredDelete)
    assert not shiboken6.isValid(dialog)
    # A window whose download still runs is kept (until it ends, at the latest at quit).
    busy = QDialog(parent)
    busy.busy = lambda: True
    widgets.done_with(busy)
    QCoreApplication.sendPostedEvents(busy, QEvent.Type.DeferredDelete)
    assert shiboken6.isValid(busy)


def test_the_calendars_reading_is_waited_for_at_quit(qapp, monkeypatch):
    conn = db.connect(":memory:")
    control = calendar_control.CalendarControl(conn, {"cyberlearn": {"calendar_url": "https://127.0.0.1/cal.ics"}})

    def slow(_url: str) -> str:
        time.sleep(0.3)
        return "BEGIN:VCALENDAR\nEND:VCALENDAR"

    control.fetcher = slow
    control.check(quiet=True)
    thread = control.thread
    assert thread.isRunning()
    control.stop_now()
    assert not thread.isRunning()
    qapp.processEvents()
    assert conn.execute("SELECT COUNT(*) FROM calendar_checks").fetchone()[0] == 0   # its answer is dropped
    del thread
