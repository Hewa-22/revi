"""
The tray icon (near the Windows clock) and its right-click menu.
"""
from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from app.i18n import t
from app.ui import app_icon
from app.ui.theme import theme


def _badge(painter: QPainter, font: QFont, circle: QRect, pixels: int, text: str) -> None:
    """A round badge in `circle`, with a white ring so it stands out from the blue, and its text."""
    painter.setPen(QPen(theme.color("brand-text"), 3))
    painter.setBrush(theme.color("tray-badge"))
    painter.drawEllipse(circle.adjusted(2, 2, -2, -2))
    font.setPixelSize(pixels)
    painter.setFont(font)
    painter.setPen(theme.color("brand-text"))
    painter.drawText(circle, Qt.AlignmentFlag.AlignCenter, text)


def make_icon(badge: int = 0, update: bool = False) -> QIcon:
    """The tray's icon: Revi's book (V2, the 64-pixel picture of revi.ico) with its badges.
    `badge` > 0 adds a small round badge with that number (files waiting for analysis).
    `update`: a small arrow at the bottom left: an announced day waits for your Cyberlearn login (17d)."""
    pixmap = QPixmap.fromImage(app_icon.image(64))

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    font = QFont(theme.current().font().family())
    font.setBold(True)

    if badge > 0:   # top right
        _badge(painter, font, QRect(30, 0, 34, 34), 20 if badge < 10 else 15, str(badge) if badge < 100 else "99+")
    if update:      # bottom left
        _badge(painter, font, QRect(0, 30, 34, 34), 22, "↓")

    # Always finish painting before using the picture.
    painter.end()
    return QIcon(pixmap)


class TrayIcon(QSystemTrayIcon):
    """The app's icon in the Windows tray, with its menu."""

    # Signals ("doorbells") that main.py connects to the right actions.
    open_requested = Signal()
    scan_requested = Signal()
    analyze_requested = Signal()

    def __init__(self, app: QApplication):
        super().__init__(make_icon(), app)

        # Text shown when the mouse is over the icon.
        self.setToolTip(t("app_name"))
        self.last_scan = ""
        self.waiting = 0
        self.update = False

        # The right-click menu. We keep it in self._menu: without this,
        # Python could delete it and the menu would silently disappear.
        self._menu = QMenu()
        # Each line has an icon from the theme (re-tinted when light/dark changes).
        entries = (
            ("menu_open", "layout-grid", self.open_requested),
            ("menu_scan", "search", self.scan_requested),
            ("menu_analyze", "sparkles", self.analyze_requested),
            (None, None, None),
            ("menu_quit", "log-out", app.quit),
        )
        for key, icon_name, target in entries:
            if key is None:
                self._menu.addSeparator()
                continue
            action = self._menu.addAction(t(key))
            theme.set_icon(action, icon_name)
            action.triggered.connect(target)
        self.setContextMenu(self._menu)

        # A normal (left) click on the icon opens the window.
        self.activated.connect(self._on_activated)

    def set_last_scan(self, time_text: str) -> None:
        """Remember the time of the last search, for the tooltip."""
        self.last_scan = time_text
        self._update_tooltip()

    def set_waiting(self, count: int) -> None:
        """Show how many files wait for your answer (badge + tooltip). Until Stage 10 this badge,
        with the question window, is how the app tells you."""
        if count != self.waiting:
            self.waiting = count
            self.setIcon(make_icon(count, self.update))
        self._update_tooltip()

    def set_update(self, on: bool) -> None:
        """An announced day waits for your Cyberlearn login (17d): a mark stays on the icon until you log in."""
        if on != self.update:
            self.update = on
            self.setIcon(make_icon(self.waiting, on))
        self._update_tooltip()

    def notify(self, title: str, text: str) -> None:
        """A normal Windows notification from the tray icon (the focus timer, Stage 9); Windows plays
        its notification sound."""
        self.showMessage(title, text, QSystemTrayIcon.MessageIcon.Information, 10_000)

    def _update_tooltip(self) -> None:
        lines = [t("tooltip_last_scan", time=self.last_scan) if self.last_scan else t("app_name")]
        if self.waiting:
            lines.append(t("tooltip_waiting", count=self.waiting))
        if self.update:
            lines.append(t("tooltip_update"))
        self.setToolTip("\n".join(lines))

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.open_requested.emit()
