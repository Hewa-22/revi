"""
The small "done" message (part D1). After an action, a short line at the bottom of the main window
says what happened: "Section studied · 3 of 8 · about 25 min left in this lecture". It comes up
softly, stays a few seconds (@toast-time in theme.qss) and goes away by itself.
It is a part of the main window, never a window of its own: it never takes the keyboard, and a
click goes through it to the page under it. M3: after a tick or a delete it offers "Undo" for 10 seconds (Ctrl+Z
too, while it is there); then a click on it reaches its button.
"""
from PySide6.QtCore import QEvent, QRect, Qt, QTimer
from PySide6.QtWidgets import QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton, QWidget

from app.i18n import t
from app.ui import motion
from app.ui.theme import theme
from app.ui.widgets import Card, CheckMark, small_button

UNDO_MS = 10 * 1000   # M3 (the user's choice): how long "Undo" is offered


class Toast(QFrame):
    """The "done" message. `anchor`: the message sits at the bottom of this widget, in its middle
    (the pages of the main window, so never over the sidebar)."""

    def __init__(self, anchor: QWidget):
        super().__init__(anchor.parentWidget())
        self.anchor = anchor
        self.setProperty("role", "toast")
        # Never the keyboard, never a click.
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.check = CheckMark()
        self.label = QLabel()
        self.label.setProperty("role", "toast_text")
        # 39: the message is a pop-up card (its colours and corners) in a see-through frame that fades it in and out.
        # No shadow: a shadow inside a fading frame is not drawn at all (two effects, one inside the other); a thin
        # edge instead (theme.qss: `edge`).
        self.card = Card(self, shadow=False)
        self.card.setProperty("edge", "true")
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.card)
        self.card.layout().setContentsMargins(theme.size("space-md"), theme.size("space-sm"), theme.size("space-lg"),
                                              theme.size("space-sm"))
        row = self.row = QHBoxLayout()
        self.card.layout().addLayout(row)
        row.setSpacing(theme.size("space-sm"))
        row.addWidget(self.check)
        row.addWidget(self.label, stretch=1)
        self.undo_button: QPushButton = small_button(t("undo"), "undo")
        self.undo_button.setObjectName("toast_undo")
        self.undo_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.undo_button.clicked.connect(self.undo_now)
        self.undo_button.hide()
        row.addWidget(self.undo_button)
        self.undo = None   # M3: what "Undo" does while it is offered
        # How much of it is there: 0 = gone (and a little lower), 1 = all of it.
        self.level = 0.0
        self.home = QRect()  # where it sits when it is fully shown
        self.movement = None
        # This effect draws the message more or less see-through.
        self.effect = QGraphicsOpacityEffect(self)
        self.effect.setOpacity(0.0)
        self.setGraphicsEffect(self.effect)
        # A clock that rings once: time to go away.
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.fade_away)
        # When the window changes size, the message follows (eventFilter, below).
        anchor.installEventFilter(self)
        self.hide()

    def text(self) -> str:
        return self.label.text()

    def show_message(self, text: str, undo=None) -> None:
        """Show this message now; it replaces the one that is still there. M3: `undo` (a function): "Undo" is
        offered for 10 seconds."""
        self.undo = undo
        self.undo_button.setVisible(undo is not None)
        # A click goes through the message, except while it offers "Undo".
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, undo is None)
        self.label.setText(text)
        self.place()
        self.raise_()  # above the pages
        self.show()
        motion.stop(self.movement)
        self.movement = motion.animate(self, self.level, 1.0, self._show_level, "motion-fade")
        self.check.pop()
        self.timer.start(UNDO_MS if undo is not None else theme.size("toast-time"))

    def undo_now(self) -> bool:
        """M3: "Undo" (its button, or Ctrl+Z while it is offered). False: nothing to undo now."""
        undo, self.undo = self.undo, None
        if undo is None or self.isHidden():
            return False
        undo()
        self.show_message(t("undone"))
        return True

    def fade_away(self) -> None:
        """Go away softly (the clock calls this)."""
        self.timer.stop()
        self.undo = None   # M3: too late to undo
        motion.stop(self.movement)
        self.movement = motion.animate(self, self.level, 0.0, self._show_level, "motion-fade", done=self.hide)

    def place(self) -> None:
        """Its size and its place: in the middle, at the bottom of the anchor. A text too long for
        the window goes on to a second line."""
        area = self.anchor.geometry()
        margin = theme.size("toast-margin")
        room = max(1, area.width() - 2 * margin)
        self.label.setWordWrap(False)
        # 39: the text is two layouts down (in the card): their sizes are measured again now, not when Qt gets to it.
        for layout in (self.row, self.card.layout(), self.layout()):
            layout.invalidate()
        self.card.updateGeometry()
        size = self.sizeHint()
        width, height = size.width(), size.height()
        if width > room:
            self.label.setWordWrap(True)
            for layout in (self.row, self.card.layout(), self.layout()):
                layout.invalidate()
            width = room
            height = self.layout().totalHeightForWidth(width)
        self.home = QRect(area.left() + (area.width() - width) // 2, area.bottom() + 1 - margin - height,
                          width, height)
        self.setGeometry(self.home.translated(0, self._rise()))

    def _rise(self) -> int:
        """How far under its place it is drawn now."""
        return round((1.0 - self.level) * theme.size("toast-rise"))

    def _show_level(self, level: float) -> None:
        self.level = level
        self.effect.setOpacity(max(0.0, min(1.0, level)))
        self.move(self.home.x(), self.home.y() + self._rise())

    def eventFilter(self, watched, event) -> bool:
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Move) and not self.isHidden():
            self.place()
        return False  # the anchor still gets its event
