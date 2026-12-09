"""
K20 (the sixth round): the app keeps its size after a sleep or a new display driver. Every 15 seconds, each
screen's scale in Qt is compared with Windows' own (app/screens.py). When they differ at two checks in a row, Qt
reads the screens again; at the third, the app starts again: by itself when nothing would be cut (no AI call,
no download, no window open, no Cyberlearn login, which lives in memory only), else a card asks ("Restart now" /
"Later"). A copy started again for this never does it by itself a second time (it asks). Each screen's scale
goes into the log at the start and at every change. main.py starts it; never in the tests.
"""
import logging

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from app import screens

logger = logging.getLogger(__name__)

CHECK_MS = 15 * 1000
FIRST_CHECK_MS = 3 * 1000
READ_AGAIN_AT = 2   # checks in a row that differ
RESTART_AT = 3


class ScreenWatch(QObject):
    restart_requested = Signal(bool)   # True: the new copy starts in the tray only (nothing was open)

    def __init__(self, window, allow_quiet_restart: bool = True, parent=None):
        super().__init__(parent)
        self.window = window
        self.allow_quiet_restart = allow_quiet_restart
        # Replaced by the tests.
        self.qt_scales = screens.qt_scales
        self.windows_scales = screens.windows_scales
        self.read_again = screens.ask_qt_to_read_again
        self.something_open = lambda: any(widget.isVisible() for widget in QApplication.topLevelWidgets())
        self.misses = 0          # checks in a row where Qt's scale differs from Windows'
        self.asked = False       # the card was shown for this time
        self.cleared = False     # an old card of a former copy was closed
        self.stopped = False
        self.timer: QTimer | None = None

    def start(self) -> None:
        if not screens.can_compare():
            logger.info("Screens: Qt's scale is not compared with Windows' here")
            return
        logger.info("Screens at the start: %s", screens.describe(self.qt_scales(), self.windows_scales()))
        app = QGuiApplication.instance()
        app.aboutToQuit.connect(self.stop)
        app.screenAdded.connect(self._follow)
        app.screenAdded.connect(lambda _screen: self._log_change("a screen was added"))
        app.screenRemoved.connect(lambda _screen: self._log_change("a screen was removed"))
        for screen in app.screens():
            self._follow(screen)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check)
        self.timer.start(CHECK_MS)
        QTimer.singleShot(FIRST_CHECK_MS, self, self.check)

    def stop(self) -> None:
        """The app ends: no more checks or log lines (its screens go away with it)."""
        self.stopped = True
        if self.timer is not None:
            self.timer.stop()

    def _follow(self, screen) -> None:
        screen.geometryChanged.connect(lambda _rect: self._log_change("a screen changed"))
        screen.logicalDotsPerInchChanged.connect(lambda _dpi: self._log_change("a screen's scale changed"))

    def _log_change(self, what: str) -> None:
        if self.stopped:
            return
        logger.info("Screens: %s: %s", what, screens.describe(self.qt_scales(), self.windows_scales()))

    def check(self) -> None:
        if self.stopped:
            return
        qt, windows = self.qt_scales(), self.windows_scales()
        if not windows:
            self.misses = 0   # no monitor at all (the screen is off): nothing to compare
            return
        if not screens.differences(qt, windows):
            if self.misses:
                logger.info("Screens: Qt's scale follows Windows' again")
            if self.misses or not self.cleared:
                self.window.popups.screen_solved()
                self.cleared = True
            self.misses, self.asked = 0, False
            return
        self.misses += 1
        if self.misses == 1:
            logger.warning("Screens: Qt's scale differs from Windows': %s", screens.describe(qt, windows))
        elif self.misses == READ_AGAIN_AT:
            logger.warning("Screens: still different, Qt reads the screens again")
            self.read_again()
        elif self.misses >= RESTART_AT and not self.asked:
            self._start_again()

    def _start_again(self) -> None:
        quiet = (self.allow_quiet_restart and not self.something_open() and not self.window.working()
                 and not self.window.login.logged_in())
        if quiet:
            logger.warning("Screens: still different: the app starts again (nothing was open)")
            self.restart_requested.emit(True)
            return
        logger.warning("Screens: still different: a card asks to start the app again")
        self.asked = True
        self.window.popups.show_screen_card(self.window.login.logged_in())
