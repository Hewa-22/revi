"""
The Cyberlearn login window (part 17b): the real login page of Cyberlearn, and of SWITCH edu-ID,
inside the app. You type your password and your phone's code there yourself: the app never reads
them. The browser uses an off-the-record profile (nothing on disk); when a Cyberlearn page says you
are logged in, the window gives Cyberlearn's session cookies to LoginControl, which keeps them in
memory only, and closes. Imported only when you log in (QtWebEngine is a whole browser).
"""
from datetime import datetime
from urllib.parse import urlsplit

from PySide6.QtCore import QUrl, Signal
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QDialog, QHBoxLayout, QVBoxLayout

from app.i18n import t
from app.ui.login_control import Session
from app.ui.theme import theme
from app.ui.two_panes import muted
from app.ui.widgets import integrate_title_bar, push_button

# Moodle marks a page seen by someone who is not logged in: its body has the class "notloggedin".
LOGGED_IN_SCRIPT = "document.body ? !document.body.classList.contains('notloggedin') : false"


class LoginWindow(QDialog):
    """The login page in a small browser."""

    logged_in = Signal(object)   # a Session

    def __init__(self, site: str, profile: QWebEngineProfile, parent=None):
        super().__init__(parent)
        self.site = site.rstrip("/")
        self.host = urlsplit(self.site).hostname or ""
        self.profile = profile
        self.done_once = False
        self.cookies: dict[tuple[str, str, str], str] = {}   # (name, domain, path) -> value
        self.setWindowTitle(t("login_window"))
        self.resize(theme.size("login-width"), theme.size("login-height"))
        profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
        profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
        profile.cookieStore().cookieAdded.connect(self._cookie_added)
        profile.cookieStore().cookieRemoved.connect(self._cookie_removed)
        self.view = QWebEngineView(self)
        self.page = QWebEnginePage(profile, self.view)
        self.view.setPage(self.page)
        self.page.loadFinished.connect(self._loaded)
        cancel = push_button(t("cancel"))
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addWidget(muted(t("login_note"), "small"), stretch=1)
        buttons.addWidget(cancel)
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.size("space-sm"))
        layout.addWidget(self.view, stretch=1)
        layout.addLayout(buttons)
        integrate_title_bar(self)
        self.view.load(QUrl(f"{self.site}/login/index.php"))

    def _cyberlearn_cookie(self, cookie) -> tuple[str, str, str] | None:
        """The key of one of Cyberlearn's own cookies (not edu-ID's), or None."""
        domain = (cookie.domain() or self.host).lstrip(".")
        if not self.host or not (domain == self.host or self.host.endswith("." + domain)):
            return None
        return bytes(cookie.name()).decode(errors="replace"), domain, cookie.path() or "/"

    def _cookie_added(self, cookie) -> None:
        key = self._cyberlearn_cookie(cookie)
        if key is not None:
            self.cookies[key] = bytes(cookie.value()).decode(errors="replace")

    def _cookie_removed(self, cookie) -> None:
        key = self._cyberlearn_cookie(cookie)
        if key is not None:
            self.cookies.pop(key, None)

    def _loaded(self, ok: bool) -> None:
        if ok and not self.done_once and self.page.url().host() == self.host:
            self.page.runJavaScript(LOGGED_IN_SCRIPT, 0, self.checked)

    def checked(self, result) -> None:
        """The page's answer: logged in, or not yet (edu-ID's pages are not asked)."""
        if result is True and not self.done_once:
            self.done_once = True
            cookies = [(name, value, domain, path) for (name, domain, path), value in self.cookies.items()]
            self.logged_in.emit(Session(self.host, cookies, self.profile.httpUserAgent(), datetime.now()))
            self.accept()
