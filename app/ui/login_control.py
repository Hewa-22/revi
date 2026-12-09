"""
The Cyberlearn login (part 17b): "Log in…" on the Settings page, or a reminder pop-up, opens the
login window (app/ui/cyberlearn_login.py). The session it brings back stays in memory only, until
the app closes or you click "Log out": only the moment of each login is saved. Part 17c uses the
session to read your courses (app/ui/cyberlearn_control.py).
"""
import logging
from dataclasses import dataclass
from datetime import datetime
from functools import partial

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication

from app import cyberlearn
from app.config import settings_group
from app.i18n import t

logger = logging.getLogger(__name__)

SITE = "https://cyberlearn.hes-so.ch"


@dataclass
class Session:
    """A Cyberlearn session, in memory only."""

    host: str
    cookies: list[tuple[str, str, str, str]]   # (name, value, domain, path) of Cyberlearn's cookies
    user_agent: str                            # the login window's browser: 17c reads with the same one
    since: datetime


class LoginControl(QObject):
    """Logged in to Cyberlearn, or not."""

    changed = Signal()     # logged in or out: the Settings page follows
    message = Signal(str)  # the small "done" message
    closed = Signal()      # the login window closed (logged in or not)

    def __init__(self, conn, config: dict, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.config = config
        self.parent_window = parent
        self.session: Session | None = None
        self.window = None
        self.clock = datetime.now
        self.open_window = self._open_window   # the tests replace it (no browser in a test)

    def _group(self) -> dict:
        return settings_group(self.config, "cyberlearn")

    def site(self) -> str:
        return str(self._group().get("site") or SITE).strip().rstrip("/")

    def reminder_days(self) -> int:
        try:
            return max(1, int(self._group().get("login_reminder_days", 2)))
        except (TypeError, ValueError):
            return 2

    def logged_in(self) -> bool:
        return self.session is not None

    def login(self) -> None:
        """Open the login window (or bring it to the front)."""
        if self.window is not None:
            self.window.raise_()
            self.window.activateWindow()
            return
        self.open_window()

    def _open_window(self) -> None:
        # Imported here: QtWebEngine (a whole browser) loads only when you log in.
        from PySide6.QtWebEngineCore import QWebEngineProfile

        from app.ui.cyberlearn_login import LoginWindow

        # No storage name: an off-the-record profile, nothing written on disk. Its parent lives longer
        # than the window: the window's page must be deleted before its profile.
        profile = QWebEngineProfile(self)
        self.window = LoginWindow(self.site(), profile, self.parent_window)
        if QApplication.activeModalWidget() is not None:
            # Opened from a window that blocks the others (Add subject): it must block that one in turn, or you
            # could not type in it (41c).
            self.window.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.window.logged_in.connect(self.finish)
        self.window.finished.connect(partial(self._closed, self.window, profile))
        self.window.show()

    def _closed(self, window, profile, _result: int) -> None:
        window.deleteLater()
        profile.deleteLater()
        self.window = None
        self.closed.emit()

    def finish(self, session: Session) -> None:
        """The login window saw you logged in."""
        self.session = session
        cyberlearn.log_login(self.conn, self.clock())
        logger.info("Logged in to Cyberlearn (%d cookies of %s, kept in memory)", len(session.cookies), session.host)
        self.message.emit(t("login_done"))
        self.changed.emit()

    def logout(self) -> None:
        """Forget the session (it was only in memory)."""
        self.session = None
        self.message.emit(t("logout_done"))
        self.changed.emit()

    def expire(self) -> None:
        """Cyberlearn ended the session (17c saw its login page): forget it, with no message."""
        self.session = None
        self.changed.emit()
