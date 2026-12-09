"""
The progress of a long work (checking the course websites, downloading from Cyberlearn) inside the
app, with no window of its own (the fix round, F2; the old progress window stayed on top of
everything). While the work runs, a line goes around the edge of its button, and a click on the
button opens a small panel under it with the details and "Cancel".
"""
from PySide6.QtCore import QEvent, QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QWidget

from app.i18n import t
from app.ui import motion
from app.ui.theme import theme
from app.ui.widgets import PopupPanel, small_button

LINE_SHARE = 0.3      # the moving line is this share of the button's edge
STEP = 2.0            # how far it moves at each frame, in pixels
FRAME_MS = 33         # about 30 frames a second
LINE_WIDTH = 2.5
TRACK_ALPHA = 0.3     # the rest of the edge, faintly coloured, so the line reads as a progress ring


class Work(QObject):
    """What a long work does now. The downloaders write here; the rings and panels show it."""

    changed = Signal()

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.title = title
        self.busy = False
        self.text = ""
        self.cancel = None    # what the panel's "Cancel" calls

    def begin(self, cancel, text: str = "") -> None:
        self.busy, self.cancel, self.text = True, cancel, text
        self.changed.emit()

    def show(self, text: str) -> None:
        self.text = text
        self.changed.emit()

    def begin_or_show(self, cancel, text: str) -> None:
        """Begin, or show the next step of the work already begun (its "Cancel" stays)."""
        if self.busy:
            self.show(text)
        else:
            self.begin(cancel, text)

    def end(self) -> None:
        self.busy, self.cancel, self.text = False, None, ""
        self.changed.emit()


class WorkRing(QWidget):
    """Laid over a button. While the work runs it draws the moving line, and a click on the button
    opens the details (so the button's own action does not start the work a second time)."""

    opened = Signal()   # you opened the details

    def __init__(self, button, work: Work):
        super().__init__(button)
        self.setObjectName("work_ring")
        self.button, self.work = button, work
        self.offset = 0.0
        self.panel: WorkPanel | None = None
        self.timer = QTimer(self)
        self.timer.setInterval(FRAME_MS)
        self.timer.timeout.connect(self._step)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(t("work_details_tip"))
        button.installEventFilter(self)
        work.changed.connect(self._follow)
        self.setGeometry(button.rect())
        self._follow()

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Resize:
            self.setGeometry(self.button.rect())
        return False

    def _follow(self) -> None:
        self.setVisible(self.work.busy)
        if self.work.busy:
            self.raise_()
        if self.work.busy and motion.enabled():
            self.timer.start()
        else:
            self.timer.stop()
        self.update()

    def _step(self) -> None:
        if not self.isVisible():
            # P43: its window went to the tray (or its page was hidden): no movement nobody sees; showEvent goes on.
            self.timer.stop()
            return
        self.offset += STEP
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.work.busy and motion.enabled():
            self.timer.start()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.open_details()

    def open_details(self) -> None:
        if self.panel is None:
            self.panel = WorkPanel(self.work, self.window())
        self.panel.show_under(self.button)
        self.opened.emit()

    def paintEvent(self, _event) -> None:
        half = LINE_WIDTH / 2
        rect = QRectF(self.rect()).adjusted(half, half, -half, -half)
        small = self.button.property("role") in ("small", "crumb")
        radius = min(rect.height() / 2, theme.size("radius-small")) if small else rect.height() / 2
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = theme.color("accent")
        track.setAlphaF(TRACK_ALPHA)
        painter.setPen(QPen(track, LINE_WIDTH))
        painter.drawPath(path)
        pen = QPen(theme.color("accent"), LINE_WIDTH)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        if motion.enabled():
            # A dash pattern counts in line widths. Without movement the whole edge is coloured.
            length = path.length() / LINE_WIDTH
            pen.setDashPattern([length * LINE_SHARE, length * (1 - LINE_SHARE)])
            pen.setDashOffset(-self.offset / LINE_WIDTH)
        painter.setPen(pen)
        painter.drawPath(path)


class WorkPanel(PopupPanel):
    """The details of a work under its button: what it does now, and Cancel. A click elsewhere
    closes it, and it closes by itself when the work ends."""

    def __init__(self, work: Work, parent):
        super().__init__("work_panel", "space-sm", parent)
        self.work = work
        layout = self.body.layout()
        self.title = QLabel(work.title)
        self.title.setProperty("role", "strong")
        self.text = QLabel()
        self.text.setObjectName("work_text")
        self.text.setWordWrap(True)
        self.text.setMinimumWidth(theme.size("work-panel-width"))
        cancel = small_button(t("cancel"), "x")
        cancel.setObjectName("work_cancel")
        # R5: never squeezed: a small button may go down to no height (its min-height is 0), and a text of two lines
        # in a panel still sized for one left only its "×" (the user's picture of 2026-11-27).
        cancel.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        cancel.clicked.connect(self._cancel)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(cancel)
        layout.addWidget(self.title)
        layout.addWidget(self.text)
        layout.addLayout(row)
        work.changed.connect(self._follow)

    def _follow(self) -> None:
        if not self.work.busy:
            self.close()
            return
        self.text.setText(self.work.text)
        if self.isVisible():
            self.fit()

    def _cancel(self) -> None:
        if self.work.cancel is not None:
            self.work.cancel()
        self.close()

    def show_under(self, button) -> None:
        """Under the button, lined up with its outer edge (the page's buttons sit at its end)."""
        if not self.work.busy:
            return
        self.text.setText(self.work.text)
        self.place_under(button, at_end=True)
