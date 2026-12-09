"""
N4 (stage 6): your dates on a month, each on its day, in a grid of our own (Qt's QCalendarWidget cannot hold titles).
  - Monday first in every language (the user's answer), right to left in Arabic (Qt mirrors the grid by itself)
  - "‹ November 2026 ›" and "Today" to move, also back to past months; today marked
  - the public holidays and your vacations shaded, their name under the mouse (the plan's own calendar)
  - each date a small tag in its subject's colour, its title cut with "…" (all of it under the mouse): a strong red
    when it is late, green with ✓ when you ticked it (H4; a subject may be red or green itself), a dotted line while it
    is to check; a day with more than fits says "+2"
  - a click on a day: `day_clicked` (Deadlines & Exams shows that day's dates under the month; Today opens them there)
It shows what it is given (`set_dates`): it reads no database.
"""
from datetime import date, timedelta
from functools import partial

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import (QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout,
                               QWidget)

from app import dates_store, i18n
from app.i18n import t
from app.ui.date_rows import kind_name, local_date
from app.ui.theme import theme
from app.ui.two_panes import label, muted
from app.ui.widgets import hand, icon_button, isolated, push_button, small_button

MONDAY = date(2026, 11, 23)   # any Monday: the names of the week's days


def month_start(day: date) -> date:
    return day.replace(day=1)


def add_months(first: date, count: int) -> date:
    """The first day of the month `count` months after (or before) the month of `first`."""
    number = first.year * 12 + first.month - 1 + count
    return date(number // 12, number % 12 + 1, 1)


def grid_days(first: date) -> list[date]:
    """The days the grid shows for the month of `first`: whole weeks, Monday first."""
    start = first - timedelta(days=first.weekday())
    last = add_months(first, 1) - timedelta(days=1)
    end = last + timedelta(days=6 - last.weekday())
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]


def tag_state(item: dates_store.Item, today: date) -> str:
    """A tag's colour: "done" (ticked, green), "late" (work not handed in, red), "removed" (P20: it left the
    Cyberlearn calendar, grey), else "" (its subject's colour)."""
    if item.removed:
        return "removed"
    state, _days = dates_store.status(item, today)
    return state if state in ("done", "late") else ""


def tag_tip(item: dates_store.Item, today: date) -> str:
    """All of a date under the mouse: its title, its kind and subject, its day and time, and its state."""
    when = local_date(date.fromisoformat(item.due_date), "dddd d MMMM")
    state = {"done": t("state_done"), "late": t("state_late"), "removed": t("state_removed_cyberlearn")}.get(
        tag_state(item, today), "")
    return i18n.lines(item.title, i18n.facts(kind_name(item.kind), item.subject),
                      i18n.facts(when, item.due_time), i18n.facts(state, t("state_to_check") if item.to_check else ""))


def day_order(item: dates_store.Item) -> tuple:
    """A day's dates: the ones still to do first, then by time."""
    return item.done, item.due_time or "99:99", item.subject.lower(), item.title.lower()


def _keep_room(widget: QWidget) -> None:
    """Hidden, but its room kept: every day of the grid is as tall, with or without its tags."""
    policy = widget.sizePolicy()
    policy.setRetainSizeWhenHidden(True)
    widget.setSizePolicy(policy)
    widget.setVisible(False)


class DateTag(QLabel):
    """One date on its day: its title on a tint of its subject's colour (painted here: a QSS rule cannot know the
    subject's colour), shortened with "…" to the room it gets. Its text is the QLabel's only for its height."""

    def __init__(self, item: dates_store.Item | None, today: date, parent=None):
        super().__init__(item.title if item is not None else " ", parent)
        self.item = item
        self.state = tag_state(item, today) if item is not None else ""
        self.setProperty("role", "month_tag")
        if item is not None:
            self.setObjectName(f"month_tag:{item.key}")
            self.setToolTip(tag_tip(item, today))
        # O24: the grid never makes a page wider; the tag is shortened instead.
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(1)

    def paintEvent(self, _event) -> None:
        if self.item is None:
            return
        current = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = current.size("radius-small") / 2
        # A subject may be red or green itself: a late date is a strong red, a ticked one says ✓.
        text = current.color("text")
        if self.state == "done":
            fill, line, text = current.color("date-done-bg"), current.color("date-done-line"), current.color(
                "text-muted")
        elif self.state == "late":
            fill, text = current.color("error"), current.color("surface")
            line = fill
        elif self.state == "removed":
            fill, line, text = current.color("surface-sunken"), current.color("border"), current.color("text-muted")
        else:
            fill = theme.mix(current.color("surface"), current.subject_color(self.item.color),
                             current.fraction("month-tag-tint"))
            line = fill
        painter.setBrush(fill)
        pen = QPen(current.color("text-muted") if self.item.to_check else line)
        if self.item.to_check:
            pen.setStyle(Qt.PenStyle.DotLine)
        painter.setPen(pen)
        painter.drawRoundedRect(box, radius, radius)
        padding = current.size("space-xs")
        room = self.rect().adjusted(padding, 0, -padding, 0)
        title = ("✓ " if self.state == "done" else "") + self.item.title
        shown = self.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, room.width())
        painter.setPen(text)
        painter.setFont(self.font())
        # Arabic interface: a French title keeps its "…" at its own end.
        painter.drawText(room, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeading,
                         isolated(shown) if shown != title else shown)
        painter.end()


class DayCell(QFrame):
    """One day of the grid: its number, its first dates as tags, "+N" for the others. Clickable. It keeps the room of
    `max_tags` tags and of "+N", so every week of the month is as tall."""

    clicked = Signal(object)   # its day

    def __init__(self, day: date, items: list, today: date, max_tags: int, outside: bool, chosen: bool,
                 shade: tuple[str, str] | None, parent=None):
        super().__init__(parent)
        self.day = day
        self.items = items
        self.setObjectName(f"month_day:{day.isoformat()}")
        self.setProperty("role", "month_day")
        self.setProperty("outside", "true" if outside else "false")
        self.setProperty("today", "true" if day == today else "false")
        self.setProperty("chosen", "true" if chosen else "false")
        self.setProperty("shade", "true" if shade else "false")
        hand(self)
        layout = QVBoxLayout(self)
        space = theme.size("space-xs")
        layout.setContentsMargins(space, space, space, space)
        layout.setSpacing(2)
        number = QLabel(str(day.day))
        number.setObjectName("month_number")
        number.setProperty("role", "month_number")
        number.setProperty("today", "true" if day == today else "false")
        number.setProperty("outside", "true" if outside else "false")
        number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(number)
        top.addStretch()
        layout.addLayout(top)
        shown = items[:max_tags]
        for place in range(max_tags):
            tag = DateTag(shown[place] if place < len(shown) else None, today)
            if place >= len(shown):
                _keep_room(tag)
            layout.addWidget(tag)
        more = muted(t("month_more", count=len(items) - len(shown)), "small")
        more.setObjectName("month_more")
        more.setSizePolicy(QSizePolicy.Policy.Ignored, more.sizePolicy().verticalPolicy())
        if len(items) <= len(shown):
            _keep_room(more)
        layout.addWidget(more)
        layout.addStretch()
        tips = [i18n.facts(t(f"day_{shade[0]}"), shade[1]) if shade else "",
                t("month_dates", count=len(items)) if items else ""]
        self.setToolTip(i18n.lines(*tips))
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(1)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.day)
        super().mouseReleaseEvent(event)


class MonthView(QWidget):
    """A month of dates. `max_tags`: how many tags a day shows before "+N" (Today's card: 2)."""

    day_clicked = Signal(object)    # a date
    month_changed = Signal(object)  # the first day of the month shown now

    def __init__(self, max_tags: int = 3, parent=None):
        super().__init__(parent)
        self.max_tags = max_tags
        self.today = date.today()
        self.month = month_start(self.today)
        self.chosen: date | None = None
        self.items: list = []
        self.shade = None   # a function: a day -> (its kind, its name) or None
        self._shown = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.size("space-sm"))
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-sm"))
        rtl = i18n.is_rtl()
        self.before = icon_button("", "chevron-right" if rtl else "chevron-left")
        self.before.setObjectName("month_before")
        self.before.setToolTip(t("month_before"))
        self.before.clicked.connect(partial(self.go, -1))
        self.after = icon_button("", "chevron-left" if rtl else "chevron-right")
        self.after.setObjectName("month_after")
        self.after.setToolTip(t("month_after"))
        self.after.clicked.connect(partial(self.go, 1))
        self.title = label("", "strong", wrap=False)
        self.title.setObjectName("month_title")
        self.back = small_button(t("month_today"))
        self.back.setObjectName("month_today")
        self.back.clicked.connect(partial(self.go, 0))
        for widget in (self.before, self.title, self.after):
            row.addWidget(widget)
        row.addStretch()
        row.addWidget(self.back)
        layout.addLayout(row)
        self.grid = QGridLayout()
        self.grid.setSpacing(theme.size("space-xs"))
        for column in range(7):
            self.grid.setColumnStretch(column, 1)
            name = label(local_date(MONDAY + timedelta(days=column), "ddd").rstrip("."), "small", wrap=False)
            name.setObjectName("month_weekday")
            name.setAlignment(Qt.AlignmentFlag.AlignCenter)
            name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            name.setMinimumWidth(1)
            self.grid.addWidget(name, 0, column)
        layout.addLayout(self.grid)
        layout.addStretch()   # more height than it needs: the weeks keep theirs, all alike
        self.cells: list[DayCell] = []

    def set_dates(self, items: list, today: date, shade=None, month: date | None = None,
                  chosen: date | None = None) -> None:
        """The dates to show (dates_store items), today, the shading of a day (a function), the month to show (None
        keeps the month shown) and the day chosen (None: none)."""
        self.items = [item for item in items if item.due_date]
        self.today = today
        self.shade = shade
        if month is not None:
            self.month = month_start(month)
        self.chosen = chosen
        self._build()

    def go(self, months: int) -> None:
        """Another month: +1 the next one, -1 the one before, 0 today's month. A chosen day stays only in its month."""
        self.month = month_start(self.today) if months == 0 else add_months(self.month, months)
        if self.chosen is not None and month_start(self.chosen) != self.month:
            self.chosen = None
        self._build()
        self.month_changed.emit(self.month)

    def cell(self, day: date) -> "DayCell | None":
        return next((cell for cell in self.cells if cell.day == day), None)

    def _build(self) -> None:
        """Build the grid again, when what it shows changed."""
        days = grid_days(self.month)
        shades = [self.shade(day) if self.shade is not None and day.month == self.month.month else None
                  for day in days]
        shown = (theme.current().mode, i18n.LANGUAGE, self.month, self.today, self.chosen, tuple(shades), tuple(
            (item.key, item.title, item.due_date, item.due_time, item.done, item.to_check, item.removed, item.color,
             item.kind, item.subject) for item in self.items))
        if shown == self._shown:
            return
        self._shown = shown
        self.title.setText(local_date(self.month, "MMMM yyyy"))
        self.back.setVisible(self.month != month_start(self.today))
        for cell in self.cells:
            self.grid.removeWidget(cell)
            cell.hide()
            cell.deleteLater()
        self.cells = []
        by_day: dict[str, list] = {}
        for item in self.items:
            by_day.setdefault(item.due_date, []).append(item)
        for number, (day, shade) in enumerate(zip(days, shades)):
            outside = day.month != self.month.month
            # Another month's days show only their number: their dates are on their own month.
            items = [] if outside else sorted(by_day.get(day.isoformat(), []), key=day_order)
            cell = DayCell(day, items, self.today, self.max_tags, outside, day == self.chosen, shade)
            cell.clicked.connect(self._clicked)
            self.grid.addWidget(cell, 1 + number // 7, number % 7)
            self.cells.append(cell)

    def _clicked(self, day: date) -> None:
        self.day_clicked.emit(day)


VIEWS = ("list", "month")


def view_of(value) -> str:
    """config.json's "dates_view" value: "list" or "month" (anything else: "list")."""
    return value if value in VIEWS else "list"


class ViewSwitch(QWidget):
    """N4: "List | Month", two small segments side by side; `chosen` sends "list" or "month" after a click."""

    chosen = Signal(str)

    def __init__(self, current: str, name: str, parent=None):
        super().__init__(parent)
        self.group = QButtonGroup(self)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(theme.size("space-xs"))
        for number, key in enumerate(VIEWS):
            button = push_button(t(f"dates_view_{key}"), "segment")
            button.setObjectName(f"{name}:{key}")
            button.setCheckable(True)
            button.setChecked(key == view_of(current))
            self.group.addButton(button, number)
            row.addWidget(button)
        self.group.idClicked.connect(self._clicked)

    def set_view(self, key: str) -> None:
        self.group.button(VIEWS.index(view_of(key))).setChecked(True)

    def _clicked(self, number: int) -> None:
        self.chosen.emit(VIEWS[number])


def shading(calendar):
    """N4: a day's shade on the month from the plan's calendar (`planner.Calendar`): a public holiday, a vacation (rest
    or study) or a day off, with its name; None for a normal day."""

    def shade(day: date) -> tuple[str, str] | None:
        found = calendar.day(day)
        return (found.kind, found.name) if found.kind in ("holiday", "rest", "study", "off") else None

    return shade
