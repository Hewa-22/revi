"""
A pop-up card (Stage 10), like docs/design/reference-popup.png: an icon in a tinted square, the
title, ×, the subject's dot and the item, a line of detail, and up to three buttons. It sits at
the bottom-right of the screen above the other windows and never takes the keyboard. A non-urgent
card goes away by itself after a few minutes; its message stays in the Inbox.
"""
from functools import partial

from PySide6.QtCore import QEasingCurve, QParallelAnimationGroup, QPropertyAnimation, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QLineEdit, QMenu, QVBoxLayout, QWidget

from app import popups
from app.i18n import t
from app.ui import motion
from app.ui.plan_widgets import dot_label
from app.ui.theme import theme
from app.ui.two_panes import FlowLayout, label, muted
from app.ui.widgets import Card, hand, primary_button, push_button, restyle, small_button

RESULT_MS = 8000   # O15: how long a card says what a saved mark changes, before it goes


class MarkField(QWidget):
    """O15: a mark's field, the part to choose when it is not known, and "Save" (Enter too), on a card or an Inbox row:
    `saved` sends (the text, the part's id or None)."""

    saved = Signal(str, object)

    def __init__(self, field: dict, small: bool = False, parent=None):
        super().__init__(parent)
        self.part_id = field.get("part_id")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(theme.size("space-sm"))
        self.edit = QLineEdit()
        self.edit.setObjectName("mark_field")
        self.edit.setPlaceholderText(t("pop_mark_field"))
        self.edit.setToolTip(t("marks_grade_wrong", levels=", ".join(field.get("levels") or [])))
        self.edit.returnPressed.connect(self._save)
        if small:   # an Inbox row: a short field, as on the Marks card (the batch of stage 6: it took the whole row)
            self.edit.setFixedWidth(theme.size("mark-field-width"))
            row.addWidget(self.edit)
        else:
            row.addWidget(self.edit, stretch=1)
        self.part = None
        if self.part_id is None and field.get("parts"):
            self.part = hand(QComboBox())
            self.part.setObjectName("mark_part")
            self.part.setPlaceholderText(t("marks_choose_part"))
            self.part.setToolTip(t("pop_mark_part_tip"))
            for part_id, name in field["parts"]:
                self.part.addItem(name, part_id)
            self.part.setCurrentIndex(-1)
            row.addWidget(self.part)
        save = small_button(t("marks_save_grade")) if small else primary_button(t("marks_save_grade"), default=False)
        save.setObjectName("popup:save")
        save.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        save.clicked.connect(self._save)
        row.addWidget(save)
        if small:
            row.addStretch()

    def chosen_part(self):
        if self.part is not None:
            return self.part.currentData() if self.part.currentIndex() >= 0 else None
        return self.part_id

    def _save(self) -> None:
        self.saved.emit(self.edit.text(), self.chosen_part())

    def show_problem(self) -> None:
        """No part chosen, or not a grade: the list (or the field) says so, and keeps what you typed."""
        wrong = self.part if self.part is not None and self.chosen_part() is None else self.edit
        restyle(wrong, "problem", "true")


class IconSquare(QWidget):
    """The card's icon in a tinted square: red for an urgent card, orange for the others."""

    def __init__(self, icon_name: str, urgent: bool, parent=None):
        super().__init__(parent)
        self.icon_name = icon_name
        self.urgent = urgent
        size = theme.size("popup-icon")
        self.setFixedSize(size, size)
        theme.current().changed.connect(self.update)

    def paintEvent(self, _event) -> None:
        current = theme.current()
        role = "error" if self.urgent else "accent-strong"
        soft = QColor(current.color(role))
        soft.setAlphaF(current.fraction("chip-tint"))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(soft)
        radius = current.size("radius-small")
        painter.drawRoundedRect(QRectF(self.rect()), radius, radius)
        size = current.size("icon-size")
        left, top = (self.width() - size) // 2, (self.height() - size) // 2
        current.icon(self.icon_name, role).paint(painter, left, top, size, size)
        painter.end()


FLY_MS = 320   # G2: the card's flight toward the app


class PopupCard(QWidget):
    """One message as a card on the screen."""

    answered = Signal(int, str)   # (message id, action): one of its buttons, or "close" for ×
    expired = Signal(int)         # a non-urgent card went away by itself
    opened = Signal(int)          # a click on the card itself (not a button): open its page (G2)
    grade_given = Signal(int, str, object)   # O15: (message id, the mark typed, its part's id or None)

    def __init__(self, message: popups.Message, view: popups.View, hide_after_minutes: int, parent=None,
                 close_tip: str = ""):
        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        if view.field is None:
            # A card never takes the keyboard; O15: a mark's card takes it when you click its field (never when it
            # appears: WA_ShowWithoutActivating).
            flags |= Qt.WindowType.WindowDoesNotAcceptFocus
        super().__init__(parent, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(t("pop_open_tip"))
        self.message = message
        self.flight: QParallelAnimationGroup | None = None
        card = Card()
        card.setObjectName("popup")
        box = card.layout()
        box.setSpacing(theme.size("space-sm"))
        top = QHBoxLayout()
        top.setSpacing(theme.size("space-md"))
        top.addWidget(IconSquare(view.icon, message.urgent), alignment=Qt.AlignmentFlag.AlignTop)
        top.addWidget(label(view.title, "card_title"), stretch=1)
        clock = small_button("", "clock")   # 40: when the card comes back, chosen in a short menu
        clock.setObjectName("popup_snooze")
        clock.setToolTip(t("pop_snooze_tip"))
        clock.clicked.connect(partial(self._choose_snooze, clock))
        top.addWidget(clock, alignment=Qt.AlignmentFlag.AlignTop)
        close = small_button("", "x")
        close.setObjectName("popup_close")
        close.setToolTip(close_tip or t("pop_close"))   # K18: on some cards × brings them back later
        close.clicked.connect(partial(self.answered.emit, message.id, "close"))
        top.addWidget(close, alignment=Qt.AlignmentFlag.AlignTop)
        box.addLayout(top)
        if view.line:
            line = QHBoxLayout()
            line.setSpacing(theme.size("space-sm"))
            if view.color is not None:
                line.addWidget(dot_label(view.color))
            line.addWidget(label(view.line, "strong"), stretch=1)
            box.addLayout(line)
        self.detail = muted(view.detail)
        self.detail.setObjectName("popup_detail")
        box.addWidget(self.detail)
        self.detail.setVisible(bool(view.detail))   # R9: in its card first (else a window of its own)
        self.field = None
        if view.field is not None:
            self.field = MarkField(view.field)
            self.field.saved.connect(self._grade_given)
            box.addWidget(self.field)
        # Buttons that do not fit in one row go on to the next one: three in a row were wider than the card, all cut.
        buttons = FlowLayout(spacing=theme.size("space-sm"))
        self.buttons = []
        for number, (action, text) in enumerate(view.buttons):
            # A mark's card: its main button is the field's Save.
            main = number == 0 and view.field is None
            button = primary_button(text, default=False) if main else push_button(text)
            button.setObjectName(f"popup:{action}")
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(partial(self.answered.emit, message.id, action))
            buttons.addWidget(button)
            self.buttons.append(button)
        box.addSpacing(theme.size("space-sm"))
        box.addLayout(buttons)
        layout = QVBoxLayout(self)
        margin = theme.size("space-lg")  # room for the card's shadow
        layout.setContentsMargins(margin, margin, margin, margin)
        layout.addWidget(card)
        self.setFixedWidth(theme.size("popup-width"))
        self.hide_after_ms = hide_after_minutes * 60 * 1000
        if not message.urgent:
            QTimer.singleShot(self.hide_after_ms, self, self._hide_after)

    def _hide_after(self) -> None:
        """A non-urgent card goes into the Inbox after a few minutes; O15: not while you type its mark."""
        if self.field is not None and (self.field.edit.hasFocus() or self.field.edit.text()):
            QTimer.singleShot(self.hide_after_ms, self, self._hide_after)
            return
        self.expired.emit(self.message.id)

    def _grade_given(self, text: str, part_id) -> None:
        self.grade_given.emit(self.message.id, text, part_id)

    def _choose_snooze(self, button) -> None:
        """40: the clock's short menu: in 15 minutes, 1 hour, 3 hours, or tomorrow; the card goes until then."""
        menu = QMenu(self)
        for minutes in popups.SNOOZE_CHOICES:
            action = menu.addAction(t(f"pop_snooze_{minutes}"))
            action.setObjectName(f"popup_snooze:{minutes}")
            action.triggered.connect(partial(self.answered.emit, self.message.id, f"snooze:{minutes}"))
        self.show_menu(menu, button)

    def show_menu(self, menu: QMenu, button) -> None:
        """The tests: their own (they trigger the menu's action)."""
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
        menu.deleteLater()

    def show_problem(self) -> None:
        if self.field is not None:
            self.field.show_problem()

    def show_result(self, text: str) -> None:
        """O15: the mark is saved: the card says what it changes ("For 4.0: 3.8 at …"), then goes."""
        if self.field is not None:
            self.field.hide()
        for button in self.buttons:
            button.hide()
        self.detail.setText(text)
        self.detail.show()
        self.adjustSize()
        QTimer.singleShot(RESULT_MS, self, self._result_shown)

    def _result_shown(self) -> None:
        self.expired.emit(self.message.id)

    def sizeHint(self) -> QSize:
        """Its own width, and the height its wrapped texts and buttons need at that width: Qt measured them at the
        width they wished, wider than the card, and the card cut its last line."""
        width = theme.size("popup-width")
        height = self.heightForWidth(width)
        return QSize(width, height) if height > 0 else super().sizeHint()

    def mouseReleaseEvent(self, event) -> None:
        # Its buttons take their own clicks: this is a click on the card itself.
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.opened.emit(self.message.id)
            return
        super().mouseReleaseEvent(event)

    def fly_to(self, target: QRect, finished) -> None:
        """G2: a picture of the card shrinks and flies to `target` (the app's window) while it fades, then
        `finished` runs. With the movements off, `finished` runs at once."""
        if not motion.enabled() or self.flight is not None:
            finished()
            return
        ghost = QLabel(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                       | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        ghost.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        ghost.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        ghost.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        ghost.setScaledContents(True)
        ghost.setPixmap(self.grab())
        ghost.setGeometry(self.geometry())
        ghost.show()
        self.hide()
        self.flight = QParallelAnimationGroup(ghost)
        move = QPropertyAnimation(ghost, b"geometry", self.flight)
        move.setDuration(FLY_MS)
        move.setStartValue(self.geometry())
        move.setEndValue(target)
        move.setEasingCurve(QEasingCurve.Type.InCubic)
        fade = QPropertyAnimation(ghost, b"windowOpacity", self.flight)
        fade.setDuration(FLY_MS)
        fade.setStartValue(1.0)
        fade.setEndValue(0.2)
        self.flight.addAnimation(move)
        self.flight.addAnimation(fade)

        def landed() -> None:
            ghost.deleteLater()
            finished()

        self.flight.finished.connect(landed)
        self.flight.start()
