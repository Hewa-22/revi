"""
The two-pane pages of the study view (Stage 8, mockup C, chosen on 2026-11-09): a lecture's page (its
sections on one side, the chosen section beside them), and exam mode's header; a subject's page was one
until N1 (stage 7: cards, subject_page.py). The parts they share are here:

  TwoPanePage   the page: a back link, the header and the two panes
  Hero          the header in the subject's colour: a ring, the title, facts, the main button (part D2)
  HeroAction    that main button: an icon and its title ("Continue reading")
  PaneList      the list on one side: one item is chosen at a time
  FlowLayout    widgets side by side that go on to the next line when there is no room (chips, buttons)
  chip()        a small tag: a keyword, "In progress"
  empty_state() an empty place that says what to do (part D2)
"""
import html
from functools import partial

import shiboken6
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPainter, QPainterPath
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app import i18n
from app.ui.theme import theme
from app.ui.widgets import (FlowLayout, VerticalScroll, clear_layout, draw_chosen_bar, hand, help_button, hold_scroll,
                            push_button, restyle, side_margins)


def label(text: str, role: str = "", wrap: bool = True) -> QLabel:
    """A text of a two-pane page. In Arabic it sits on the right side like the rest of the
    interface, also when it is French or English: Qt places a text by its own direction, so a
    French title was on the left, far from its Arabic neighbours."""
    widget = QLabel(text)
    if role:
        widget.setProperty("role", role)
    widget.setWordWrap(wrap)
    if i18n.is_rtl():
        # "Absolute": exactly right (Qt would turn "right" into left for a left-to-right text).
        widget.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute
                            | Qt.AlignmentFlag.AlignVCenter)
    return widget


def chip(text: str, tone: str = "") -> QLabel:
    """A small tag (a keyword, "Study pack ready"). `tone="accent"`: in the app's orange."""
    tag = QLabel(text)
    tag.setProperty("role", "chip")
    if tone:
        tag.setProperty("tone", tone)
    # Never taller than its text (in a tall row, it was stretched into a big box).
    tag.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
    return tag


def muted(text: str, role: str = "muted") -> QLabel:
    """A quieter text that wraps (role "muted", or "small" for a smaller one)."""
    return label(text, role)


def empty_state(icon_name: str, title: str, text: str = "", button: QPushButton | None = None) -> QFrame:
    """An empty place that says what to do (part D2): a round icon, a title, a line of help and,
    when there is something to click, its button."""
    box = QFrame()
    box.setProperty("role", "empty")
    layout = QVBoxLayout(box)
    space = theme.size("space-xl")
    layout.setContentsMargins(space, space, space, space)
    layout.setSpacing(theme.size("space-sm"))
    icon = QLabel()
    icon.setProperty("role", "empty_icon")
    icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
    size = theme.size("icon-size")
    icon.setPixmap(theme.icon(icon_name, "accent-strong").pixmap(QSize(size, size), icon.devicePixelRatioF()))
    layout.addWidget(icon, alignment=Qt.AlignmentFlag.AlignHCenter)
    for words, role in ((title, "strong"), (text, "muted")):
        if words:
            line = label(words, role)
            line.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(line)
    if button is not None:
        layout.addSpacing(theme.size("space-xs"))
        layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignHCenter)
    return box


def hint_row(text: str, button: QPushButton | None = None) -> QFrame:
    """A line of help above a list, with the button of what to do about it (part D2)."""
    box = QFrame()
    box.setProperty("role", "hint")
    row = QHBoxLayout(box)
    row.setContentsMargins(theme.size("space-lg"), theme.size("space-sm"), theme.size("space-sm"),
                           theme.size("space-sm"))
    row.setSpacing(theme.size("space-md"))
    row.addWidget(label(text), stretch=1)
    if button is not None:
        row.addWidget(button)
    return box


class Hero(QFrame):
    """The header of a two-pane page, in the subject's colour (part D2). From its start to its
    end: `lead` (a ring), the title with a line of facts and a line of small buttons (`tags`),
    and `side` (the page's main button). The background is painted here: QSS cannot take a
    colour that depends on the subject."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("role", "hero")
        self.subject_color: int | None = None
        self.heading = label("", "hero_title")
        self.meta_label = label("", "hero_meta")
        self.lead = QHBoxLayout()
        self.tags = FlowLayout(spacing=theme.size("space-sm"))
        self.side = QVBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(theme.size("space-xs"))
        titles.addStretch()
        titles.addWidget(self.heading)
        titles.addWidget(self.meta_label)
        titles.addLayout(self.tags)
        titles.addStretch()
        row = QHBoxLayout(self)
        space = theme.size("space-xl")
        row.setContentsMargins(space, theme.size("space-lg"), space, theme.size("space-lg"))
        row.setSpacing(theme.size("space-lg"))
        row.addLayout(self.lead)
        row.addLayout(titles, stretch=1)
        row.addLayout(self.side)
        theme.current().changed.connect(self.update)

    def set_subject(self, subject_color: int | None) -> None:
        self.subject_color = subject_color
        self.update()

    def set_lead(self, widget: QWidget | None) -> None:
        """The ring at the start of the header (None: nothing)."""
        clear_layout(self.lead)
        if widget is not None:
            self.lead.addWidget(widget, alignment=Qt.AlignmentFlag.AlignVCenter)

    def set_side(self, widget: QWidget | None) -> None:
        """The main button at the end of the header (None: nothing)."""
        clear_layout(self.side)
        if widget is not None:
            self.side.addWidget(widget, alignment=Qt.AlignmentFlag.AlignVCenter)

    def set_tags(self, widgets: list) -> None:
        """The small buttons and tags under the facts."""
        clear_layout(self.tags)
        for widget in widgets:
            self.tags.addWidget(widget)

    def paintEvent(self, _event) -> None:
        current = theme.current()
        radius = current.size("radius-card")
        banded = self.subject_color is not None  # before a page is shown: a plain card
        fill = current.band_color(self.subject_color) if banded else current.color("surface")
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(self.rect()), radius, radius)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawPath(shape)
        if banded:
            # Two soft circles at its end, cut at the header's edge: a little depth.
            glow = current.color("on-band")
            glow.setAlphaF(current.fraction("band-glow"))
            painter.setClipPath(shape)
            painter.setBrush(glow)
            height = self.height()
            at_left = self.layoutDirection() == Qt.LayoutDirection.RightToLeft
            for along, down, size in ((0.35, -0.15, 0.95), (1.75, 1.1, 0.7)):
                x = along * height if at_left else self.width() - along * height
                painter.drawEllipse(QPointF(x, down * height), size * height, size * height)
        painter.end()


class HeroAction(QPushButton):
    """The main button of a header (part D2): an icon and a title ("Continue reading")."""

    def __init__(self, icon_name: str, title: str = "", parent=None):
        super().__init__(parent)
        hand(self)
        self.setProperty("role", "hero_action")
        icon = QLabel()
        size = theme.size("icon-size")
        icon.setPixmap(theme.icon(icon_name, "band-ink").pixmap(QSize(size, size), self.devicePixelRatioF()))
        self.title_label = QLabel(title)
        self.title_label.setProperty("role", "action_title")
        top = QHBoxLayout()
        top.setSpacing(theme.size("space-sm"))
        top.addWidget(icon)
        top.addWidget(self.title_label)
        top.addStretch()
        box = QVBoxLayout(self)
        box.setContentsMargins(theme.size("space-lg"), theme.size("space-md"), theme.size("space-lg"),
                               theme.size("space-md"))
        box.setSpacing(2)
        box.addLayout(top)
        for part in self.findChildren(QLabel):
            # Clicks go through the texts to the button.
            part.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def text(self) -> str:
        return self.title_label.text()

    def setText(self, text: str) -> None:
        # Never Qt's own text: it would be drawn over the labels.
        self.title_label.setText(text)
        self.updateGeometry()

    def sizeHint(self) -> QSize:
        return self.layout().sizeHint()

    def minimumSizeHint(self) -> QSize:
        return self.layout().minimumSize()


class PaneItem(QPushButton):
    """One item of a pane list: its text (on several lines if needed) and a small text on the
    other side (a count, minutes). A button, so Tab, Space and the arrows work with it. The
    chosen item has a coloured bar on the side where reading starts (part D1).
    `lead` (part D2): a small widget before the text, for example the circle of a section."""

    def __init__(self, text: str, side: str = "", parent=None, lead: QWidget | None = None):
        super().__init__(parent)
        self.setProperty("role", "pane_item")
        self.setCheckable(True)
        hand(self)
        # Its height follows its text (a long section title takes two lines).
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.text_label = label(text, "pane_text")
        self.side_label = QLabel(side, self)   # R9: made visible with no parent, it was a window of its own
        self.side_label.setProperty("role", "pane_side")
        self.side_label.setVisible(bool(side))
        row = QHBoxLayout(self)
        row.setContentsMargins(theme.size("space-md"), theme.size("space-sm"), theme.size("space-md"),
                               theme.size("space-sm"))
        row.setSpacing(theme.size("space-sm"))
        for part in (self.text_label, self.side_label):
            # Clicks go through the texts to the button.
            part.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        if lead is not None:
            row.addWidget(lead, alignment=Qt.AlignmentFlag.AlignTop)
        row.addWidget(self.text_label, stretch=1)
        row.addWidget(self.side_label, alignment=Qt.AlignmentFlag.AlignTop)
        self.toggled.connect(self._show_chosen)

    def sizeHint(self) -> QSize:
        return self.layout().sizeHint()

    def minimumSizeHint(self) -> QSize:
        return self.layout().minimumSize()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)  # the item itself, from theme.qss
        if self.isChecked():
            draw_chosen_bar(self)

    def _show_chosen(self, chosen: bool) -> None:
        """The chosen item's texts are orange (theme.qss reads the "chosen" property)."""
        for part in (self.text_label, self.side_label):
            restyle(part, "chosen", "true" if chosen else "false")


class PaneList(QScrollArea):
    """The list on one side of a two-pane page. One item is chosen at a time, and the page shows
    it in its other pane. Up and Down choose the item above or below (the items are one group)."""

    chosen = Signal(str)  # you chose an item: its key

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("role", "pane_list")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        self.rows = QVBoxLayout(holder)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(2)
        self.rows.addStretch()
        self.setWidget(holder)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.items: dict[str, PaneItem] = {}

    def clear(self) -> None:
        for button in self.group.buttons():
            self.group.removeButton(button)
        clear_layout(self.rows)
        self.rows.addStretch()
        self.items = {}

    def add_title(self, text: str) -> None:
        """A small title above some items ("Weeks")."""
        self.rows.insertWidget(self.rows.count() - 1, label(text, "pane_title", wrap=False))

    def add_item(self, key: str, text: str, side: str = "", lead: QWidget | None = None) -> PaneItem:
        item = PaneItem(text, side, lead=lead)
        item.setObjectName(f"pane:{key}")
        item.clicked.connect(partial(self.chosen.emit, key))
        self.group.addButton(item)
        self.items[key] = item
        self.rows.insertWidget(self.rows.count() - 1, item)
        return item

    def choose(self, key: str, scroll: bool = True) -> None:
        """Mark this item as the chosen one (the page shows it itself), and scroll to it; a key that is
        not in the list changes nothing. `scroll=False`: the list stays where you scrolled it (it was only
        built again)."""
        item = self.items.get(key)
        if item is None:
            return
        item.setChecked(True)
        if scroll:
            # After the list has its final size (it may just have been rebuilt).
            QTimer.singleShot(0, partial(self._scroll_to, item))

    def current(self) -> str:
        return next((key for key, item in self.items.items() if item.isChecked()), "")

    def _scroll_to(self, item: PaneItem) -> None:
        if shiboken6.isValid(item) and shiboken6.isValid(self):
            self.ensureWidgetVisible(item, 0, theme.size("space-xl"))


class TwoPanePage(QWidget):
    """A page with two panes. At the top: a back link with the page's "?", then the header in the
    subject's colour (`self.hero`: a ring, the title, a line of facts, the main button) and a line
    for a problem. Below: a PaneList (`self.list`) and, beside it, the details of the chosen item
    (`self.detail`, a layout in a scrolling area). In Arabic, Qt mirrors it all (the list is on the
    right)."""

    def set_help(self, text: str) -> None:
        """M2: the "?" of the page."""
        self.help.setToolTip(f"<p>{html.escape(text, quote=False)}</p>")
        self.help.setVisible(bool(text))

    def __init__(self, parent=None):
        super().__init__(parent)
        # The back link ("← Subjects"): a quiet text button above the header.
        self.back_button = push_button(role="crumb")
        self.crumb_label = QLabel()
        self.crumb_label.setProperty("role", "eyebrow")
        crumbs = QHBoxLayout()
        crumbs.setSpacing(theme.size("space-sm"))
        crumbs.addWidget(self.back_button)
        crumbs.addWidget(self.crumb_label)
        crumbs.addStretch()
        self.help = help_button("", "page_help")   # M2: the page says what it is for (set_help)
        self.help.hide()
        crumbs.addWidget(self.help)
        self.hero = Hero()
        self.heading = self.hero.heading
        self.meta_label = self.hero.meta_label
        self.problem_label = label("", "error")
        self.problem_label.hide()
        header = QVBoxLayout()
        side_margins(header)
        header.setSpacing(theme.size("space-md"))
        header.addLayout(crumbs)
        header.addWidget(self.hero)
        header.addWidget(self.problem_label)

        # The two panes. The details scroll on their own: the list stays where it is.
        self.list = PaneList()
        holder = QWidget()
        self.detail = QVBoxLayout(holder)
        self.detail.setContentsMargins(0, 0, 0, 0)
        self.detail.setSpacing(theme.size("space-sm"))
        self.detail_scroll = VerticalScroll(holder)
        body = QHBoxLayout()
        side_margins(body, bottom=theme.size("space-xl"))
        body.setSpacing(theme.size("space-xl"))
        body.addWidget(self.list)
        body.addWidget(self.detail_scroll, stretch=1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.size("space-md"), 0, 0)
        layout.setSpacing(theme.size("space-lg"))
        layout.addLayout(header)
        layout.addLayout(body, stretch=1)

    def show_problem(self, text: str) -> None:
        self.problem_label.setText(text)
        self.problem_label.setVisible(bool(text))

    def clear_detail(self, keep: bool = False) -> None:
        """Empty the right side before it is filled again: another item starts at the top; K11: the
        same item built again (after a click in it) keeps where you were scrolled."""
        hold_scroll(self.detail_scroll, keep)
        clear_layout(self.detail)
        if not keep:
            self.detail_scroll.verticalScrollBar().setValue(0)
