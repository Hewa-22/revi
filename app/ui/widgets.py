"""
Small building blocks shared by the windows. They get their look from the theme file
(app/ui/theme/theme.qss): the "role" property tells the theme what each widget is.

  Card                  a rounded box with a soft shadow
  ElidedLabel           one line of text, shortened with "…" when there is no room
  Sidebar               the navigation on the side, with an extra card at its bottom
  SubjectChip           the tinted square with a subject's dot
  progress_bar()        a thin rounded bar, in a subject's colour
  integrate_title_bar() no separate title bar: the window's colours go up to its top edge
  BadgeDelegate         draws status badges (pill + icon + word) in tables

Part D1, "the app reacts"
  hand(), push_button() the hand cursor on everything you can click
  draw_chosen_bar()     the coloured bar of the chosen item of a list
  ProgressRing, Bar     they fill up when they appear (app/ui/motion.py)
  CheckMark             a round check mark that can pop
  RowHover              the row under the mouse in a table

Part D2, "a warm subject page and lecture page"
  KindChip              the tinted square with the icon of a document's kind
  CheckMark             also an empty circle you can click (a section that is not studied yet)
  small_button()        a small button inside a row

K19: help_button()      the small round "?" beside a setting
"""
import html
import sys
import warnings
from contextlib import contextmanager
from functools import partial

import shiboken6
from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QIcon, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractScrollArea,
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLayout,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionComboBox,
    QStylePainter,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from app import i18n
from app.ui import motion, title_buttons
from app.ui.theme import theme

# The data role where a table cell keeps its state key (new, done...) for the badge.
BADGE_ROLE = Qt.ItemDataRole.UserRole + 1

# The icon in each status badge.
BADGE_ICONS = {
    "new": "plus", "changed": "pencil", "moved": "folder-open", "missing": "x",
    "waiting": "clock", "queued": "list", "running": "sparkles", "done": "check",
    "skipped": "circle-stop", "failed": "triangle-alert", "no_text": "scan-text",
    "reading": "scan-text", "needs_images": "eye",  # Windows OCR (Stage 7)
}

# The icon of each kind of document on a subject page (part D2). A kind that is not here, and a
# file that is not analyzed yet, get "file-text".
KIND_ICONS = {
    "cours": "book-open", "serie": "pencil", "tp": "flask-conical", "enonce": "pencil", "corrige": "check",
    "ancien_examen": "graduation-cap", "planning": "calendar", "reglement": "info", "autre": "file-text",
}


class ClickableFrame(QFrame):
    """A frame you can click as a whole (its own buttons keep their clicks): `clicked`."""

    clicked = Signal()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class Card(QFrame):
    """A box that groups related information: rounded corners, a soft shadow (light mode),
    a slightly lighter surface (dark mode). Add widgets with: my_card.layout().addWidget(...)
    `clickable=True` makes the whole card a button (signal `clicked`): it shows the hand cursor,
    changes colour a little under the mouse, and looks pressed while the mouse button is down
    (part D1; the colours are in theme.qss)."""

    clicked = Signal()

    def __init__(self, parent=None, shadow: bool = True, clickable: bool = False):
        super().__init__(parent)
        self.setProperty("role", "card")
        layout = QVBoxLayout(self)
        padding = theme.size("space-lg")
        layout.setContentsMargins(padding, padding, padding, padding)
        layout.setSpacing(theme.size("space-sm"))
        self.clickable = clickable
        if clickable:
            self.setProperty("clickable", "true")
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        # QSS has no shadows: this effect draws one, with values from the theme file.
        # A card that holds a long list gets no shadow: shadows slow down scrolling.
        self.shadow = QGraphicsDropShadowEffect(self) if shadow else None
        if self.shadow is not None:
            self.setGraphicsEffect(self.shadow)
            self.update_shadow()
            theme.current().changed.connect(self.update_shadow)

    def update_shadow(self) -> None:
        color = theme.color("shadow-color")
        self.shadow.setBlurRadius(theme.size("shadow-blur"))
        self.shadow.setOffset(0, theme.size("shadow-y"))
        self.shadow.setColor(color)
        # A fully transparent shadow (dark mode) is switched off.
        self.shadow.setEnabled(color.alpha() > 0)

    def mousePressEvent(self, event) -> None:
        if self.clickable and event.button() == Qt.MouseButton.LeftButton:
            self._show_pressed(True)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        # A click = the button is released ON the card (not after moving the mouse away).
        inside = self.rect().contains(event.position().toPoint())
        if self.clickable:
            self._show_pressed(False)
        if self.clickable and inside and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def _show_pressed(self, pressed: bool) -> None:
        """The "pressed" look (theme.qss reads the property)."""
        value = "true" if pressed else "false"
        if self.property("pressed") == value:
            return
        restyle(self, "pressed", value)


def restyle(widget: QWidget, name: str, value: str) -> None:
    """C3f: a property that theme.qss reads, changed. A style rule is only read again when the widget is "polished"
    again: that is what the last two lines do."""
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def hand(widget):
    """Give something you can click the hand cursor, and return it: hand(QCheckBox("Done")).
    Every button, check box and list you can open gets it (part D1); a test checks that none is
    made without it. A button that cannot be clicked now (disabled) shows the normal arrow: Qt
    does that by itself. A list also gets no_wheel()."""
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    if isinstance(widget, (QComboBox, QAbstractSpinBox)):
        no_wheel(widget)
    if isinstance(widget, QComboBox):
        short_choices(widget)
    return widget


class ShortChoices(QObject):
    """O24: a drop-down list is never wider than @choice-max-width (a long name made whole pages scroll sideways):
    the chosen text is shortened with "…" when it does not fit and shown whole under the mouse; the open list shows
    every choice whole."""

    @staticmethod
    def shown_text(box: QComboBox) -> str:
        """The chosen text as it fits the list's field."""
        option = QStyleOptionComboBox()
        box.initStyleOption(option)
        field = box.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, option,
                                           QStyle.SubControl.SC_ComboBoxEditField, box)
        # Measured as Qt measures a list's width (the whole field, the letters' ink: boundingRect): it makes a list
        # exactly as wide as its widest choice, so a margin or a pixel more here cut that choice with "…" in every
        # list (seen in stage 9's batch).
        room = field.width() - (box.iconSize().width() + 4 if not option.currentIcon.isNull() else 0)
        if box.fontMetrics().boundingRect(option.currentText).width() <= room:
            return option.currentText
        shown = box.fontMetrics().elidedText(option.currentText, Qt.TextElideMode.ElideRight, max(0, room))
        return isolated(shown) if shown != option.currentText else shown

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if isinstance(watched, QComboBox) and not watched.isEditable():
            if kind == QEvent.Type.Paint:
                # QComboBox.paintEvent, with the shortened text.
                painter = QStylePainter(watched)
                option = QStyleOptionComboBox()
                watched.initStyleOption(option)
                painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
                if watched.currentIndex() < 0 and watched.placeholderText():
                    option.palette.setBrush(QPalette.ColorRole.ButtonText, option.palette.placeholderText())
                    option.currentText = watched.placeholderText()
                else:
                    option.currentText = self.shown_text(watched)
                painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)
                painter.end()
                return True
            if kind == QEvent.Type.ToolTip and self.shown_text(watched) != watched.currentText():
                QToolTip.showText(event.globalPos(), watched.currentText(), watched)
                return True
        return super().eventFilter(watched, event)


def isolated(shortened: str) -> str:
    """A shortened text as one isolated run (an FSI that is never closed): its "…" stays at its own end, also when a
    French name is shortened in the Arabic interface (it showed at the name's start). The search box does the same."""
    return "⁨" + shortened


_short_choices: ShortChoices | None = None


def short_choices(box: QComboBox) -> QComboBox:
    """See ShortChoices. Returns the list."""
    global _short_choices
    if _short_choices is None:
        _short_choices = ShortChoices(QApplication.instance())
    box.setMaximumWidth(theme.size("choice-max-width"))
    # As wide as its choices (up to the maximum) whenever they change: in a row that wraps, a list gets only that
    # width, and Qt's default measured it once, while the list was still empty.
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
    box.installEventFilter(_short_choices)
    return box


def short_check(box: QCheckBox) -> QCheckBox:
    """O24: a check box with a long name (a lecture's) is never wider than @choice-max-width: its text is shortened
    with "…" and shown whole under the mouse."""
    text = box.text()
    indicator = box.style().pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth, None, box)
    spacing = box.style().pixelMetric(QStyle.PixelMetric.PM_CheckBoxLabelSpacing, None, box)
    room = theme.size("choice-max-width") - indicator - spacing - theme.size("space-sm")
    shown = box.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, room)
    if shown != text:
        box.setText(isolated(shown))
        box.setToolTip(text)
    return box


class WheelGuard(QObject):
    """Lists and date boxes take the mouse wheel only after a click on them; until then the wheel
    scrolls the page (scrolling Settings had changed the Cyberlearn courses' lists, which save at once)."""

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Wheel and not watched.hasFocus():
            event.ignore()   # Qt then hands the wheel to the page around it
            return True
        return super().eventFilter(watched, event)


_wheel_guard: WheelGuard | None = None


def no_wheel(widget):
    """See WheelGuard. Returns the widget."""
    global _wheel_guard
    if _wheel_guard is None:
        _wheel_guard = WheelGuard(QApplication.instance())
    # The default (WheelFocus) gives the focus to whatever the wheel passes over.
    widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    widget.installEventFilter(_wheel_guard)
    return widget


def push_button(text: str = "", role: str = "") -> QPushButton:
    """A plain button, with the hand cursor. `role`: its look in theme.qss ("small", "segment"...).
    Use this instead of QPushButton(...) everywhere."""
    button = hand(QPushButton(text))
    if role:
        button.setProperty("role", role)
    return button


def help_button(text: str, name: str = "") -> QPushButton:
    """K19: a small round "?" whose explanation shows under the mouse, and on a click too (for whoever does not
    think of the mouse). Rich text: a long explanation wraps."""
    button = push_button("?", "help")
    button.setObjectName(name)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    button.setToolTip(f"<p>{html.escape(text, quote=False)}</p>")
    button.clicked.connect(partial(_click_tip, button))
    return button


def _click_tip(button: QPushButton) -> None:
    """P43: the text as it is now (a page gives its "?" its text later: a click showed an empty box). V6: a page's
    "?" that has a `tour` (the main window gives it) opens its text with "Take the tour again" instead."""
    tip = button.toolTip()
    if not tip:
        return
    tour = getattr(button, "tour", None)
    if callable(tour):
        QToolTip.hideText()
        HelpPanel(tip, tour, button.window()).show_under(button)
        return
    SoftToolTips.anchor = (button, QPoint(0, 0))   # O10: under the "?" itself
    QToolTip.showText(button.mapToGlobal(QPoint(0, button.height())), tip, button)


class PopupPanel(QWidget):
    """C3d: a small panel under a button (a page's help, a long work's details); a click elsewhere closes it. Its
    content goes into `body`'s layout; `text` is its wrapping label (the subclass makes it)."""

    def __init__(self, name: str, spacing: str, parent):
        # Frameless and without Windows' own shadow, like the pop-up cards: a Popup alone drew black corners around
        # the rounded body (seen on 2026-11-19), the see-through part was not see-through.
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setObjectName(name)
        # Rounded corners: the window itself is see-through (Qt then paints no background for it), and the card
        # inside it has a pop-up card's look (39: its colours, corners and shadow, with room around it for the shadow).
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        body = self.body = Card(self)
        self.room = theme.size("space-lg")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(self.room, self.room, self.room, self.room)
        outer.addWidget(body)
        body.layout().setSpacing(theme.size(spacing))
        self.text: QLabel | None = None

    def fit(self) -> None:
        """R5: as tall as its text needs at its width: adjustSize() of a window does not count the lines a wrapping
        text takes (a long address took two lines in a panel left one line tall)."""
        layout = self.layout()
        # The text set just now: its lines are counted again (the layouts and their items keep the old sizes).
        for widget in (self.text, self.body):
            widget.updateGeometry()
        for found in (self.body.layout(), layout):
            found.invalidate()
        layout.activate()
        width = max(self.sizeHint().width(), self.minimumSizeHint().width())
        height = layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else self.sizeHint().height()
        self.resize(width, max(height, self.minimumSizeHint().height()))

    def place_under(self, button: QPushButton, at_end: bool) -> None:
        """Its card shown under `button`, lined up with its start, or with its end (`at_end`), kept on the screen (the
        window is larger by its shadow's room on each side)."""
        self.ensurePolished()
        self.fit()
        room = self.room
        below = button.mapToGlobal(QPoint(0, button.height() + theme.size("space-xs")))
        if QApplication.isRightToLeft() != at_end:
            x = below.x() + button.width() - self.width() + room
        else:
            x = below.x() - room
        screen = button.screen().availableGeometry() if button.screen() is not None else None
        if screen is not None:
            x = max(screen.left() - room, min(x, screen.right() + 1 + room - self.width()))
        self.move(x, below.y() - room)
        self.show()


class HelpPanel(PopupPanel):
    """V6: a page's "?" clicked: what the page is for, and "Take the tour again". A click elsewhere closes it."""

    def __init__(self, tip: str, tour, parent):
        super().__init__("help_panel", "space-md", parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.tour = tour
        self.text = QLabel(tip)
        self.text.setObjectName("help_text")
        self.text.setWordWrap(True)
        self.text.setFixedWidth(theme.size("tooltip-max-width"))
        again = small_button(i18n.t("tour_again"), "play")
        again.setObjectName("tour_again")
        again.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        again.clicked.connect(self._again)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(again)
        layout = self.body.layout()
        layout.addWidget(self.text)
        layout.addLayout(row)

    def _again(self) -> None:
        self.close()
        self.tour()

    def show_under(self, button: QPushButton) -> None:
        """Under the "?", going towards the page's middle (the "?" sits right after the title)."""
        self.place_under(button, at_end=False)


def primary_button(text: str, default: bool = True, icon_name: str = "") -> QPushButton:
    """The main button of a window (deep orange). `default=True`: it is also chosen when you
    press Enter. A button that sends something to the AI must use default=False.
    `icon_name`: a Lucide icon, in the colour of the button's text."""
    button = push_button(text)
    button.setProperty("role", "primary")
    button.setDefault(default)
    button.setAutoDefault(default)
    if icon_name:
        theme.set_icon(button, icon_name, "on-accent")
        size = theme.size("icon-size")
        button.setIconSize(QSize(size, size))
    return button


class FlowLayout(QLayout):
    """Widgets side by side, going on to the next line when the row is full, like the words of a
    sentence (Qt has no such layout built in). In Arabic the rows start on the right.
    O24: `one_line`, a row that wishes for one line (a page's buttons beside its title): beside other things it
    takes the room of one line while there is room, and goes on to the next lines only when there is not."""

    def __init__(self, parent=None, spacing: int = 8, one_line: bool = False):
        super().__init__(parent)
        self.items = []
        self.one_line = one_line
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    def addItem(self, item) -> None:
        self.items.append(item)

    def count(self) -> int:
        return len(self.items)

    def itemAt(self, index: int):
        return self.items[index] if 0 <= index < len(self.items) else None

    def takeAt(self, index: int):
        return self.items.pop(index) if 0 <= index < len(self.items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True  # the narrower, the more lines

    def heightForWidth(self, width: int) -> int:
        return self._arrange(QRect(0, 0, width, 0), move=False)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, move=True)

    def sizeHint(self) -> QSize:
        if not self.one_line:
            return self.minimumSize()
        hints = [item.sizeHint() for item in self.items if not item.isEmpty()]
        margins = self.contentsMargins()
        return QSize(sum(hint.width() for hint in hints) + self.spacing() * max(0, len(hints) - 1)
                     + margins.left() + margins.right(),
                     max((hint.height() for hint in hints), default=0) + margins.top() + margins.bottom())

    def minimumSize(self) -> QSize:
        # As narrow as its widest widget: the others go on to the next lines.
        size = QSize()
        for item in self.items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    def _arrange(self, rect: QRect, move: bool) -> int:
        """Place the widgets (or only measure, `move=False`), and return the height they need."""
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        parent = self.parentWidget()
        rtl = parent is not None and parent.layoutDirection() == Qt.LayoutDirection.RightToLeft
        x, y, line_height = area.x(), area.y(), 0
        for item in self.items:
            if item.isEmpty():
                continue  # a hidden widget
            hint = item.sizeHint()
            if item.hasHeightForWidth():
                # Its wrapped lines at the width it gets (a tile was taller than its text in Arabic: K24).
                hint.setHeight(item.heightForWidth(hint.width()))
            if x + hint.width() > area.right() + 1 and line_height > 0:
                x, y, line_height = area.x(), y + line_height + self.spacing(), 0
            if move:
                left = area.right() + 1 - (x - area.x()) - hint.width() if rtl else x
                item.setGeometry(QRect(QPoint(left, y), hint))
            x += hint.width() + self.spacing()
            line_height = max(line_height, hint.height())
        return y + line_height - rect.y() + margins.bottom()


class VerticalScroll(QScrollArea):
    """O24: a page's scrolling area, up and down only: it is never narrower than its content needs, so the window
    cannot get narrower than a page and nothing scrolls sideways or is cut (a narrow window had made the AI page
    scroll sideways). Its content gets the area's whole width, as with setWidgetResizable."""

    def __init__(self, content: QWidget | None = None, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._width = -1
        self._check = QTimer(self)
        self._check.setSingleShot(True)
        self._check.timeout.connect(self._content_changed)
        if content is not None:
            self.setWidget(content)

    def setWidget(self, content: QWidget) -> None:
        super().setWidget(content)
        content.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.widget() and event.type() == QEvent.Type.LayoutRequest:
            self._check.start(0)   # after the content's layout has measured itself
        return super().eventFilter(watched, event)

    def _content_changed(self) -> None:
        width = self.minimumSizeHint().width()
        if width != self._width:
            self._width = width
            self.updateGeometry()

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        content = self.widget()
        if content is None:
            return hint
        bar = self.verticalScrollBar().sizeHint().width() if (
            self.verticalScrollBarPolicy() != Qt.ScrollBarPolicy.ScrollBarAlwaysOff) else 0
        margins = self.contentsMargins()
        return QSize(content.minimumSizeHint().width() + bar + margins.left() + margins.right(), hint.height())


def page_layout(title: str, help_text: str = "") -> tuple[QWidget, QVBoxLayout, "ElidedLabel", QLabel, "FlowLayout"]:
    """An empty page of the main window with its header: a small muted line (one line; a long
    path is shortened in its middle), the big title, and the page's buttons on the other side.
    M2: `help_text`, a "?" right after the title: what the page is for, in a few lines.
    Returns (the page, its layout, the small line, the title, the row for the buttons)."""
    page = QWidget()
    layout = QVBoxLayout(page)
    # No margin on the sides here: each part of the page gets it (side_margins), so a scrolling
    # area can go up to the window's edges (room for the cards' shadows).
    layout.setContentsMargins(0, theme.size("space-md"), 0, 0)
    layout.setSpacing(theme.size("space-xl"))
    eyebrow = ElidedLabel(mode=Qt.TextElideMode.ElideMiddle)
    eyebrow.setProperty("role", "eyebrow")
    heading = QLabel(title)
    heading.setProperty("role", "heading")
    heading.setWordWrap(True)
    # The small line has a line of its own, above the title and the buttons: beside them, a narrow
    # window shortened it ("Thursday …d morning", G1).
    top = QHBoxLayout()
    side_margins(top)
    top.addWidget(eyebrow)
    # O24: the buttons go on to a second line when the window is narrow (the widest page made the whole window wide).
    actions = FlowLayout(spacing=theme.size("space-sm"), one_line=True)
    header = QHBoxLayout()
    side_margins(header)
    header.addWidget(heading)
    if help_text:
        header.addWidget(help_button(help_text, "page_help"), alignment=Qt.AlignmentFlag.AlignVCenter)
    header.addStretch(1)
    header.addLayout(actions)
    titles = QVBoxLayout()
    titles.setSpacing(theme.size("space-xs"))
    titles.addLayout(top)
    titles.addLayout(header)
    layout.addLayout(titles)
    return page, layout, eyebrow, heading, actions


def scroll_body(layout: QVBoxLayout, spacing: int, top: bool = True,
                kind=QVBoxLayout) -> tuple[QLayout, VerticalScroll]:
    """C3d: a page's scrolling part, added to its `layout` (stretched): (its body, the scrolling area). The body has
    the page's margins and `spacing`; `top`: what it holds stays at the top; `kind`: QGridLayout for a grid."""
    holder = QWidget()
    body = kind(holder)
    margin = theme.size("space-xxl")
    body.setContentsMargins(margin, theme.size("space-sm"), margin, margin)
    body.setSpacing(spacing)
    if top:
        body.setAlignment(Qt.AlignmentFlag.AlignTop)
    scroll = VerticalScroll(holder)
    layout.addWidget(scroll, stretch=1)
    return body, scroll


def fill_page(owner: QWidget, page: QWidget) -> None:
    """C3d: `page` (page_layout()'s) fills `owner`, a page of the main window, with no margin."""
    outer = QVBoxLayout(owner)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.addWidget(page)


def clear_layout(layout: QLayout) -> None:
    """Empty a layout before it is filled again: its widgets are deleted (later, safely: one of
    them may be the button you just clicked), and the layouts inside it too. K11: a widget that
    goes away gives up the keyboard first: Qt would give it to the next row, and a scroll area
    would follow it (the page jumped to the end of its list after a click)."""
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            focus = QApplication.focusWidget()
            if focus is not None and (focus is widget or widget.isAncestorOf(focus)):
                focus.clearFocus()
            # Hidden now: never drawn again, even before it is deleted.
            widget.hide()
            widget.deleteLater()
        elif item.layout() is not None:
            clear_layout(item.layout())
            item.layout().deleteLater()


def _scroll_area_of(where) -> QAbstractScrollArea | None:
    """The scroll area a layout or a widget is in (itself, when it is one), or None."""
    if isinstance(where, QLayout):
        where = where.parentWidget()
    while where is not None and not isinstance(where, QAbstractScrollArea):
        where = where.parentWidget()
    return where


class _ScrollBack(QObject):
    """K1, K11: brings a list that was built again back to where you were scrolled. Its new rows
    appear a moment later (Qt shows them after the rebuild): the list is short for a moment, and
    the scroll went to the top. For a second, each time the list's height changes, the scroll goes
    as far back as it can; a move of yours ends it."""

    WAIT_MS = 1000

    def __init__(self, scroll: QAbstractScrollArea, value: int):
        super().__init__(scroll)
        self.value = value
        self.alive = True
        self.bar = scroll.verticalScrollBar()
        # Deleted with this object, its connections go too (no disconnect needed).
        self.bar.rangeChanged.connect(self._height_changed)
        self.bar.actionTriggered.connect(self._moved_by_you)   # the wheel, the arrows, the scroll bar
        QTimer.singleShot(self.WAIT_MS, self, self.stop)
        if self.bar.maximum() >= value:
            self.bar.setValue(value)

    def waiting(self) -> bool:
        """Still bringing the list back: it is shorter than where you were, for now."""
        return self.alive and self.bar.maximum() < self.value

    def _height_changed(self, _low: int, high: int) -> None:
        if self.alive:
            self.bar.setValue(min(self.value, high))

    def _moved_by_you(self, _action: int) -> None:
        self.stop()

    def stop(self) -> None:
        if self.alive:
            self.alive = False
            self.deleteLater()


def _scroll_back(scroll: QAbstractScrollArea, keep: bool) -> None:
    """Where the list goes back to: where you are now (or the top); while a rebuild just before is
    still bringing the list back, the place it is bringing it to (two rebuilds after one click)."""
    earlier = [each for each in scroll.findChildren(_ScrollBack) if each.alive]
    waiting = [each for each in earlier if each.waiting()]
    value = (waiting[-1].value if waiting else scroll.verticalScrollBar().value()) if keep else 0
    for each in earlier:
        each.stop()
    _ScrollBack(scroll, value)


def hold_scroll(where, keep: bool = True) -> None:
    """K11: call it before a page's list is built again: the page comes back to where you were
    scrolled (`keep=False`: to the top, another list). `where`: the list's layout, or a widget in
    the scroll area."""
    scroll = _scroll_area_of(where)
    if scroll is not None:
        _scroll_back(scroll, keep)


def side_margins(layout: QLayout, bottom: int = 0) -> None:
    """The page's margin on both sides: the same for every part of a page, so they line up."""
    margin = theme.size("space-xxl")
    layout.setContentsMargins(margin, 0, margin, bottom)


def icon_button(text: str, icon_name: str) -> QPushButton:
    """A button with a Lucide icon (re-tinted when light/dark changes)."""
    button = push_button(text)
    theme.set_icon(button, icon_name)
    size = theme.size("icon-size")
    button.setIconSize(QSize(size, size))
    return button


def small_button(text: str, icon_name: str = "") -> QPushButton:
    """A small button inside a row or beside a title, with an optional small Lucide icon."""
    button = push_button(text, "small")
    if icon_name:
        theme.set_icon(button, icon_name)
        size = theme.size("icon-size-small")
        button.setIconSize(QSize(size, size))
    return button


class ElidedLabel(QLabel):
    """One line of text that never makes its window wider: a text too long for the room it gets
    is shortened with "…" (at its end, or in its middle: a folder path keeps its start and its
    end). Pointing at a shortened text shows all of it. Give it its text with set_full_text()."""

    def __init__(self, text: str = "", mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight, parent=None):
        super().__init__(parent)
        self.mode = mode
        self.full_text = ""
        # "Ignored": the layout gives it the width there is, whatever its text.
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.set_full_text(text)

    def set_full_text(self, text: str) -> None:
        self.full_text = text
        self._shorten()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._shorten()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        # The theme gave it its font, or it moved into a window with another direction.
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.LayoutDirectionChange):
            self._shorten()

    def _shorten(self) -> None:
        shown = self.fontMetrics().elidedText(self.full_text, self.mode, self.width())
        # Qt aligns a text by its own language: a French name would sit on the left in the Arabic
        # interface. An invisible direction mark (right-to-left or left-to-right) makes the text
        # follow the interface instead.
        right_to_left = self.layoutDirection() == Qt.LayoutDirection.RightToLeft
        # A shortened text is one isolated run, so its "…" stays at its own end (a French name in the Arabic
        # interface showed it at its start: the timer's title, the batch of stage 5).
        self.setText(("‏" if right_to_left else "‎") + (isolated(shown) if shown != self.full_text else shown))
        self.setToolTip(self.full_text if shown != self.full_text else "")


class SubjectChip(QWidget):
    """The tinted square with the subject's dot (like in the reference image). Painted here:
    its colours come from the theme (the subject colour, made lighter by @chip-tint)."""

    def __init__(self, subject_color: int, parent=None):
        super().__init__(parent)
        self.subject_color = subject_color
        size = theme.size("chip-size")
        self.setFixedSize(size, size)
        theme.current().changed.connect(self.update)

    def paintEvent(self, _event) -> None:
        current = theme.current()
        color = current.subject_color(self.subject_color)
        soft = QColor(color)
        soft.setAlphaF(current.fraction("chip-tint"))
        radius = current.size("chip-radius")
        dot = current.size("chip-dot")
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(soft)
        painter.drawRoundedRect(QRectF(self.rect()), radius, radius)
        painter.setBrush(color)
        painter.drawEllipse(QRectF((self.width() - dot) / 2, (self.height() - dot) / 2, dot, dot))
        painter.end()


class ProgressRing(QWidget):
    """A ring that fills up with a %, in a subject's colour, with the % in its middle: how much of
    a subject you studied (the subject cards, Stage 9). None = nothing to count yet ("–").

    With a `name` (part D1) the ring fills up when it appears: from 0 when its page opens, else
    from the value the ring with this name showed last (motion.fill)."""

    def __init__(self, percent: int | None, subject_color: int, text: str, parent=None, name: str = "",
                 on_band: bool = False):
        """`on_band`: the ring sits on a header in the subject's colour, so it is drawn in the
        header's text colour (part D2)."""
        super().__init__(parent)
        self.percent = percent
        self.subject_color = subject_color
        self.text = text  # "40%" in the interface language
        self.name = name
        self.on_band = on_band
        # The part of the ring drawn now; it moves up to `percent`.
        self.shown = float(percent or 0)
        self.movement = None
        size = theme.size("ring-size")
        self.setFixedSize(size, size)
        theme.current().changed.connect(self.update)

    def showEvent(self, event) -> None:
        # Qt calls this when the ring appears (its page opens, or its card was just built).
        super().showEvent(event)
        if self.name:
            motion.stop(self.movement)
            self.movement = motion.fill(self, self.name, self.percent or 0, self._show)

    def _show(self, value: float) -> None:
        self.shown = value
        self.update()  # draw again

    def paintEvent(self, _event) -> None:
        current = theme.current()
        width = current.size("ring-width")
        rect = QRectF(self.rect()).adjusted(width / 2, width / 2, -width / 2, -width / 2)
        track, filled, text = current.color("track"), current.subject_color(self.subject_color), current.color("text")
        if self.on_band:
            filled = text = current.color("on-band")
            track = QColor(filled)
            track.setAlphaF(current.fraction("ring-track-on-band"))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(track, width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawEllipse(rect)  # the empty ring
        if self.shown > 0:
            pen.setColor(filled)
            painter.setPen(pen)
            # From the top, clockwise (Qt counts angles in 1/16 degree).
            painter.drawArc(rect, 90 * 16, -round(3.6 * min(self.shown, 100) * 16))
        font = QFont(self.font())
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(text)
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "–" if self.percent is None else self.text)
        painter.end()


class Bar(QProgressBar):
    """A thin rounded bar (0-100) that MOVES to its value instead of jumping there (part D1):
      - with a `name`, it fills up when it appears, like a ProgressRing (motion.fill);
      - set_target() gives a new value to a bar that stays on the page (the AI used this week,
        the bar of a practice session): the bar moves from where it is.
    `target` is the real value; value() is what is drawn at this moment."""

    def __init__(self, percent: int, name: str = "", parent=None):
        super().__init__(parent)
        self.setRange(0, 100)
        self.setTextVisible(False)
        self.name = name
        self.target = max(0, min(100, int(percent)))
        self.movement = None
        self.setValue(self.target)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.name:
            motion.stop(self.movement)
            self.movement = motion.fill(self, self.name, self.target, self._show)

    def set_target(self, percent: int) -> None:
        target = max(0, min(100, int(percent)))
        if target == self.target:
            return
        self.target = target
        motion.stop(self.movement)
        self.movement = None
        if self.isVisible():
            self.movement = motion.animate(self, self.value(), target, self._show)
        else:
            self.setValue(target)  # nobody is looking: no movement

    def jump(self, percent: int) -> None:
        """A new value at once, with no movement (a new practice session starts again at 0)."""
        motion.stop(self.movement)
        self.movement = None
        self.target = max(0, min(100, int(percent)))
        self.setValue(self.target)

    def _show(self, value: float) -> None:
        self.setValue(round(value))


def progress_bar(percent: int, subject_color: int | None = None, name: str = "") -> Bar:
    """A thin rounded bar (0-100), in the subject's colour (or the accent colour). `name`: see Bar."""
    bar = Bar(percent, name)
    if subject_color is not None:
        bar.setProperty("subject", str(subject_color % 10))
    return bar


class KindChip(QWidget):
    """The tinted square with the icon of a document's kind (a lecture, a TP, an old exam...), in
    its subject's colour (part D2). Painted like SubjectChip."""

    def __init__(self, kind: str, subject_color: int, parent=None):
        super().__init__(parent)
        self.icon_name = KIND_ICONS.get(kind or "", "file-text")
        self.subject_color = subject_color
        size = theme.size("kind-chip")
        self.setFixedSize(size, size)
        theme.current().changed.connect(self.update)

    def paintEvent(self, _event) -> None:
        current = theme.current()
        soft = current.subject_color(self.subject_color)
        soft.setAlphaF(current.fraction("chip-tint"))
        radius = current.size("chip-radius")
        mark = current.size("icon-size")
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(soft)
        painter.drawRoundedRect(QRectF(self.rect()), radius, radius)
        icon = current.icon(self.icon_name, f"subject{self.subject_color % 10}")
        icon.paint(painter, QRect((self.width() - mark) // 2, (self.height() - mark) // 2, mark, mark))
        painter.end()


class CheckMark(QWidget):
    """A small round mark for something done or still to do (a section, the "done" message):
      state "done"     a green circle with a check mark
      state "started"  an empty circle with a dot in it (part D2)
      state ""         an empty circle (part D2)
    `pop=True`: it pops when it appears, once: it grows from small to a little too big, then
    takes its size (the curve "OutBack" does that). pop() makes it pop again.
    `clickable=True` (part D2): the circle is a small button (signal `clicked`) with the hand
    cursor; under the mouse, a circle that is not done shows the check mark it would get."""

    clicked = Signal()

    def __init__(self, pop: bool = False, parent=None, state: str = "done", clickable: bool = False):
        super().__init__(parent)
        size = theme.size("check-size")
        self.setFixedSize(size, size)
        self.state = state
        self.clickable = clickable
        if clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            # Qt then draws it again when the mouse comes over it or leaves it.
            self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.level = 1.0  # its size now: 1 = normal
        self._pop_on_show = pop
        self.movement = None
        theme.current().changed.connect(self.update)

    def mousePressEvent(self, event) -> None:
        # Accepted: the click stays here (a circle inside a list item must not choose the item).
        if self.clickable and event.button() == Qt.MouseButton.LeftButton:
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self.clickable and event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            if self.rect().contains(event.position().toPoint()):
                self.clicked.emit()
        else:
            super().mouseReleaseEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._pop_on_show:
            self._pop_on_show = False
            self.pop()

    def pop(self) -> None:
        motion.stop(self.movement)
        self.movement = motion.animate(self, 0.3, 1.0, self._show, "motion-pop", QEasingCurve.Type.OutBack)

    def _show(self, level: float) -> None:
        self.level = level
        self.update()

    def paintEvent(self, _event) -> None:
        current = theme.current()
        # The circle is smaller than the widget: room for the pop.
        circle = 0.8 * min(self.width(), self.height())
        mark = round(0.6 * circle)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        # Everything is drawn around the middle, bigger or smaller by `level`.
        painter.translate(self.width() / 2, self.height() / 2)
        painter.scale(self.level, self.level)
        area = QRectF(-circle / 2, -circle / 2, circle, circle)
        pointed = self.clickable and self.underMouse()
        if self.state == "done" or pointed:
            line = current.size("circle-line")
            if self.state != "done":
                # Not done, under the mouse: the done look, faint (what a click would give). It
                # must stay weaker than a circle that is really done.
                painter.setOpacity(current.fraction("circle-hint"))
            # A done circle under the mouse gets a line around it: a click takes it back.
            outlined = pointed and self.state == "done"
            painter.setPen(QPen(current.color("badge-done-fg"), line) if outlined else Qt.PenStyle.NoPen)
            painter.setBrush(current.color("badge-done-bg"))
            painter.drawEllipse(area.adjusted(line / 2, line / 2, -line / 2, -line / 2) if outlined else area)
            current.icon("check", "badge-done-fg").paint(painter, QRect(-mark // 2, -mark // 2, mark, mark))
        else:
            line = current.size("circle-line")
            painter.setPen(QPen(current.color("border-strong"), line))
            painter.setBrush(current.color("surface"))
            painter.drawEllipse(area.adjusted(line / 2, line / 2, -line / 2, -line / 2))
            if self.state == "started":
                dot = circle * 0.36
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(current.color("accent"))
                painter.drawEllipse(QRectF(-dot / 2, -dot / 2, dot, dot))
        painter.end()


def integrate_title_bar(window: QWidget, add_space: bool = True) -> None:
    """No separate title bar (Windows 11 style): the window's own colours go up to its top edge.
    Windows still draws the small icon, the title and the 3 buttons in a thin strip there, and
    still moves, snaps and resizes the window. Nothing clickable may be in that strip, so the
    window's layout gets an empty space of @titlebar-height at its top."""
    with warnings.catch_warnings():
        # PySide warns about an old name that shares this flag's value.
        warnings.simplefilter("ignore", DeprecationWarning)
        window.setWindowFlag(Qt.WindowType.ExpandedClientAreaHint, True)
        window.setWindowFlag(Qt.WindowType.NoTitleBarBackgroundHint, True)
    # Qt would also move the content down by its own guess of the strip's height (too small, and
    # different on each screen). The window keeps that strip empty itself (@titlebar-height).
    window.setAttribute(Qt.WidgetAttribute.WA_ContentsMarginsRespectsSafeArea, False)
    # `add_space=False`: the window makes that empty space itself (the main window does).
    layout = window.layout()
    if add_space and layout is not None:
        layout.insertSpacing(0, theme.size("titlebar-height"))
    window.installEventFilter(_Shown(window))
    if i18n.is_rtl():
        _NameAtStart(window)


# R13 (round 2): Qt 6.12 draws a window's name in its title strip with the application's direction: in Arabic it went
# to the right end, under the 3 buttons, whatever its text. There Qt's own name is a space, the app writes the name
# itself where Qt writes it in English, and Windows keeps the real name (the taskbar, Alt+Tab).
BLANK_TITLE = " "


class _NameAtStart(QObject):
    """R13: the window's real name (`title`) in a label (`label`, "title_strip_name") at Qt's place for it: 12 + 28 ×
    the scale pixels from the left (QWindowsWindow::updateCustomTitlebar), shortened with "…" before the buttons."""

    def __init__(self, window: QWidget):
        super().__init__(window)
        self.window = window
        self.title = ""
        self.label = QLabel(window)
        self.label.setObjectName("title_strip_name")
        self.label.setProperty("role", "title_strip")
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute
                                | Qt.AlignmentFlag.AlignVCenter)
        window.installEventFilter(self)
        self.take(window.windowTitle())

    def take(self, title: str) -> None:
        """A new name for the window: kept here, given to Windows, and Qt's own made blank (before Qt draws it: its
        strip is drawn again only when the window's size or state changes)."""
        if title == BLANK_TITLE:
            return
        self.title = title
        self.window.setWindowTitle(BLANK_TITLE)
        self.window.setAccessibleName(title)
        native_title(self.window, title)
        self.place()

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if kind == QEvent.Type.WindowTitleChange:
            self.take(watched.windowTitle())
        elif kind == QEvent.Type.Show:
            # Qt gives the new native window its (blank) title after it was made: Windows' name is given back here.
            native_title(watched, self.title)
            self.place()
        elif kind in (QEvent.Type.Resize, QEvent.Type.DevicePixelRatioChange):
            self.place()
        return False

    def place(self) -> None:
        scale = self.window.devicePixelRatioF() or 1.0
        strip, button = strip_sizes(self.window)
        left = round((12 + 28 * scale) / scale)
        room = self.window.width() - left - round(strip_buttons(self.window.windowFlags()) * button / scale) \
            - theme.size("space-sm")
        self.label.ensurePolished()
        text = self.label.fontMetrics().elidedText(self.title, Qt.TextElideMode.ElideRight, max(0, room))
        self.label.setText(text)
        self.label.setGeometry(left, 0, max(0, min(self.label.sizeHint().width(), room)),
                               round((strip + 2) / scale))
        self.label.setVisible(bool(text) and room > 0)
        self.label.raise_()


def strip_sizes(window: QWidget) -> tuple[int, int]:
    """R13: the title strip's height and one button's width in the screen's pixels, as Qt measures them (Windows' own
    sizes at the window's DPI: title_buttons.strip_of); before the window exists, and off Windows, the theme's."""
    handle = int(window.internalWinId() or 0)
    if handle and sys.platform == "win32" and QApplication.platformName() == "windows":
        try:
            strip = title_buttons.strip_of(handle)
            return strip.height, strip.button
        except (AttributeError, OSError, ValueError):
            pass
    height = round(theme.size("titlebar-height") * (window.devicePixelRatioF() or 1.0))
    return height, int(height * 1.5)


def strip_buttons(flags) -> int:
    """R13: how many buttons Qt draws in the strip (its own rule, the same as its hit test's: title_buttons.button_at):
    all three, unless the window chooses its buttons (then the ones it asks for)."""
    default = not flags & Qt.WindowType.CustomizeWindowHint
    return sum(1 for _code, hint in title_buttons.BUTTONS if default or flags & hint)


def native_title(window: QWidget, title: str) -> None:
    """R13: Windows' own name of the window (the taskbar, Alt+Tab) while Qt's is blank. Only on Windows, once the
    window exists."""
    handle = int(window.internalWinId() or 0)
    if not handle or sys.platform != "win32" or QApplication.platformName() != "windows":
        return
    try:
        import ctypes
        ctypes.windll.user32.SetWindowTextW(ctypes.c_void_p(handle), title)
    except (AttributeError, OSError, ValueError):
        pass


class _Shown(QObject):
    """A window's shows. At the first, it asks Windows 11 for round corners (G5): the title strip of
    integrate_title_bar() had square ones (Windows 10 and the tests' offscreen platform skip it). 42a: at each show
    while another program has the keyboard (a pop-up card's button), the window comes in front of it."""

    def __init__(self, window: QWidget, corners: bool = True):
        super().__init__(window)
        self.corners = corners

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Show:
            if self.corners:
                self.corners = False
                round_corners(watched)
            if QApplication.applicationState() != Qt.ApplicationState.ApplicationActive:
                QTimer.singleShot(0, self, self._in_front)   # once Windows has shown it
        return False

    def _in_front(self) -> None:
        to_front(self.parent())


def round_corners(window: QWidget, small: bool = False, border: str = "") -> None:
    """Windows 11's round corners for a window (G5); `small` for a tooltip (J2); `border`: a theme colour for the
    thin line Windows draws around it."""
    if sys.platform != "win32" or QApplication.platformName() != "windows":
        return
    try:
        import ctypes
        handle = ctypes.c_void_p(int(window.winId()))
        # DWMWCP_ROUNDSMALL (3) or DWMWCP_ROUND (2), for DWMWA_WINDOW_CORNER_PREFERENCE (33).
        preference = ctypes.c_int(3 if small else 2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(handle, 33, ctypes.byref(preference), ctypes.sizeof(preference))
        if border:
            color = theme.current().color(border)
            colorref = ctypes.c_uint(color.red() | color.green() << 8 | color.blue() << 16)   # 0x00BBGGRR
            ctypes.windll.dwmapi.DwmSetWindowAttribute(handle, 34, ctypes.byref(colorref), ctypes.sizeof(colorref))
    except (AttributeError, OSError, ValueError):
        pass


def to_front(window: QWidget) -> None:
    """42a: a window of the app in front of the other programs' windows. Windows gives the keyboard only to the
    program you work in: a window that a pop-up card's button opened (a card never takes the keyboard) stayed behind
    them. It does not take the keyboard: a click on it does. Windows only (the tests' offscreen platform: nothing)."""
    if (sys.platform != "win32" or QApplication.platformName() != "windows" or not window.isVisible()
            or window.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)):
        return
    window.raise_()
    if not window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint:   # kept in front: raise_() was enough
        above_other_programs(int(window.winId()))


def above_other_programs(handle: int) -> bool:
    """42a: Windows' window `handle` above every other window, then no longer kept there (HWND_TOPMOST, then
    HWND_NOTOPMOST, without moving, sizing or activating it). False: Windows refused."""
    try:
        import ctypes
        return all(ctypes.windll.user32.SetWindowPos(ctypes.c_void_p(handle), ctypes.c_void_p(place), 0, 0, 0, 0,
                                                     0x0013) for place in (-1, -2))
    except (AttributeError, OSError, ValueError):
        return False


class SoftToolTips(QObject):
    """J2: every tooltip in the app's look: no hard drop shadow (asked before its window is made), round corners
    and a thin line in the theme's colour (Windows 11), the colours and padding of theme.qss `QToolTip`.
    O10: the box as wide as its text (a longer one wraps at @tooltip-max-width) and just under the thing it explains,
    from its start (its right end in Arabic), above it when there is no room under it; not at the mouse.
    main.py installs it on the application."""

    anchor: tuple | None = None   # (the widget whose tooltip was asked for, the point under the mouse in it)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.placing = False

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if kind == QEvent.Type.ToolTip and watched.isWidgetType():
            # The last widget that gets it is the one that shows its tooltip (the others pass it to their parent).
            SoftToolTips.anchor = (watched, event.pos())
        elif watched.isWidgetType() and watched.metaObject().className() == "QTipLabel":
            if kind == QEvent.Type.Polish:
                # setWindowFlags, not setWindowFlag: PySide's setWindowFlag lost the high flags (this one too).
                watched.setWindowFlags(watched.windowFlags() | Qt.WindowType.NoDropShadowWindowHint)
                watched.setMargin(0)   # R6: theme.qss's padding is the only space around the text
            elif kind == QEvent.Type.Show:
                round_corners(watched, small=True, border="card-border")
                self.place(watched)
            elif kind in (QEvent.Type.Move, QEvent.Type.Resize) and not self.placing:
                self.place(watched)   # Qt placed it again (a new text for the same box)
        return False

    def place(self, tip: QLabel) -> None:
        self.placing = True
        try:
            fit_tip(tip)
            anchor = anchor_rect(SoftToolTips.anchor)
            if anchor is not None:
                where = tip_position(anchor, tip.size(), tip.screen().availableGeometry(), tip.isRightToLeft())
                if where != tip.pos():
                    tip.move(where)
        finally:
            self.placing = False


def fit_tip(tip: QLabel) -> None:
    """O10: a tooltip as wide as its text, at most @tooltip-max-width (then it wraps), and as tall as its lines. Qt
    made a rich text box about half as wide, so it wrapped into many lines and covered what was under it. R6: Qt's
    tooltip also keeps a margin of its own (its frame's width, which the style sheet's padding made 12 px): with
    theme.qss's padding a line of 16 px stood in a box of 56 at 175 %; only the padding stays."""
    if tip.margin():
        tip.setMargin(0)
    margins = tip.contentsMargins()
    tip.setWordWrap(False)   # the label's own width of its text on one line (its padding included)
    width = min(tip.sizeHint().width(), theme.size("tooltip-max-width") + margins.left() + margins.right()
                + 2 * tip.margin())
    tip.setWordWrap(True)    # a longer text wraps (a plain one too, instead of one line across the screen)
    height = tip.heightForWidth(width)
    size = QSize(width, height if height > 0 else tip.sizeHint().height())
    if tip.size() != size:
        tip.resize(size)


def anchor_rect(anchor: tuple | None) -> QRect | None:
    """O10: where the thing a tooltip explains is on the screen: the widget, or in a list or a table its row's cell."""
    if anchor is None:
        return None
    widget, point = anchor
    try:
        if not widget.isVisible():
            return None
        view = widget.parentWidget()
        rect = widget.rect()
        if isinstance(view, QAbstractItemView) and widget is view.viewport():
            index = view.indexAt(point)
            if index.isValid():
                rect = view.visualRect(index).intersected(widget.rect())
        return QRect(widget.mapToGlobal(rect.topLeft()), rect.size())
    except RuntimeError:   # the widget was deleted meanwhile
        return None


def tip_position(anchor: QRect, size: QSize, screen: QRect, right_to_left: bool) -> QPoint:
    """O10: just under `anchor`, from its start (its right end in Arabic); above it when there is no room under it;
    always on the screen."""
    gap = theme.size("space-xs")
    x = anchor.right() + 1 - size.width() if right_to_left else anchor.left()
    y = anchor.bottom() + 1 + gap
    if y + size.height() > screen.bottom() + 1:
        y = anchor.top() - gap - size.height()
    x = max(screen.left(), min(x, screen.right() + 1 - size.width()))
    y = max(screen.top(), min(y, screen.bottom() + 1 - size.height()))
    return QPoint(x, y)


_CARD_PLACES: list[QRect] = []   # 42a: where the pop-up cards whose button runs now are (asked_on_card())


@contextmanager
def asked_on_card(place: QRect):
    """42a: while a pop-up card's button runs, the question it asks opens over the card (`place`, on the screen) and
    stays in front of every window until it is answered: a card never takes the keyboard, so Windows opened the
    question behind the window you work in, and the card waited for it (it looked frozen). A question asked inside a
    window that the button opened opens over that window, as usual."""
    _CARD_PLACES.append(QRect(place))
    try:
        yield
    finally:
        _CARD_PLACES.pop()


def centred_on(place: QRect, size: QSize) -> QPoint:
    """42a: the top-left corner of a window of `size` centred on `place`, kept inside that screen's free area."""
    screen = QApplication.screenAt(place.center()) or QApplication.primaryScreen()
    area = screen.availableGeometry()
    x = max(area.left(), min(place.center().x() - size.width() // 2, area.right() + 1 - size.width()))
    y = max(area.top(), min(place.center().y() - size.height() // 2, area.bottom() + 1 - size.height()))
    return QPoint(x, y)


class QuestionWindow(QDialog):
    """42b: a question's window is only its rounded card: no frame and no title bar, see-through around the card
    (theme.qss `QDialog#question`). A press on the card (not on a button) moves it, as its title bar did. 42a:
    `over`, the place of the pop-up card it opens over."""

    def __init__(self, parent, flags, over: QRect | None = None):
        super().__init__(parent, flags)
        self.setObjectName("question")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.over = over

    def showEvent(self, event) -> None:
        if not event.spontaneous():
            # Qt measured the wrapped texts at the width they wished, narrower than the window: an empty line was left.
            height = self.heightForWidth(self.width())
            if height > 0:
                self.resize(self.width(), max(height, self.minimumSizeHint().height()))
        super().showEvent(event)   # over its window
        if self.over is not None and not event.spontaneous():   # at its size once its look is applied
            self.move(centred_on(self.over, self.size()))

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.windowHandle() is not None:
            self.windowHandle().startSystemMove()
            return
        super().mousePressEvent(event)


def question(parent, title: str, text: str, details: str = "", buttons=(), safe: str = "cancel",
             escape: str | None = None, icon: str = "info") -> str:
    """A question in the app's own look (G5, instead of Qt's message box), only its rounded card (42b, the user's
    «دع النافذة البيضوية فقط»): an icon in a tinted square, the text, the details as a quieter line, and the buttons
    [(key, text, main?)]. `safe` is the default (Enter); `escape` (else `safe`) is what Esc gives. 42a: asked by a
    pop-up card's button, it opens over the card, in front of every window (asked_on_card()). Returns the key of the
    answer."""
    on_card = _CARD_PLACES[-1] if _CARD_PLACES and QApplication.activeModalWidget() is None else None
    flags = Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint
    if on_card is not None:
        flags |= Qt.WindowType.WindowStaysOnTopHint
    dialog = QuestionWindow(parent, flags, on_card)
    dialog.setWindowTitle(title)   # 42b: not shown; the window's name for Windows (and screen readers)
    dialog.setMinimumWidth(theme.size("dialog-width"))
    answer = [escape or safe]
    outer = QVBoxLayout(dialog)
    margin = theme.size("space-lg")   # room for the card's shadow
    outer.setContentsMargins(margin, margin, margin, margin)
    card = Card(dialog)   # 39: in a pop-up card's look (its colours, corners and shadow)
    card.setObjectName("question_card")
    outer.addWidget(card)
    layout = card.layout()
    layout.setSpacing(theme.size("space-lg"))
    layout.addLayout(dialog_header(icon, text, details, "question_text"))
    row = QHBoxLayout()
    row.addStretch()
    for key, text_of_button, main in buttons:
        button = primary_button(text_of_button, default=False) if main else push_button(text_of_button)
        button.setObjectName(f"answer:{key}")
        button.setAutoDefault(key == safe)
        button.setDefault(key == safe)
        button.clicked.connect(partial(_answered, dialog, answer, key))
        row.addWidget(button)
    layout.addLayout(row)
    dialog.installEventFilter(_Shown(dialog, corners=False))   # 42a: in front when another program has the keyboard
    dialog.exec()
    dialog.deleteLater()   # P43: a question's window stayed in memory for the whole run
    return answer[0]


class CheckedDialog(QDialog):
    """C3d: a dialog whose Save checks its fields first: `check()` says what is wrong ("": nothing), shown in its
    `problem` label; with nothing wrong the dialog is accepted."""

    def _try_save(self) -> None:
        problem = self.check()
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))
        if not problem:
            self.accept()


def save_cancel(dialog: QDialog, on_save, text: str = "", name: str = "") -> QHBoxLayout:
    """C3d: a dialog's bottom row: "Cancel" (it closes the dialog, as Esc does; never Enter's) and the primary `text`
    button ("Save"), which Enter presses and `on_save` answers. `name`: that button's object name."""
    save = primary_button(text or i18n.t("save"))
    if name:
        save.setObjectName(name)
    save.clicked.connect(on_save)
    cancel = push_button(i18n.t("cancel"))
    cancel.setAutoDefault(False)
    cancel.clicked.connect(dialog.reject)
    row = QHBoxLayout()
    row.addStretch()
    row.addWidget(cancel)
    row.addWidget(save)
    return row


def close_row(dialog: QDialog, text: str = "", name: str = "") -> QHBoxLayout:
    """C3d: a dialog's bottom row with its one primary button at the end ("Close" by default): it accepts the
    dialog. `name`: the button's object name."""
    button = primary_button(text or i18n.t("close"))
    if name:
        button.setObjectName(name)
    button.clicked.connect(dialog.accept)
    row = QHBoxLayout()
    row.addStretch()
    row.addWidget(button)
    return row


def done_with(dialog: QDialog) -> None:
    """P43: a window used once goes once its answer was read (they stayed in memory for the whole run). A window
    whose downloads still run (`busy()`, a report's "Download") stays: it ends them first, at the latest at quit."""
    busy = getattr(dialog, "busy", None)
    if busy is None or not busy():
        dialog.deleteLater()


def menu_under(menu: QMenu, button: QWidget) -> None:
    """A menu under its button, deleted once closed. 41h: the card or page that holds it may go while it is open
    (the menu with it): then nothing is left to delete."""
    menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
    if shiboken6.isValid(menu):
        menu.deleteLater()


def dialog_header(icon: str, title: str, subtitle: str = "", name: str = "dialog_title") -> QHBoxLayout:
    """The top of a window in the app's look (G5): its icon in a tinted square, a title, and a quieter
    line under it (instead of one block of text)."""
    row = QHBoxLayout()
    row.setSpacing(theme.size("space-md"))
    badge = QLabel()
    badge.setProperty("role", "icon_square")
    size = theme.size("icon-size")
    badge.setPixmap(theme.icon(icon, "accent-strong").pixmap(size, size))
    row.addWidget(badge, alignment=Qt.AlignmentFlag.AlignTop)
    words = QVBoxLayout()
    words.setSpacing(theme.size("space-xs"))
    heading = QLabel(title)
    heading.setObjectName(name)
    heading.setWordWrap(True)
    heading.setProperty("role", "card_title")
    words.addWidget(heading)
    if subtitle:
        more = QLabel(subtitle)
        more.setWordWrap(True)
        more.setProperty("role", "muted")
        words.addWidget(more)
    words.addStretch()   # a taller row keeps the title and its line together at the top
    row.addLayout(words, stretch=1)
    return row


def _answered(dialog: QDialog, answer: list, key: str) -> None:
    answer[0] = key
    dialog.accept()


# The dots already drawn, by (colour number, colour): drawn once, used by every row.
_dots: dict[tuple[int, str], QIcon] = {}


def subject_dot(subject_color: int) -> QIcon:
    """A small round dot in the subject's colour, for table cells and lists."""
    color = theme.current().subject_color(subject_color)
    key = (subject_color % 10, color.name())
    if key not in _dots:
        _dots[key] = _draw_dot(color)
    return _dots[key]


def _draw_dot(color: QColor) -> QIcon:
    pixels = 32
    pixmap = QPixmap(pixels, pixels)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawEllipse(6, 6, pixels - 12, pixels - 12)
    painter.end()
    return QIcon(pixmap)


def draw_chosen_bar(button: QWidget) -> None:
    """The coloured bar of the chosen item of a list (part D1): a short rounded bar on the side
    where reading starts (left; right in Arabic). Called at the end of the item's paintEvent.
    QSS cannot draw it, so it is painted here, with sizes and colour from theme.qss."""
    current = theme.current()
    width = current.size("chosen-bar-width")
    inset = current.size("chosen-bar-inset")
    height = max(width, button.height() - 2 * current.size("chosen-bar-margin"))
    right_to_left = button.layoutDirection() == Qt.LayoutDirection.RightToLeft
    left = button.width() - inset - width if right_to_left else inset
    painter = QPainter(button)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(current.color("accent"))
    painter.drawRoundedRect(QRectF(left, (button.height() - height) / 2, width, height), width / 2, width / 2)
    painter.end()


class NavButton(QPushButton):
    """One page of the sidebar: a button that stays chosen, with the coloured bar while it is."""

    def __init__(self, text: str, parent=None):
        super().__init__(text, parent)
        self.setProperty("role", "nav")
        self.setCheckable(True)
        hand(self)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)  # the button itself, from theme.qss
        if self.isChecked():
            draw_chosen_bar(self)


class Sidebar(QFrame):
    """The navigation on the side: one button (icon + label) per page, and an extra card at the
    bottom. Its top part stays empty: Windows draws the app's icon and title there."""

    page_selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("role", "sidebar")
        # Arabic: the sidebar is on the right side (theme.qss puts its line on the other side).
        right = self.layoutDirection() == Qt.LayoutDirection.RightToLeft
        self.setProperty("side", "right" if right else "left")
        self.buttons: dict[str, QPushButton] = {}
        self.top_items = 0
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        layout = QVBoxLayout(self)
        space = theme.size("space-md")
        layout.setContentsMargins(space, theme.size("titlebar-height") + space, space, space)
        layout.setSpacing(theme.size("space-xs"))
        layout.addStretch()

    def add_item(self, key: str, text: str, icon_name: str, bottom: bool = False) -> QPushButton:
        """An item; `bottom=True`: at the very end, under the card at the bottom (Settings)."""
        # "&&": a button shows "&" only when it is written twice (one "&" marks a keyboard
        # shortcut: "Deadlines & Exams" showed "Deadlines _Exams").
        button = NavButton(text.replace("&", "&&"))
        size = theme.size("icon-size")
        button.setIconSize(QSize(size, size))
        # The selected item's icon is orange, like its text.
        theme.set_icon(button, icon_name, checked_color="accent-strong")
        button.clicked.connect(self._clicked)
        self.group.addButton(button)
        self.buttons[key] = button
        if bottom:
            self.layout().addWidget(button)
        else:
            self.layout().insertWidget(self.top_items, button)  # after the other items
            self.top_items += 1
        return button

    @staticmethod
    def _end_row(button: QPushButton) -> QHBoxLayout:
        """A row inside an item, made once: empty room, then its dot and its count (first in Arabic: Qt mirrors
        it)."""
        row = button.layout()
        if row is None:
            row = QHBoxLayout(button)
            row.setContentsMargins(theme.size("space-md"), 0, theme.size("space-md"), 0)
            row.setSpacing(theme.size("space-sm"))
            row.addStretch()
        return row

    def set_count(self, key: str, count: int) -> None:
        """A small count at the end of an item (the questions to review today, Stage 9b); 0 hides it."""
        button = self.buttons[key]
        badge = button.findChild(QLabel, "count")
        if badge is None:
            badge = QLabel()
            badge.setObjectName("count")
            badge.setProperty("role", "nav_count")
            # Clicks go through the count to the button.
            badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            # In the middle of the button's height, never stretched to all of it (it was a tall block).
            self._end_row(button).addWidget(badge, alignment=Qt.AlignmentFlag.AlignVCenter)
        badge.setText(str(count) if count < 100 else "99+")
        badge.setVisible(count > 0)

    def set_alert(self, key: str, why: str = "") -> None:
        """K26: a small warning dot at the end of an item (Claude stopped), and why under the mouse; "" hides it."""
        button = self.buttons[key]
        dot = button.findChild(QLabel, "alert")
        if dot is None:
            dot = QLabel()
            dot.setObjectName("alert")
            dot.setProperty("role", "nav_alert")
            dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self._end_row(button).insertWidget(1, dot, alignment=Qt.AlignmentFlag.AlignVCenter)   # before the count
        dot.setVisible(bool(why))
        button.setToolTip(why)

    def set_top(self, widget: QWidget) -> None:
        """M4: above the items (the search box)."""
        self.layout().insertWidget(0, widget)
        self.top_items += 1

    def set_bottom(self, widget: QWidget) -> None:
        """The card at the bottom of the sidebar (the AI usage)."""
        self.layout().addWidget(widget)

    def select(self, key: str) -> None:
        self.buttons[key].setChecked(True)

    def selected(self) -> str:
        return next((key for key, button in self.buttons.items() if button.isChecked()), "")

    def _clicked(self) -> None:
        self.page_selected.emit(self.selected())


class RowDelegate(QStyledItemDelegate):
    """Draws a table cell like Qt does, but as "under the mouse" when the mouse is anywhere on its
    ROW (Qt alone only knows the one cell under the mouse). The row comes from RowHover. A row is one
    unit: no single cell gets Qt's focus frame (it looked like a cell you could edit; G1)."""

    def initStyleOption(self, option, index) -> None:
        # Qt calls this before it draws a cell: `option` says how to draw it.
        super().initStyleOption(option, index)
        option.state &= ~QStyle.StateFlag.State_HasFocus
        row = option.widget.property("hover_row") if option.widget is not None else None
        if row is not None and index.row() == row:
            option.state |= QStyle.StateFlag.State_MouseOver
        else:
            option.state &= ~QStyle.StateFlag.State_MouseOver


class RowHover(QObject):
    """Makes the row under the mouse of a table answer the mouse (part D1): it follows the mouse
    over the table, keeps the row's number in the table's "hover_row" property, and RowDelegate
    draws the cells of that row with the theme's ":hover" look. Use: RowHover(my_table)."""

    def __init__(self, table):
        super().__init__(table)
        self.table = table
        table.setProperty("hover_row", -1)
        # theme.qss gives the look only to the tables that have this.
        table.setProperty("hover_rows", "true")
        table.setItemDelegate(RowDelegate(table))
        # Mouse moves are only told to a widget that asks for them.
        table.viewport().setMouseTracking(True)
        # "Event filter": this object sees the events of the table's inner area first (below).
        table.viewport().installEventFilter(self)
        table.verticalScrollBar().valueChanged.connect(self._scrolled)

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if kind == QEvent.Type.MouseMove:
            self.set_row(self.table.rowAt(event.position().toPoint().y()))
        elif kind in (QEvent.Type.Leave, QEvent.Type.Hide):
            self.set_row(-1)
        return False  # the table still gets the event

    def set_row(self, row: int) -> None:
        """The row under the mouse now (-1: none)."""
        if row != self.table.property("hover_row"):
            self.table.setProperty("hover_row", row)
            self.table.viewport().update()

    def _scrolled(self) -> None:
        # The rows moved under a mouse that did not move.
        viewport = self.table.viewport()
        if viewport.underMouse():
            self.set_row(self.table.rowAt(viewport.mapFromGlobal(QCursor.pos()).y()))


class TwoLineDelegate(RowDelegate):
    """Draws a "French title\\ntranslation" cell: the title in normal text, the translation
    under it, smaller and lighter (point 7 of the plan)."""

    def paint(self, painter: QPainter, option, index) -> None:
        text = index.data() or ""
        # Names without a translation are drawn here too, so all names line up.
        title, _, translation = text.partition("\n")
        self.initStyleOption(option, index)
        option.text = ""
        style = option.widget.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter, option.widget)
        area = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, option.widget)
        # Left in English and French, right in Arabic, like the other cells of the row.
        align = QStyle.visualAlignment(option.direction, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        small = option.font
        small.setPointSizeF(max(1.0, small.pointSizeF() - 1))
        title_metrics, small_metrics = QFontMetrics(option.font), QFontMetrics(small)
        # A name too long for the column ends with "…".
        title = title_metrics.elidedText(title, Qt.TextElideMode.ElideRight, area.width())
        translation = small_metrics.elidedText(translation, Qt.TextElideMode.ElideRight, area.width())
        title_height = title_metrics.height()
        painter.save()
        painter.setFont(option.font)
        painter.setPen(theme.color("text"))
        if not translation:
            painter.drawText(area, align, title)
            painter.restore()
            return
        top = area.center().y() - (title_height + small_metrics.height()) // 2
        painter.drawText(QRect(area.left(), top, area.width(), title_height), align, title)
        painter.setFont(small)
        painter.setPen(theme.color("text-muted"))
        painter.drawText(QRect(area.left(), top + title_height, area.width(), small_metrics.height()), align, translation)
        painter.restore()


def badge_layout(cell: QRect, text_width: int, height: int, rtl: bool) -> tuple[QRect, QRect, QRect]:
    """Where a badge goes in a table cell: (the pill, its icon, its word). In Arabic (right to
    left) the pill sits on the right side of the cell, with its icon on its right side."""
    current = theme.current()
    gap, padding, icon_size = current.size("space-xs"), current.size("space-sm"), current.size("icon-size-small")
    width = padding + icon_size + gap + text_width + padding
    top = cell.center().y() - height // 2 + 1
    left = cell.right() - gap - width + 1 if rtl else cell.left() + gap
    pill = QRect(left, top, width, height)
    icon_top = pill.center().y() - icon_size // 2 + 1
    if rtl:
        icon = QRect(pill.right() - padding - icon_size + 1, icon_top, icon_size, icon_size)
        text = pill.adjusted(padding, 0, -(padding + icon_size + gap), 0)
    else:
        icon = QRect(pill.left() + padding, icon_top, icon_size, icon_size)
        text = pill.adjusted(padding + icon_size + gap, 0, -padding, 0)
    return pill, icon, text


class BadgeDelegate(RowDelegate):
    """Draws a table cell as a status badge: a small pill with an icon and a word, in the
    badge colours of the theme (never a subject colour). The cell keeps its normal text,
    and its state key (new, done...) in BADGE_ROLE."""

    def paint(self, painter: QPainter, option, index) -> None:
        key = index.data(BADGE_ROLE)
        if not key:
            super().paint(painter, option, index)
            return
        # The selection background first, like the other cells.
        self.initStyleOption(option, index)
        option.text = ""
        option.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter, option.widget)

        current = theme.current()
        text = index.data() or ""
        font = option.font
        font.setPointSizeF(max(1.0, font.pointSizeF() - 1))
        metrics = QFontMetrics(font)
        height = metrics.height() + current.size("space-xs")
        rtl = option.direction == Qt.LayoutDirection.RightToLeft
        pill, icon_rect, text_rect = badge_layout(option.rect, metrics.horizontalAdvance(text), height, rtl)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(current.color(f"badge-{key}-bg"))
        painter.drawRoundedRect(QRectF(pill), height / 2, height / 2)
        icon_name = BADGE_ICONS.get(key)
        if icon_name:
            current.icon(icon_name, f"badge-{key}-fg").paint(painter, icon_rect)
        painter.setFont(font)
        painter.setPen(current.color(f"badge-{key}-fg"))
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    def sizeHint(self, option, index) -> QSize:
        hint = super().sizeHint(option, index)
        if index.data(BADGE_ROLE):
            current = theme.current()
            extra = current.size("icon-size-small") + 3 * current.size("space-sm")
            return QSize(hint.width() + extra, max(hint.height(), QFontMetrics(option.font).height() + current.size("space-md")))
        return hint
