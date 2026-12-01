"""Shared helpers for the tests (pytest reads this file by itself). P8: guards for every test, so that no test, even
one written in a hurry, reaches the internet, the real Claude, the real Recycle Bin, a PowerShell window, the user's
own data or the screen."""
import hashlib
import os
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import pytest

# Draw windows in memory instead of on the screen, so the tests run quietly. P8: always (with `setdefault`, a value
# set before the run showed every window and card of the tests on the user's screen).
os.environ["QT_QPA_PLATFORM"] = "offscreen"

# The app's small movements are switched off (part D1): a test never waits for a movement. The
# tests of the movements themselves (test_motion.py) switch them on and move the time by hand.
from app.ui import motion  # noqa: E402 (after the line above, which Qt must read first)

motion.set_enabled(False)


@pytest.fixture(scope="session")
def qapp():
    """One Qt application, shared by all window tests."""
    from PySide6.QtCore import QCoreApplication, Qt
    from PySide6.QtWidgets import QApplication

    # QtWebEngine (the Cyberlearn login, 17b) needs this before the application is made.
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication.instance() or QApplication([])
    PLAIN_LOOK.extend(_look(app))
    return app


# ----- P8: the guards for every test -----

LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost")
PLAIN_LOOK: list = []   # the application's look right after it was made (no theme)


OLLAMA_PORT = 11434


def _local(host) -> bool:
    host = host.decode() if isinstance(host, bytes) else str(host or "")
    return host in LOCAL_HOSTS or host.startswith("127.")


def _look(app) -> tuple:
    from PySide6.QtGui import QPalette

    from app.ui.theme import theme

    return app.styleSheet(), QPalette(app.palette()), app.style().name(), app.font(), theme._current


@pytest.fixture(autouse=True)
def nothing_real(monkeypatch, tmp_path):
    """P8: the real world is out of reach in every test; a test that needs one of these gives its own pretend one
    (it replaces the same name). A guard that is hit fails the test, also when the code under test caught the
    error (a thread, a Qt slot)."""
    from PySide6.QtWidgets import QApplication, QDialog, QToolTip

    from app import config, db, deleting, paths, reading
    from app import ai as providers
    from app.ai import claude_cli, codex_cli, keys
    from app.ai.provider import NotAvailable
    from app.ui import (ai_connection, calendar_control, login_control, motion, popup_control, remake_dialog,
                        settings_page)

    hits: list[str] = []

    def hit(what: str) -> RuntimeError:
        hits.append(what)
        return RuntimeError(f"a test {what}")

    # The internet: only this PC (the tests' own small web sites).
    real_getaddrinfo, real_connect = socket.getaddrinfo, socket.socket.connect

    def getaddrinfo(host, *args, **kwargs):
        if not _local(host):
            raise OSError(str(hit(f"tried to reach the internet ({host})")))
        return real_getaddrinfo(host, *args, **kwargs)

    def connect(self, address):
        if isinstance(address, tuple) and not _local(address[0]):
            raise OSError(str(hit(f"tried to reach the internet ({address[0]})")))
        if isinstance(address, tuple) and len(address) > 1 and address[1] == OLLAMA_PORT:
            raise OSError(str(hit("tried to reach the real Ollama on this PC")))   # R4c: a real model, never
        return real_connect(self, address)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", connect)

    def no_real_claude(self):
        # Like a PC without Claude Code; a test that plays Claude gives its own command.
        if self.command:
            return list(self.command)
        raise NotAvailable("not_installed")

    monkeypatch.setattr(claude_cli.ClaudeCliProvider, "program", no_real_claude)
    monkeypatch.setattr(codex_cli.CodexCliProvider, "program", no_real_claude)   # R4: ChatGPT's tool too

    class NoRealKeys:
        """R4b: Windows' real Credential Manager is out of reach (a test that needs keys gives its own store)."""

        def read(self, target):
            raise hit("tried to read Windows' real Credential Manager")

        def write(self, target, secret):
            raise hit("tried to write into Windows' real Credential Manager")

        def delete(self, target):
            raise hit("tried to remove from Windows' real Credential Manager")

    monkeypatch.setattr(keys, "STORE", NoRealKeys())

    def no_browser(self, address, *_arguments):
        raise hit(f"tried to open a page in the real browser ({address})")

    monkeypatch.setattr(settings_page.SettingsPage, "open_link", no_browser)

    def no_recycle_bin(path):
        raise hit(f"tried to use the real Recycle Bin ({path})")

    monkeypatch.setattr(deleting, "move_to_trash", no_recycle_bin)

    def no_terminal(command):
        raise hit("tried to open a PowerShell window")

    monkeypatch.setattr(ai_connection, "open_terminal", no_terminal)

    def no_calendar(url):
        raise OSError(str(hit("tried to read the real Cyberlearn calendar")))

    monkeypatch.setattr(calendar_control, "fetch", no_calendar)
    real_login = login_control.LoginControl._open_window

    def local_login_only(self):
        if not _local(urlsplit(self.site()).hostname):
            raise hit(f"tried to open the real login page ({self.site()})")
        real_login(self)

    monkeypatch.setattr(login_control.LoginControl, "_open_window", local_login_only)
    monkeypatch.setattr(popup_control, "play_sound", lambda: None)
    # O16: the files' text is read in the test's own process (a small program for each reading would make the run
    # slower); tests/test_reading.py runs the real small program.
    monkeypatch.setattr(reading, "run_program", reading.in_process)

    # The user's own data: the paths the app's modules keep point into the test's folder, and the real database
    # and config.json cannot be opened or written.
    data = tmp_path / "data"
    monkeypatch.setattr(settings_page, "DATA_DIR", data)
    monkeypatch.setattr(settings_page, "LOG_PATH", data / "app.log")
    monkeypatch.setattr(remake_dialog, "DATA_DIR", data)   # R8's copy of the database
    monkeypatch.setattr(providers, "CLAUDE_WORK_DIR", data / "claude_cwd")
    monkeypatch.setattr(providers, "CODEX_WORK_DIR", data / "codex_cwd")

    def refuse_the_real(function, real: set[Path], what: str):
        def call(path, *args, **kwargs):
            if str(path) != ":memory:" and Path(path).resolve() in real:
                raise hit(f"tried to use the user's own {what}")
            return function(path, *args, **kwargs)
        return call

    # C4d: the user's data are the installed Revi's (%LOCALAPPDATA%\Revi) since 2026-12-01, the project's before.
    installed = paths.home_of(True, os.environ)
    real_db = {paths.DB_PATH.resolve(), (installed / "data" / "study.db").resolve()}
    real_config = {paths.CONFIG_PATH.resolve(), (installed / "config.json").resolve()}
    monkeypatch.setattr(db, "connect", refuse_the_real(db.connect, real_db, "database"))
    monkeypatch.setattr(db, "open_copy", refuse_the_real(db.open_copy, real_db, "database"))
    monkeypatch.setattr(config, "load_config", refuse_the_real(config.load_config, real_config, "config.json"))
    monkeypatch.setattr(config, "save_config", refuse_the_real(config.save_config, real_config, "config.json"))
    monkeypatch.setattr(settings_page, "save_config", refuse_the_real(settings_page.save_config, real_config,
                                                                      "config.json"))

    # A window that waits for an answer the test does not give: it is closed at once and the test fails, instead
    # of the whole run hanging.
    def unanswered(self, *args):
        hits.append(f"left a window waiting for an answer ({type(self).__name__})")
        return 0

    monkeypatch.setattr(QDialog, "exec", unanswered)
    yield
    if QApplication.instance() is not None:
        QToolTip.hideText()
    motion.set_enabled(False)
    assert not hits, "; ".join(hits)


@pytest.fixture(autouse=True, scope="module")
def plain_look_between_modules():
    """P8: a module's tests may share a look; the next module starts from the plain one again, so that no test
    depends on the theme another test left."""
    yield
    from PySide6.QtWidgets import QApplication

    from app.ui.theme import theme

    app = QApplication.instance()
    if app is None or not PLAIN_LOOK:
        return
    style_sheet, palette, style, font, current = PLAIN_LOOK
    if app.styleSheet() != style_sheet:
        app.setStyleSheet(style_sheet)
    if app.style().name() != style:
        app.setStyle(style)
    if app.palette() != palette:
        app.setPalette(palette)
    if app.font() != font:
        app.setFont(font)
    app.styleHints().unsetColorScheme()
    theme._current = current


class TestSite:
    """A tiny web site for the tests, running on this PC only (no internet).
    It answers "not changed" (304) when asked with the right ETag, like real servers.
    `required_cookie` (part 17c): every page but /login/ then needs this cookie, else the site sends
    you to /login/index.php, like Moodle when the session ended. A POST is answered from
    pages["POST <path>"]."""

    __test__ = False  # tells pytest: this is not a test class

    def __init__(self):
        self.pages: dict = {}      # path -> (status, content type, body, headers), or a function
        self.requests: list = []   # every path asked for, in order ("POST <path>" for a POST)
        self.posted: list = []     # the bodies of the POST requests
        self.required_cookie = ""
        site = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                site.requests.append(self.path)
                self.answer(self.path)

            def do_POST(self):
                site.posted.append(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                site.requests.append("POST " + self.path)
                self.answer("POST " + self.path)

            def answer(self, key):
                if (site.required_cookie and site.required_cookie not in (self.headers.get("Cookie") or "")
                        and not self.path.startswith("/login/")):
                    self.send_response(303)
                    self.send_header("Location", site.url + "/login/index.php")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                answer = site.pages.get(key)
                if callable(answer):
                    answer = answer()
                if answer is None:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status, content_type, body, headers = answer
                # Q8b: a page may give its own ETag (GitLab Pages gives every file a new one at each publication).
                etag = headers.get("ETag") or '"' + hashlib.sha256(body).hexdigest()[:16] + '"'
                if status == 200 and self.headers.get("If-None-Match") == etag:
                    self.send_response(304)
                    self.send_header("ETag", etag)
                    self.end_headers()
                    return
                self.send_response(status)
                if content_type:
                    self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                if status == 200:
                    self.send_header("ETag", etag)
                for name, value in headers.items():
                    if name != "ETag":
                        self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass  # keep the test output quiet

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}"

    def add(self, path, body, content_type="text/html; charset=utf-8", status=200, headers=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.pages[path] = (status, content_type, body, headers or {})

    def answer_with(self, path, function):
        """Each request to `path` calls `function()` to get the answer."""
        self.pages[path] = function

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def course_site():
    site = TestSite()
    yield site
    site.close()


@pytest.fixture
def other_site():
    """A second, different site (another port = another site)."""
    site = TestSite()
    yield site
    site.close()


@pytest.fixture(autouse=True)
def no_real_shortcuts(monkeypatch, tmp_path):
    """No test may touch Windows' real Startup folder or Start menu, or run PowerShell (Stage 16):
    the shortcut folders are in the test's own folder, and a test that makes a shortcut gives its
    own pretend PowerShell."""
    from app import autostart

    monkeypatch.setattr(autostart, "startup_folder", lambda: tmp_path / "Startup")
    monkeypatch.setattr(autostart, "start_menu_folder", lambda: tmp_path / "Programs")

    def no_powershell(command, environment):
        raise RuntimeError("a test tried to run PowerShell")

    monkeypatch.setattr(autostart, "run", no_powershell)


@pytest.fixture(autouse=True)
def hidden_windows_build_at_once(monkeypatch):
    """32c: the app builds a hidden window's subject cards, files' table and changed pages when it shows; the tests
    read them at once from hidden windows, so here they are built as before (a test of 32c sets it back)."""
    from app.ui.main_window import MainWindow

    monkeypatch.setattr(MainWindow, "build_while_hidden", True)
