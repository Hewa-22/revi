"""
The cards of a subject's page (N1, stage 7, look A), also used by the AI page (O9):
  WeekCard      a week (or a group of files in no week) as a small card in the weeks' row: its name, a thin bar and
                a line ("✓ done", "now", "94%"); the chosen one in its subject's colour
  DocumentCard  a document as a card you can click: its kind's icon, its name and tags, its facts, a lecture's bar,
                its actions under the mouse, and (a lecture's) its exercises as lines inside it
  ExerciseLine  one of those exercises: a line you can click, with its own actions under the mouse
  TickCard      O9: a card you tick by a click anywhere on it (a document to analyze, a study product); green
                ("done") when what it offers is made already
"""
from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from app.ui.theme import theme
from app.ui.two_panes import label, muted
from app.ui.widgets import Card, ElidedLabel, KIND_ICONS, KindChip, hand, progress_bar, restyle


def _actions_holder(owner, keep_room: bool = True) -> None:
    """The actions shown only while the mouse is on their owner. `keep_room`: their room is always kept, so a card
    never changes its size when they appear (an exercise's line, one line high, gives its name the room instead)."""
    owner.actions = QWidget()
    policy = owner.actions.sizePolicy()
    policy.setRetainSizeWhenHidden(keep_room)
    owner.actions.setSizePolicy(policy)
    owner.actions.hide()
    owner.buttons = QHBoxLayout(owner.actions)
    owner.buttons.setContentsMargins(0, 0, 0, 0)
    owner.buttons.setSpacing(theme.size("space-xs"))


class WeekCard(Card):
    """A week, or a group of files in no week, in the weeks' row. A click sends `clicked`; `set_chosen()` paints it in
    the subject's colour (QSS cannot know that colour)."""

    def __init__(self, key: str, title: str, line: str, percent: int | None = None, subject_color: int = 0,
                 tip: str = "", bar_name: str = "", compact: bool = False, parent=None):
        """`compact`: a thin line around it (in a white card: the AI page's weeks)."""
        super().__init__(parent, shadow=False, clickable=True)
        self.key = key
        self.subject_color = subject_color
        self.chosen = False
        self.setObjectName(f"week:{key}")
        self.setProperty("week", "true")
        if compact:
            self.setProperty("compact", "true")
        space = theme.size("space-md")
        self.layout().setContentsMargins(space, space, space, space)
        self.layout().setSpacing(theme.size("space-xs"))
        self.title_label = ElidedLabel(title)
        self.title_label.setProperty("role", "strong")
        self.layout().addWidget(self.title_label)
        self.bar = progress_bar(percent, subject_color, name=bar_name) if percent is not None else None
        if self.bar is not None:
            self.layout().addWidget(self.bar)
        self.line_label = label(line, "small", wrap=False)
        self.line_label.setObjectName("week_line")
        self.layout().addWidget(self.line_label)
        self.setToolTip(tip)
        self.title_label.ensurePolished()
        wide = self.title_label.fontMetrics().horizontalAdvance(title) + 2 * space + 4
        self.setFixedWidth(max(theme.size("week-card-width"), min(theme.size("week-card-wide"), wide)))
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_chosen(self, chosen: bool) -> None:
        self.chosen = chosen
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)   # the card itself, from theme.qss
        if not self.chosen:
            return
        current = theme.current()
        color = current.subject_color(self.subject_color)
        line = current.size("week-chosen-line")
        radius = current.size("radius-control")
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(theme.mix(current.color("surface"), color, current.fraction("week-chosen-tint")))
        painter.setPen(QPen(color, line))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(line / 2, line / 2, -line / 2, -line / 2), radius,
                                radius)
        painter.end()


class DocumentCard(Card):
    """A document you can click (`clicked`). The page fills it: `top` (the name and its tags), `lines` (the texts
    under it), `actions` (shown under the mouse) and, for a lecture, `inside` (its exercises)."""

    def __init__(self, parent=None):
        super().__init__(parent, shadow=False, clickable=True)
        space = theme.size("space-lg")
        self.layout().setContentsMargins(space, space, space, space)
        self.layout().setSpacing(theme.size("space-sm"))
        _actions_holder(self)
        self.body = QHBoxLayout()
        self.body.setSpacing(theme.size("space-md"))
        self.lines = QVBoxLayout()
        self.lines.setSpacing(theme.size("space-xs"))
        self.top = QHBoxLayout()
        self.top.setSpacing(theme.size("space-sm"))
        self.lines.addLayout(self.top)
        self.layout().addLayout(self.body)
        self.inside = QVBoxLayout()
        self.inside.setSpacing(2)
        self.layout().addLayout(self.inside)
        self.layout().addStretch()   # in a row of taller cards, the room goes under the texts

    def enterEvent(self, event) -> None:
        # Qt calls this when the mouse comes over the card (also over one of its buttons).
        self.actions.show()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.actions.hide()
        super().leaveEvent(event)


class ExerciseLine(QFrame):
    """One exercise inside its lecture's card: its kind's small icon, its name and tags; a click opens it (and not
    its lecture), and its actions show under the mouse."""

    clicked = Signal()

    def __init__(self, kind: str, subject_color: int, name: str, parent=None):
        super().__init__(parent)
        self.setProperty("role", "exercise_line")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        _actions_holder(self, keep_room=False)
        row = QHBoxLayout(self)
        row.setContentsMargins(theme.size("space-sm"), theme.size("space-xs"), theme.size("space-xs"),
                               theme.size("space-xs"))
        row.setSpacing(theme.size("space-sm"))
        icon = QLabel()
        size = theme.size("icon-size-small")
        icon.setPixmap(theme.icon(KIND_ICONS.get(kind or "", "file-text"), f"subject{subject_color % 10}").pixmap(
            QSize(size, size), icon.devicePixelRatioF()))
        row.addWidget(icon)
        self.name_label = ElidedLabel(name)
        self.name_label.setObjectName("exercise_name")
        row.addWidget(self.name_label, stretch=1)
        self.tags = QHBoxLayout()
        self.tags.setSpacing(theme.size("space-xs"))
        row.addLayout(self.tags)
        row.addWidget(self.actions)

    def enterEvent(self, event) -> None:
        self.actions.show()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.actions.hide()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        event.accept()   # its lecture's card must not take the click

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        event.accept()


class TickCard(Card):
    """O9: a card with a tick first: a click anywhere on it ticks or unticks it (`toggled`); `done` paints it green
    (theme.qss: what it offers is made already). Without `tickable` it only shows (an analyzed page: nothing to do)."""

    toggled = Signal(bool)

    def __init__(self, title: str, lines: list[str], kind: str | None = None, subject_color: int = 0,
                 ticked: bool = False, done: bool = False, tickable: bool = True, parent=None):
        super().__init__(parent, shadow=False, clickable=tickable)
        self.setProperty("compact", "true")
        self.setProperty("done", "true" if done else "false")
        # R9: its parent at once: made visible without one, the tick was a small window of its own while the AI page
        # filled its cards.
        self.box = hand(QCheckBox(self))
        self.box.setObjectName("tick")
        self.box.setChecked(ticked)
        self.box.setVisible(tickable)
        self.box.toggled.connect(self.toggled)
        self.box.toggled.connect(self._show_chosen)
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-md"))
        row.addWidget(self.box, alignment=Qt.AlignmentFlag.AlignTop)
        if kind is not None:
            row.addWidget(KindChip(kind, subject_color), alignment=Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        self.title_label = label(title, "strong")
        texts.addWidget(self.title_label)
        self.line_labels = [muted(line, "small") for line in lines if line]
        for line in self.line_labels:
            texts.addWidget(line)
        row.addLayout(texts, stretch=1)
        space = theme.size("space-md")
        self.layout().setContentsMargins(space, space, space, space)
        self.layout().addLayout(row)
        self.layout().addStretch()
        self._show_chosen(ticked)

    def ticked(self) -> bool:
        return self.box.isChecked()

    def set_ticked(self, ticked: bool) -> None:
        self.box.setChecked(ticked)

    def mouseReleaseEvent(self, event) -> None:
        inside = self.rect().contains(event.position().toPoint())
        super().mouseReleaseEvent(event)
        if self.clickable and inside and event.button() == Qt.MouseButton.LeftButton:
            self.box.toggle()

    def _show_chosen(self, ticked: bool) -> None:
        """A ticked card is framed in the app's colour (theme.qss reads "chosen")."""
        restyle(self, "chosen", "true" if ticked else "false")
