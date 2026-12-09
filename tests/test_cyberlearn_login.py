"""Checks for part 17b, the Cyberlearn login: when the app reminds you (every 2 days, or a new
Cyberlearn date since your last login), the reminder pop-up and its "Log in", the session kept in
memory only (the Settings page's login row), and the real login window with its off-the-record
browser, pointed at a closed local address (no internet)."""
from datetime import datetime, timedelta

from PySide6.QtCore import Qt
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWidgets import QLabel, QPushButton

from app import cyberlearn, db, popups
from app.config import load_config
from app.i18n import t
from app.ui.add_subject import SOURCE_CYBERLEARN
from app.ui.login_control import Session
from app.ui.main_window import PAGE_SETTINGS, MainWindow
from tests.test_cyberlearn import ICS, calendar, event
from tests.test_planner import add_subject
from tests.test_study import wait_until
from tests.test_today_page import MADE, visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

NOW = datetime(2026, 11, 16, 19, 30)
COURSE = "Technologies Internet (2026-2027)"


def linked_course(conn) -> int:
    web = add_subject(conn, "Web")
    cyberlearn.sync(conn, cyberlearn.parse(ICS), NOW - timedelta(days=5))
    cyberlearn.link(conn, COURSE, web)
    return web


def test_when_to_remind_you_to_log_in():
    conn = db.connect(":memory:")
    assert cyberlearn.login_reason(conn, NOW, 2) == ""              # no linked course: no reminder
    linked_course(conn)
    assert cyberlearn.login_reason(conn, NOW, 2) == "never"
    cyberlearn.log_login(conn, NOW - timedelta(days=1))
    assert cyberlearn.login_reason(conn, NOW, 2) == ""
    assert cyberlearn.login_reason(conn, NOW + timedelta(days=1), 2) == "days"
    # A new Cyberlearn date since the last login.
    cyberlearn.sync(conn, cyberlearn.parse(calendar(event("9", "TP 9 is due", ":20261201T235900"))), NOW)
    assert cyberlearn.login_reason(conn, NOW, 2) == "new"
    found = [found for found in popups.candidates(conn, NOW, login_days=2) if found.kind == "login"]
    assert found and found[0].data == {"reason": "new", "days": 1}
    assert not [found for found in popups.candidates(conn, NOW, login_days=None) if found.kind == "login"]
    view = popups.describe(popups.Message(1, "k", "login", False, None, {"reason": "days", "days": 3}, "", None, None,
                                          None, None), NOW.date())
    assert view.detail == t("pop_login_days", days=3) and view.buttons[0] == ("login", t("pop_login"))


def make_window(conn, tmp_path) -> MainWindow:
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path, config=load_config(config_path), config_path=config_path)
    MADE.append(window)
    return window


def test_the_session_stays_in_memory(qapp, tmp_path):
    conn = db.connect(":memory:")
    linked_course(conn)
    window = make_window(conn, tmp_path)
    opened = []

    def pretend_login() -> None:
        opened.append(True)
        window.login.finish(Session("cyberlearn.hes-so.ch", [("MoodleSession", "abc", "cyberlearn.hes-so.ch", "/")],
                                    "Mozilla/5.0", NOW))

    window.login.open_window = pretend_login
    window.login.clock = lambda: NOW
    # The reminder's "Log in" opens the login.
    message = popups.save(conn, [popups.Candidate(f"login:{NOW.date()}", "login", None,
                                                  {"reason": "never", "days": 0})], NOW)[0]
    window.popups.answer(message.id, "login")
    assert opened == [True] and window.login.logged_in()
    assert cyberlearn.last_login(conn) == NOW
    # Logged in: no reminder.
    window.popups.clock = lambda: NOW
    assert not [found for found in popups.candidates(conn, NOW, login_days=None) if found.kind == "login"]
    window.show_page(PAGE_SETTINGS)
    page = window.settings_page
    assert visible(page, QLabel, "login_state")[0].text() == t("login_state_in", time="19:30")
    visible(page, QPushButton, "logout")[0].click()
    assert not window.login.logged_in()
    assert visible(page, QLabel, "login_state")[0].text() == t("login_state_out")
    assert visible(page, QPushButton, "login")
    # Nothing of the session was saved: only the moment of the login.
    assert "abc" not in str(conn.execute("SELECT * FROM cyberlearn_logins").fetchall())
    window.close()


def test_the_login_window_keeps_only_cyberlearn_cookies_in_memory(qapp, tmp_path):
    conn = db.connect(":memory:")
    window = make_window(conn, tmp_path)
    window.config["cyberlearn"]["site"] = "http://127.0.0.1:9"     # a closed local port: no internet
    sessions = []
    window.login.message.connect(lambda text: sessions.append(window.login.session))
    window.login.login()
    login = window.login.window
    assert login is not None and login.profile.isOffTheRecord()
    moodle = QNetworkCookie(b"MoodleSession", b"abc123")
    moodle.setDomain("127.0.0.1")
    eduid = QNetworkCookie(b"_idp_session", b"secret")
    eduid.setDomain("login.eduid.ch")
    login._cookie_added(moodle)
    login._cookie_added(eduid)
    login.checked(False)                    # a page still asks for the login: nothing happens
    assert not window.login.logged_in()
    login.checked(True)
    wait_until(qapp, lambda: window.login.window is None)
    session = window.login.session
    assert [cookie[0] for cookie in session.cookies] == ["MoodleSession"] and session.host == "127.0.0.1"
    assert session.user_agent.startswith("Mozilla")
    window.close()


def test_the_login_from_add_subject_can_be_used_and_read_my_courses_comes_back(qapp, tmp_path):
    """41c: opened from Add subject (a window that blocks the others), the login window blocks it in turn, and "Read
    my courses" comes back when the login closes without a session, when the reading fails and while a download
    runs."""
    conn = db.connect(":memory:")
    window = make_window(conn, tmp_path)
    window.config["cyberlearn"]["site"] = "http://127.0.0.1:9"     # a closed local port: no internet
    seen = []

    def answer(dialog) -> bool:
        dialog.source_buttons[SOURCE_CYBERLEARN].setChecked(True)
        dialog.setModal(True)
        dialog.show()
        button = dialog.read_button
        button.click()                                     # no session: the login window opens
        seen.append(window.login.window.windowModality())
        window.login.window.reject()                       # closed with no login
        seen.append((button.isEnabled(), button.text()))
        window.login.session = Session("127.0.0.1", [], "Mozilla/5.0", NOW)
        button.click()                                     # nothing answers: the reading fails
        assert not button.isEnabled() and button.text() == t("cyberlearn_reading")
        wait_until(qapp, lambda: not window.cyberlearn.busy(), seconds=20)
        seen.append(button.isEnabled())
        window.cyberlearn.job = "a download"
        button.click()
        window.cyberlearn.job = None
        seen.append(button.isEnabled())
        dialog.hide()
        return False

    window.ask_add_subject = answer
    window.add_subject()
    assert seen == [Qt.WindowModality.ApplicationModal, (True, t("cyberlearn_read_courses")), True, True]
    window.login.session = None
    window.login.login()                                   # from the main window: not modal, as before
    assert window.login.window.windowModality() == Qt.WindowModality.NonModal
    window.login.window.reject()
    window.close()
