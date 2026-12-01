"""
What the Today page's two views share (Stage 12c; O20, stage 6: Today and Week show the same cards in the same places,
for one day or seven):
  - the arrows ‹ › of the day or the week, with "Today" / "This week" to come back
  - "You are behind": the work that cannot fit before its date, even with every day full (O19); R7 (round 2): the late
    ones (their date is over) in a red group of their own, a click on a row opens its page, "Done" and "Hide" on each
    row, "Fold" makes the box one line, "Show all" lists every row
  - your vacations: "rest" (no blocks) or "study" (planned like a weekend day), added and deleted here
  - a day's header in the week's study blocks: its date, its kind (a public holiday, a vacation, a day off), "Today"
The page itself is app/ui/today_page.py; the plan comes from app/planner.py, computed again at each refresh.
"""
from datetime import date
from functools import partial

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QMenu, QVBoxLayout

from app import i18n, planner, study_store
from app.i18n import t
from app.ui.date_rows import local_date, long_date
from app.ui.plan_widgets import dot_label, kind_word
from app.ui.subject_page import study_time
from app.ui.theme import theme
from app.ui.two_panes import chip, label, muted
from app.ui.widgets import Card, ElidedLabel, icon_button, small_button

WEEKS_AHEAD = 8      # the arrows go up to this many weeks after this one
DAYS_AHEAD = 7 * WEEKS_AHEAD   # O20: ... and the day's arrows up to this many days after today
LATE_SHOWN = 5       # "You are behind" lists this many documents, then "Show all"
DAY_WORDS = {"holiday": "day_holiday", "study": "day_study", "rest": "day_rest", "off": "day_off"}


def navigation(title: str, name: str, before_tip: str, after_tip: str, can_go_back: bool, can_go_on: bool,
               back_text: str, go) -> QHBoxLayout:
    """‹ title › and, away from today, the button that comes back (`go(-1)`, `go(1)`, `go(0)`). `name`: "day" or
    "week" (the widgets' names: week_before, week_title, week_after, this_week; day_before... back_today)."""
    row = QHBoxLayout()
    row.setSpacing(theme.size("space-sm"))
    rtl = i18n.is_rtl()
    before = icon_button("", "chevron-right" if rtl else "chevron-left")
    before.setObjectName(f"{name}_before")
    before.setToolTip(before_tip)
    before.setEnabled(can_go_back)
    before.clicked.connect(partial(go, -1))
    after = icon_button("", "chevron-left" if rtl else "chevron-right")
    after.setObjectName(f"{name}_after")
    after.setToolTip(after_tip)
    after.setEnabled(can_go_on)
    after.clicked.connect(partial(go, 1))
    heading = label(title, "card_title", wrap=False)
    heading.setObjectName(f"{name}_title")
    row.addWidget(before)
    row.addWidget(heading)
    row.addWidget(after)
    row.addStretch()
    if can_go_back:
        back = small_button(back_text)
        back.setObjectName("this_week" if name == "week" else "back_today")
        back.clicked.connect(partial(go, 0))
        row.addWidget(back)
    return row


class BehindBox(QFrame):
    """"You are behind": what is left to study or to hand in that cannot fit before its date (O19: never a review or
    a practice session before an exam: the exam's page says what of those does not fit). R7: the late ones (their date
    is over) first, in a red group of their own, then the ones that do not fit, each group by date. A click on a row
    opens its page; "Done" and "Hide" on each row; "Fold" makes the box one line; "Show all" lists every row. The Today
    page keeps the fold and "Show all" (the box is made again at each change)."""

    open_requested = Signal(int)              # a row: its document's page
    done_requested = Signal(object)           # "Done": the row's planner.Work
    hide_requested = Signal(object, object)   # "Hide": the Work, the last day hidden (None: "Do not plan it")
    fold_requested = Signal(bool)             # "Fold" (True) or "Show" (False)
    all_requested = Signal(bool)              # "Show all" (True) or "Show less" (False)

    def __init__(self, behind: list, today: date, folded: bool = False, show_all: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName("behind")
        self.setProperty("role", "hint")
        self.today = today
        late = sorted((work for work in behind if work.aim < today), key=_by_date)
        fit = sorted((work for work in behind if work.aim >= today), key=_by_date)
        self.works = late + fit
        layout = QVBoxLayout(self)
        space = theme.size("space-lg")
        layout.setContentsMargins(space, theme.size("space-md"), space, theme.size("space-md"))
        layout.setSpacing(theme.size("space-xs"))
        top = QHBoxLayout()
        top.setSpacing(theme.size("space-sm"))
        top.addWidget(label(t("behind_title"), "strong", wrap=False))
        if folded:
            # One line: how many of each group, and "Show".
            summary = ElidedLabel(i18n.facts(t("behind_count_late", count=len(late)) if late else "",
                                             t("behind_count_fit", count=len(fit)) if fit else ""))
            summary.setObjectName("behind_summary")
            summary.setProperty("role", "small")
            top.addWidget(summary, stretch=1)
        else:
            top.addStretch()
        fold = small_button(t("behind_unfold") if folded else t("behind_fold"),
                            "chevron-down" if folded else "chevron-up")
        fold.setObjectName("behind_unfold" if folded else "behind_fold")
        fold.clicked.connect(partial(self._fold, not folded))
        top.addWidget(fold)
        layout.addLayout(top)
        if folded:
            return
        shown = self.works if show_all else self.works[:LATE_SHOWN]
        late_ids = {id(work) for work in late}
        heading = None
        for work in shown:
            group = "late" if id(work) in late_ids else "fit"
            if group != heading:
                heading = group
                layout.addSpacing(theme.size("space-xs"))
                if group == "late":
                    title = chip(t("behind_late_group", count=len(late)), "late")
                    title.setObjectName("behind_late")
                    layout.addWidget(title, alignment=Qt.AlignmentFlag.AlignLeading)
                else:
                    title = muted(t("behind_fit_group", count=len(fit)), "small")
                    title.setObjectName("behind_fit")
                    layout.addWidget(title)
            row = BehindRow(work, group == "late")
            row.clicked.connect(partial(self.open_requested.emit, work.row["id"]))
            row.done_button.clicked.connect(partial(self._done, work))
            row.hide_button.clicked.connect(partial(self._hide_clicked, work, row.hide_button))
            layout.addWidget(row)
        if len(self.works) > LATE_SHOWN:
            more = small_button(t("behind_show_less") if show_all else t("behind_show_all", count=len(self.works)),
                                "" if show_all else "chevron-down")
            more.setObjectName("behind_all")
            more.clicked.connect(partial(self._all, not show_all))
            line = QHBoxLayout()
            line.addWidget(more)
            line.addStretch()
            layout.addLayout(line)

    def hide_menu(self, work) -> QMenu:
        """"Hide": for today; until its date (when it is still to come); "Do not plan it" (undone on its page)."""
        menu = QMenu(self)
        menu.setObjectName(f"behind_menu:{work.row['id']}")
        choices = [("hide_today", t("behind_hide_today"), self.today)]
        if work.aim > self.today:
            choices.append(("hide_until", t("behind_hide_until", date=local_date(work.aim, "ddd d MMM")), work.aim))
        choices.append(("hide_never", t("behind_hide_never"), None))
        for name, text, until in choices:
            action = menu.addAction(text)
            action.setObjectName(name)
            action.triggered.connect(partial(self._hide, work, until))
        return menu

    def show_menu(self, menu: QMenu, button) -> None:
        """The tests: their own (they trigger the menu's action)."""
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
        menu.deleteLater()

    def _hide_clicked(self, work, button, *_) -> None:
        self.show_menu(self.hide_menu(work), button)

    def _hide(self, work, until, *_) -> None:
        self.hide_requested.emit(work, until)

    def _done(self, work, *_) -> None:
        self.done_requested.emit(work)

    def _fold(self, folded: bool, *_) -> None:
        self.fold_requested.emit(folded)

    def _all(self, show_all: bool, *_) -> None:
        self.all_requested.emit(show_all)


def _by_date(work) -> tuple:
    return work.aim, work.row["subject"].lower(), work.order


class BehindRow(QFrame):
    """R7: one row of "You are behind": the subject's dot, the document and what it is (a click opens its page), its
    time left and its date, then "Done" and "Hide". A late one (its date is over) in red."""

    clicked = Signal()

    def __init__(self, work, late: bool, parent=None):
        super().__init__(parent)
        file_id = work.row["id"]
        self.setObjectName(f"behind:{file_id}")
        self.setProperty("role", "behind_row")
        self.setProperty("state", "late" if late else "")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(t("behind_row_tip"))
        row = QHBoxLayout(self)
        row.setContentsMargins(theme.size("space-sm"), theme.size("space-xs"), theme.size("space-xs"),
                               theme.size("space-xs"))
        row.setSpacing(theme.size("space-sm"))
        row.addWidget(dot_label(work.row["subject_color"]))
        texts = QVBoxLayout()
        texts.setSpacing(0)
        # O24: one line each, shortened with "…": a long name never makes the page wider.
        name = ElidedLabel(f"{work.row['subject']}: {study_store.name_of(work.row)}")
        name.setObjectName("behind_name")
        facts = ElidedLabel(i18n.facts(kind_word(work), t("behind_left", time=study_time(round(work.minutes))),
                                       local_date(work.aim, "ddd d MMM")))
        facts.setObjectName("behind_facts")
        facts.setProperty("role", "small")
        texts.addWidget(name)
        texts.addWidget(facts)
        row.addLayout(texts, stretch=1)
        self.done_button = small_button(t("behind_done"), "check")
        self.done_button.setObjectName(f"behind_done:{file_id}")
        self.done_button.setToolTip(t("behind_done_tip_hand_in" if work.hand_in is not None
                                      else "behind_done_tip_study"))
        self.hide_button = small_button(t("behind_hide"), "chevron-down")
        self.hide_button.setObjectName(f"behind_hide:{file_id}")
        self.hide_button.setToolTip(t("behind_hide_tip"))
        row.addWidget(self.done_button, alignment=Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.hide_button, alignment=Qt.AlignmentFlag.AlignVCenter)

    def mousePressEvent(self, event) -> None:
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


def day_header(day: date, today: date, kind: planner.Day | None, blocks: int) -> QFrame:
    """A day in the week's study blocks: its date, its kind, "Today", how many blocks."""
    header = QFrame()
    header.setObjectName(f"day:{day.isoformat()}")
    top = QHBoxLayout(header)
    top.setContentsMargins(0, 0, 0, 0)
    top.setSpacing(theme.size("space-sm"))
    top.addWidget(label(long_date(day), "strong", wrap=False))
    if kind is not None and kind.kind in DAY_WORDS:
        word = t(DAY_WORDS[kind.kind])
        top.addWidget(chip(i18n.facts(word, kind.name) if kind.name else word,
                           "accent" if kind.kind == "holiday" else ""))
    if day == today:
        top.addWidget(chip(t("state_today"), "soon"))
    top.addStretch()
    if blocks:
        top.addWidget(muted(t("blocks_count", count=blocks), "small"))
    return header


def vacations_card(vacations: list, add, delete) -> Card:
    """Your vacations still to come, each with its kind and a delete button; "Add vacation"."""
    box = Card()
    box.setObjectName("vacations")
    top = QHBoxLayout()
    top.addWidget(label(t("vacations_title"), "card_title", wrap=False))
    top.addStretch()
    button = small_button(t("add_vacation"), "plus")
    button.setObjectName("add_vacation")
    button.clicked.connect(add)
    top.addWidget(button)
    box.layout().addLayout(top)
    if not vacations:
        box.layout().addWidget(muted(t("vacations_empty")))
    for row in vacations:
        line = QHBoxLayout()
        first, last = date.fromisoformat(row["first_day"]), date.fromisoformat(row["last_day"])
        days = t("week_range", first=local_date(first, "d MMM"), last=local_date(last, "d MMM"))
        line.addWidget(label(i18n.facts(row["title"] or t("vacations_title"), days), "strong"), stretch=1)
        line.addWidget(chip(t("vacation_kind_" + ("study" if row["kind"] == "study" else "rest"))))
        remove = small_button("", "x")
        remove.setObjectName(f"delete_vacation:{row['id']}")
        remove.setToolTip(t("delete_vacation"))
        remove.clicked.connect(partial(delete, row["id"]))
        line.addWidget(remove)
        box.layout().addLayout(line)
    return box
