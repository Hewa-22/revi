"""
The rows of your dates and activities (Stage 8b), on the Deadlines & Exams page, the Activities
page and a subject's "Dates", drawn like the reference image:
  - a date: a tile with the day and the month, the title (French, then its translation), a line of
    facts, its state ("Late", "Tomorrow", "In 12 days", "Done"), "To check" with a "Looks right"
    button, the Done check (only for work you do: hand-ins, registrations, presentations) and a
    "⋯" menu (Edit, Open where it was found, Delete);
  - an activity: its Done check first (a to-do list), the title, facts, its state and the menu.
The buttons call DatesControl (app/ui/dates_control.py), which saves and refreshes the pages.
"""
from datetime import date, datetime
from functools import partial

from PySide6.QtCore import QDate, QLocale, QSize, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)

from app import dates_store, i18n, planner, study_store
from app.analysis import FRENCH_TERMS
from app.dates_store import Item
from app.i18n import t
from app.ui.theme import theme
from app.ui.two_panes import chip, label, muted
from app.ui.widgets import Card, FlowLayout, hand, push_button

# Arabic-Indic digits -> 0 to 9, like everywhere else in the app.
WESTERN_DIGITS = {0x0660 + number: str(number) for number in range(10)}
# The colour of each state's tag (theme.qss: QLabel[role="chip"][tone=...]); "" = grey.
TONES = {"late": "late", "today": "soon", "tomorrow": "soon", "soon": "", "done": "done"}
# The kinds of dates that get their own word in "Exam in 12 days" (the others: "Next date").
DATE_WORDS = {"examen": "what_exam", "test": "what_test"}


def local_date(day: date, pattern: str) -> str:
    """A date in the interface language ("ddd d MMM" -> "Wed 1 Oct", "mer. 1 oct."), digits 0-9."""
    text = QLocale(i18n.LANGUAGE).toString(QDate(day.year, day.month, day.day), pattern).translate(WESTERN_DIGITS)
    return text[:1].upper() + text[1:]


def long_date(day: date) -> str:
    """'Sunday 8 November' in the interface language (French: 'Dimanche 8 novembre')."""
    return local_date(day, "dddd d MMMM")


def greeting_line(now: datetime) -> str:
    """The small line above a page's title: 'Sunday 8 November · Good evening'."""
    if 5 <= now.hour < 12:
        greeting = t("greeting_morning")
    elif 12 <= now.hour < 18:
        greeting = t("greeting_afternoon")
    else:
        greeting = t("greeting_evening")
    return t("date_greeting", date=long_date(now.date()), greeting=greeting)


def next_date_text(kind: str, due: str, today: date) -> str:
    """A line about the next date (a subject card, the header of a subject page): 'Exam in 12
    days', 'Next date tomorrow'..."""
    if not due:
        return t("next_none")
    what = t(DATE_WORDS.get(kind, "what_date"))
    days = (date.fromisoformat(due) - today).days
    if days <= 0:
        return t("next_today", what=what)
    if days == 1:
        return t("next_tomorrow", what=what)
    return t("next_in_days", what=what, days=days)


def kind_name(kind: str) -> str:
    """The French word for a kind, as everywhere in the app: "Rendu", "Examen", "TP"."""
    word = FRENCH_TERMS.get(kind, kind)
    return word[:1].upper() + word[1:]


def state_tag(item: Item, today: date) -> QLabel | None:
    """The tag of the item's state ("Late", "Tomorrow", "In 12 days", "Done"), or None."""
    state, days = dates_store.status(item, today)
    texts = {"late": t("state_late"), "today": t("state_today"), "tomorrow": t("state_tomorrow"),
             "soon": t("state_in_days", days=days), "done": t("state_done")}
    if state not in texts:
        return None  # an exam that took place, an activity without a date
    return chip(texts[state], TONES[state])


def source_text(item: Item) -> str:
    """Where it comes from: "found in A04", "found in 5 files", "added by you", "corrected by you",
    "from Cyberlearn" (17a)."""
    if item.calendar_id is not None:
        return t("from_cyberlearn")
    if item.yours:
        return t("corrected_by_you") if item.sources else t("added_by_you")
    if len(item.sources) > 1:
        return t("found_in_files", count=len(item.sources))
    if item.sources:
        source = item.sources[0]
        return t("found_in", name=source.name or source.rel_path.rsplit("/", 1)[-1])
    return ""


class DateTile(QFrame):
    """The day and the month in a small square, like the reference image."""

    def __init__(self, due_date: str, parent=None):
        super().__init__(parent)
        self.setProperty("role", "date_tile")
        size = theme.size("tile-size")
        self.setFixedSize(size, size)
        day = date.fromisoformat(due_date)
        number = QLabel(str(day.day))
        number.setProperty("role", "tile_day")
        month = QLabel(local_date(day, "MMM").rstrip("."))
        month.setProperty("role", "tile_month")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.size("space-xs"), 0, theme.size("space-xs"))
        layout.setSpacing(0)
        for part in (number, month):
            part.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(part)


def more_button(item: Item, control) -> QPushButton:
    """The "⋯" button with the item's menu: Edit, Open where it was found, Delete."""
    button = push_button()
    button.setProperty("role", "small")
    button.setObjectName("more")
    button.setToolTip(t("more_actions"))
    theme.set_icon(button, "ellipsis")
    size = theme.size("icon-size")
    button.setIconSize(QSize(size, size))
    menu = QMenu(button)
    menu.addAction(t("menu_edit"), partial(control.edit, item))
    if item.sources:
        menu.addAction(t("menu_open_source"), partial(control.open_source, item))
    menu.addSeparator()
    menu.addAction(t("menu_delete"), partial(control.delete, item))
    button.setMenu(menu)
    return button


def deadline_row(item: Item, today: date, control, show_subject: bool = True, show_translation: bool = True,
                 on_exam=None, on_done=None) -> Card:
    """One date as a row: tile, texts, then its tags and buttons on the other side. `on_exam`: an
    exam or test still to come gets "Revision plan", which calls it with the item (12d). `on_done(item, done)`: the
    Done check (else the control's; R2: the page keeps a date ticked now in its place)."""
    box = _row_card(f"date:{item.key}", item.done)
    row = QHBoxLayout()
    row.setSpacing(theme.size("space-md"))
    row.addWidget(DateTile(item.due_date), alignment=Qt.AlignmentFlag.AlignTop)
    facts = [item.subject if show_subject else "", kind_name(item.kind), item.due_time, source_text(item)]
    row.addLayout(_texts(item, i18n.facts(*facts), show_translation), stretch=1)

    side = QVBoxLayout()
    side.setSpacing(theme.size("space-xs"))
    tags = QHBoxLayout()
    tags.setSpacing(theme.size("space-xs"))
    tags.addStretch()
    tag = state_tag(item, today)
    if tag is not None:
        tags.addWidget(tag)
    if item.to_check:
        tags.addWidget(chip(t("state_to_check"), "check"))
    if item.removed:
        tags.addWidget(chip(t("state_removed_cyberlearn"), "late"))
    side.addLayout(tags)
    buttons = QHBoxLayout()
    buttons.setSpacing(theme.size("space-sm"))
    buttons.addStretch()
    if item.to_check:
        right = push_button(t("looks_right"))
        right.setProperty("role", "small")
        right.setObjectName("looks_right")
        right.clicked.connect(partial(control.confirm, item))
        buttons.addWidget(right)
    if item.tickable:
        done = hand(QCheckBox(t("done_check")))
        done.setObjectName("date_done")
        done.setChecked(item.done)
        done.toggled.connect(partial(on_done or control.set_done, item))
        buttons.addWidget(done)
    if (on_exam is not None and item.kind in planner.EXAM_KINDS and item.due_date > today.isoformat()
            and not item.done):
        plan = push_button(t("revision_plan"))
        plan.setProperty("role", "small")
        plan.setObjectName("revision_plan")
        plan.clicked.connect(partial(on_exam, item))
        buttons.addWidget(plan)
    buttons.addWidget(more_button(item, control))
    side.addLayout(buttons)
    side.addStretch()  # tags and buttons stay at the top of a tall row
    row.addLayout(side)
    box.layout().addLayout(row)
    if item.quote:
        # What the course says, to check the date quickly.
        box.setToolTip(t("course_says", quote=item.quote))
    return box


def compact_date_row(item: Item, today: date, control, show_translation: bool = True, on_done=None,
                     on_exam=None) -> Card:
    """N1: one date in a narrow card (a subject's "Dates"): its Done check first (H4, only for work you do), the
    day's tile, the title with its kind and time, its state and the "⋯" menu; "Looks right" and "Revision plan" go
    under the title when they apply. `on_done(item, done)`: the check (else the control's)."""
    box = _row_card(f"date:{item.key}", item.done)
    # As tall as its texts at the card's width: a narrow card wraps them onto more lines than the row's own size says
    # (with "Maximum" its lines were drawn over each other).
    box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
    row = QHBoxLayout()
    row.setSpacing(theme.size("space-sm"))
    if item.tickable:
        done = hand(QCheckBox())
        done.setObjectName("date_done")
        done.setChecked(item.done)
        done.setToolTip(t("done_check"))
        done.toggled.connect(partial(on_done or control.set_done, item))
        row.addWidget(done, alignment=Qt.AlignmentFlag.AlignTop)
    row.addWidget(DateTile(item.due_date), alignment=Qt.AlignmentFlag.AlignTop)
    texts = _texts(item, i18n.facts(kind_name(item.kind), item.due_time, source_text(item)), show_translation)
    buttons = FlowLayout(spacing=theme.size("space-xs"))
    if item.to_check:
        buttons.addWidget(chip(t("state_to_check"), "check"))
        right = push_button(t("looks_right"), "small")
        right.setObjectName("looks_right")
        right.clicked.connect(partial(control.confirm, item))
        buttons.addWidget(right)
    if item.removed:
        buttons.addWidget(chip(t("state_removed_cyberlearn"), "late"))
    if (on_exam is not None and item.kind in planner.EXAM_KINDS and item.due_date > today.isoformat()
            and not item.done):
        plan = push_button(t("revision_plan"), "small")
        plan.setObjectName("revision_plan")
        plan.clicked.connect(partial(on_exam, item))
        buttons.addWidget(plan)
    if buttons.count():
        texts.addLayout(buttons)
    row.addLayout(texts, stretch=1)
    side = QVBoxLayout()
    side.setSpacing(theme.size("space-xs"))
    tag = state_tag(item, today)
    if tag is not None:
        side.addWidget(tag, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
    side.addWidget(more_button(item, control), alignment=Qt.AlignmentFlag.AlignRight)
    side.addStretch()
    row.addLayout(side)
    box.layout().addLayout(row)
    if item.quote:
        box.setToolTip(t("course_says", quote=item.quote))
    return box


def activity_row(item: Item, today: date, control, show_translation: bool = True, on_open=None,
                 planned: str = "") -> Card:
    """One activity as a row: its Done check first, the texts, then its tags and menu. K3: with
    `on_open`, a click on the row (not on its check or its menu) calls it with the item: its own
    sheet's page opens, else the page of the file it was found in. K8: `planned` ("planned Tue
    24 Nov, 19:15"), the next time the study plan gives its sheet, as a tag."""
    place = item.statement or (item.sources[0] if item.sources else None)
    box = _row_card(f"activity:{item.key}", item.done, clickable=on_open is not None and place is not None)
    if box.clickable:
        box.clicked.connect(partial(on_open, item))
        box.setToolTip(t("open_sheet") if item.statement else t("open_found_in"))
    row = QHBoxLayout()
    row.setSpacing(theme.size("space-md"))
    done = hand(QCheckBox())
    done.setChecked(item.done)
    done.setToolTip(t("done_check"))
    done.toggled.connect(partial(control.set_done, item))
    row.addWidget(done, alignment=Qt.AlignmentFlag.AlignTop)
    # K4: what it is and when: its kind, required or not, its hand-in (day and time), a TP's lab day,
    # its week or part (a numbered one: "A03", "C1"; not a folder like "Labs"), its own sheet.
    due = ""
    if item.due_date:
        day = local_date(date.fromisoformat(item.due_date), "ddd d MMM")
        due = t("due_on_time", date=day, time=item.due_time) if item.due_time else t("due_on", date=day)
    lab = t("lab_on", date=local_date(date.fromisoformat(item.lab_day), "ddd d MMM")) if item.lab_day else ""
    unit = study_store.short_unit_label(item.week) if any(char.isdigit() for char in item.week) else ""
    sheet = item.statement
    where = t("sheet_named", name=sheet.name or sheet.rel_path.rsplit("/", 1)[-1]) if sheet else source_text(item)
    facts = [kind_name(item.kind), t("results_required") if item.required else t("optional"), due, lab, unit, where]
    row.addLayout(_texts(item, i18n.facts(*facts), show_translation, todo=item.todo), stretch=1)
    if planned:
        plan_tag = chip(planned, "accent")
        plan_tag.setObjectName("planned")
        row.addWidget(plan_tag, alignment=Qt.AlignmentFlag.AlignTop)
    tag = state_tag(item, today)
    if tag is not None:
        row.addWidget(tag, alignment=Qt.AlignmentFlag.AlignTop)
    row.addWidget(more_button(item, control), alignment=Qt.AlignmentFlag.AlignTop)
    box.layout().addLayout(row)
    return box


def _row_card(name: str, done: bool = False, clickable: bool = False) -> Card:
    box = Card(shadow=False, clickable=clickable)
    box.setProperty("compact", "true")
    box.setProperty("done", "true" if done else "false")  # a ticked date: green (H4)
    box.setObjectName(name)
    # Never taller than it needs: the stretch that keeps its buttons at the top made the whole row
    # stretchable, and with few dates the rows shared the page's empty height (seen in 17a's checks).
    box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
    space = theme.size("space-md")
    box.layout().setContentsMargins(space, space, space, space)
    return box


def _texts(item: Item, facts: str, show_translation: bool, todo: str = "") -> QVBoxLayout:
    """The title, its translation (when it says more), what to do (an activity's line, K4) and the
    line of facts."""
    texts = QVBoxLayout()
    texts.setSpacing(2)
    texts.addWidget(label(item.title, "strong"))
    translated = study_store.useful_translation(item.title, item.translated)
    if show_translation and translated:
        texts.addWidget(muted(translated, "small"))
    if todo:
        texts.addWidget(label(todo, "todo_line"))
    texts.addWidget(muted(facts, "small"))
    return texts


def group_toggle(text: str, is_open: bool, on_click) -> QPushButton:
    """A group title you click to open or close the group: "▸ Past (15)"."""
    arrow = "▾" if is_open else ("◂" if i18n.is_rtl() else "▸")
    button = push_button(f"{arrow}  {text}")
    button.setProperty("role", "group_toggle")
    button.clicked.connect(on_click)
    return button
