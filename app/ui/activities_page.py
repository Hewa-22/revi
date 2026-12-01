"""
The Activities page (Stage 8b, the sixth round): your TPs, séries, projects and quizzes as a to-do
list, by subject, then by type (K2: TPs and labs, séries, projects and presentations, quizzes,
other), each type by date: the late ones first, the ones without a date at its end (K7). Each one
has its Done check: ticking moves nothing (K1: the row turns green where it is, and the page keeps
where you were scrolled); the next day it is in its type's closed "Done" group (K7). Ticking a TP
also ticks its hand-ins on the Deadlines page. "Mark the past ones done" ticks a type's activities
whose day is over. The exercises inside the lectures and the rules are not work: a closed group at
the end of their subject, not counted (K6).
"""
import sqlite3
from datetime import date
from functools import partial

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from app import activity_todo, dates_store, db, i18n, planner
from app.analysis import plain
from app.i18n import t
from app.ui.date_rows import activity_row, group_toggle, local_date
from app.ui.subject_cards import cards_row
from app.ui.theme import theme
from app.ui.two_panes import hint_row, label, muted
from app.ui.widgets import (clear_layout, fill_page, hold_scroll, page_layout, primary_button, push_button,
                            scroll_body, small_button, subject_dot)

# K2: the page's groups, in order: (their key, the kinds in them). Any other kind is "Other".
TYPE_GROUPS = (("tp", ("tp", "labo")), ("serie", ("serie",)), ("projet", ("projet", "presentation")),
               ("quiz", ("quiz",)), ("autre", ("autre",)))


class ActivitiesPage(QWidget):
    """Your activities, by subject and type."""

    # K3: a click on an activity: the file id of its own sheet (else of the file it was found in).
    open_requested = Signal(int)

    def __init__(self, conn: sqlite3.Connection, dates_control, show_translation: bool, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.control = dates_control
        self.show_translation = show_translation
        self._shown = None  # what the page shows now: it is only rebuilt when it changes
        self._subject_shown = None  # K1: the same list keeps where you were scrolled, another starts at the top
        self.study = None  # K4: the study controller (the main window gives it): "Write them with AI"
        self.open_groups: set[tuple] = set()  # K6, K7: the closed groups you opened
        # K8: makes the study plan of the next days (the main window gives it), or None.
        self.plan_maker = None

        page, layout, self.eyebrow, _heading, actions = page_layout(t("nav_activities"), t("page_help_activities"))
        self.add_button = add_button = primary_button(t("add_activity"), default=False, icon_name="plus")
        add_button.setObjectName("activities_add")   # V6: a step of the page's tour
        add_button.clicked.connect(lambda: self.control.add_activity(self.cards.current or None))
        actions.addWidget(add_button)
        # K15: the subjects as cards above the list (an "All" card first); they replace the subject menu.
        self.cards = cards_row(layout)
        self.cards.chosen.connect(lambda _subject: self.refresh())
        self.body, self.scroll = scroll_body(layout, theme.size("space-sm"), top=False)
        fill_page(self, page)

    def refresh(self, today: date | None = None) -> None:
        """Rebuild the page when what it shows changed."""
        today = today or date.today()
        every = dates_store.activity_items(self.conn)
        self.cards.fill(self._cards(every, today))
        subject_id = self.cards.current or None
        items = [item for item in every if subject_id is None or item.subject_id == subject_id]
        writing = self.study is not None and self.study.writing_todos()
        self.planned = self._planned(items)
        shown = (theme.current().mode, i18n.LANGUAGE, today, subject_id, writing, tuple(sorted(self.open_groups)),
                 tuple(sorted(self.planned.items())),
                 tuple((item.key, item.title, item.translated, item.kind, item.due_date, item.due_time, item.lab_day,
                        item.week, item.required, item.done, item.done_at, item.todo, len(item.sources),
                        tuple((each.key, each.done) for each in item.hand_ins)) for item in items))
        if shown == self._shown:
            return
        self._shown = shown

        # K6: exercises inside the lectures and rules are not work: apart, not counted.
        work = [item for item in items if not dates_store.is_not_work(item)]
        to_do = sum(1 for item in work if not item.done)
        late = sum(1 for item in work if dates_store.status(item, today)[0] == "late")
        self.eyebrow.set_full_text(i18n.facts(t("count_todo", count=to_do),
                                              t("count_late_activities", count=late) if late else ""))
        hold_scroll(self.scroll, keep=subject_id == self._subject_shown)
        self._subject_shown = subject_id
        clear_layout(self.body)
        if not items:
            self.body.addWidget(muted(t("activities_empty")))
        missing = activity_todo.missing(work) if self.study is not None else []
        if missing:
            self.body.addWidget(self._todo_hint(missing, writing))
        subjects: dict[int, list] = {}
        for item in items:
            subjects.setdefault(item.subject_id, []).append(item)
        for number, subject_items in enumerate(subjects.values()):
            if number:
                self.body.addSpacing(theme.size("space-lg"))
            self.body.addLayout(self._subject_title(subject_items[0]))
            subject = subject_items[0].subject_id
            apart = [item for item in subject_items if dates_store.is_not_work(item)]
            for key, group in groups_of([item for item in subject_items if item not in apart]):
                self.body.addLayout(self._group_header(key, group, today))
                # K7: what is left first (by date: the late ones come first); the ones ticked before today
                # in the type's closed "Done" group (ticked today: green, where they are).
                done = [item for item in group if dates_store.done_before(item, today)]
                self._add_rows([item for item in group if item not in done], today)
                self._add_group((subject, "done", key), t("activities_done_group", count=len(done)), done, today)
            self._add_group((subject, "apart"), t("activities_not_work", count=len(apart)),
                            sorted(apart, key=lambda item: plain(item.title)), today)
        self.body.addStretch()

    def _cards(self, items: list, today: date) -> list[tuple]:
        """K15: "All", then each subject: how many to do, how many late, the next date to hand in ("next Fri 27
        Nov, 23:59"); the exercises inside the lectures do not count (K6)."""
        def facts(mine: list) -> str:
            work = [item for item in mine if not dates_store.is_not_work(item) and not item.done]
            if not work:
                return t("cards_nothing_to_do")
            late = sum(1 for item in work if dates_store.status(item, today)[0] == "late")
            coming = [item for item in work if item.due_date and item.due_date >= today.isoformat()]
            first = min(coming, key=lambda item: (item.due_date, item.due_time or "99:99"), default=None)
            when = ""
            if first is not None:
                day = local_date(date.fromisoformat(first.due_date), "ddd d MMM")
                when = (t("cards_next_at", date=day, time=first.due_time) if first.due_time
                        else t("cards_next", date=day))
            return i18n.facts(t("count_todo", count=len(work)),
                              t("count_late_activities", count=late) if late else "", when)

        cards = [(0, t("all_subjects"), None, facts(items))]
        for subject in db.list_subjects(self.conn):
            cards.append((subject["id"], subject["name"], subject["color"] or 0,
                          facts([item for item in items if item.subject_id == subject["id"]])))
        return cards

    def _add_rows(self, items: list, today: date) -> None:
        for item in items:
            self.body.addWidget(activity_row(item, today, self.control, self.show_translation, on_open=self._open,
                                             planned=self.planned.get(item.key, "")))

    def _planned(self, items: list) -> dict[str, str]:
        """K8: the next time the study plan gives an activity's own sheet ("planned Tue 24 Nov, 19:15"), for the
        ones still to do."""
        sheets = {item.key: item.statement.file_id for item in items if item.statement is not None and not item.done}
        if self.plan_maker is None or not sheets:
            return {}
        first: dict[int, planner.Block] = {}
        for block in sorted(self.plan_maker().blocks, key=lambda block: (block.day, block.start)):
            for work, _piece, _minutes in block.pieces:
                first.setdefault(work.row["id"], block)
        return {key: t("planned_at", date=local_date(first[file_id].day, "ddd d MMM"),
                       time=planner.clock(first[file_id].start))
                for key, file_id in sheets.items() if file_id in first}

    def _add_group(self, key: tuple, title: str, items: list, today: date) -> None:
        """A closed group you can open ("▸ Done (3)", K7; the exercises inside the lectures, K6), with its rows
        when it is open. It stays open or closed while the app runs."""
        if not items:
            return
        is_open = key in self.open_groups
        self.body.addWidget(group_toggle(title, is_open, partial(self._toggle_group, key)))
        if is_open:
            self._add_rows(items, today)

    def _toggle_group(self, key: tuple, *_checked) -> None:
        self.open_groups ^= {key}
        self.refresh()

    def _open(self, item) -> None:
        """K3: its own sheet's page (the TP's PDF or page), else the file it was found in."""
        place = item.statement or (item.sources[0] if item.sources else None)
        if place is not None:
            self.open_requested.emit(place.file_id)

    def _todo_hint(self, missing: list, writing: bool):
        """K4: the activities still to do without their line of what to do, and "Write them with AI"
        (asks first, with the estimate; one small call per subject)."""
        button = small_button(t("activities_todo_running") if writing else t("activities_todo_button"), "sparkles")
        button.setObjectName("write_todos")
        button.setEnabled(not writing)
        button.clicked.connect(lambda: self.study.write_todos(missing))
        return hint_row(t("activities_todo_missing", count=len(missing)), button)

    def _subject_title(self, item) -> QHBoxLayout:
        """The subject's dot and name above its activities."""
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-sm"))
        dot = QLabel()
        size = theme.size("chip-dot") + theme.size("space-sm")
        dot.setPixmap(subject_dot(item.color).pixmap(size, size))
        row.addWidget(dot)
        row.addWidget(label(item.subject, "card_title"), stretch=1)
        return row

    def _group_header(self, key: str, items: list, today: date) -> QHBoxLayout:
        """"TPs and labs · 1 of 2 done" and, when some of their days are over and they are not
        ticked, "Mark the past ones done"."""
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-sm"))
        done = sum(1 for item in items if item.done)
        row.addWidget(label(t("activities_group_" + key), "strong", wrap=False))
        row.addWidget(muted(t("done_count", done=done, count=len(items)), "small"))
        row.addStretch()
        past = [item for item in items if not item.done and item.due_date and item.due_date < today.isoformat()]
        if past:
            mark = push_button(t("mark_past_done"))
            mark.setProperty("role", "small")
            mark.clicked.connect(partial(self.control.set_all_done, past))
            row.addWidget(mark)
        return row


def groups_of(items: list) -> list[tuple[str, list]]:
    """K2: the activities of one subject by type, in the page's order; each type by date (and time),
    the ones without a date at its end."""
    found = []
    for key, kinds in TYPE_GROUPS:
        same = [item for item in items if item.kind in kinds
                or key == "autre" and not any(item.kind in each for _key, each in TYPE_GROUPS)]
        if same:
            found.append((key, sorted(same, key=lambda item: (not item.due_date, item.due_date, item.due_time or "99:99",
                                                              plain(item.title)))))
    return found
