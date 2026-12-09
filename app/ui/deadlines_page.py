"""
The Deadlines & Exams page (Stage 8b): every date of your courses in one list, by date, each shown
once even when several files give it. At the top: what is still to do, the work you missed in the
last 7 days ("Late") first, then what is coming (R2, stage 7: the done ones are in the "Done" group,
and a date you tick stays in its place until you leave the page). The rest of the past is in the
"Past" group; both are closed until you open them.
K15: the subjects as cards at the top (its next date, how many late), with an "All" card first: a
click shows that subject's dates only.
M6: "Export to a calendar": the dates still to come (of the chosen subject, or all) in one .ics file.
N4 (stage 6): "List | Month", kept in config.json ("dates_view"): the month shows each date on its day (the subject
cards still choose; the arrows go back to past months, so no "Past" group there), and a click on a day shows that
day's dates under the month, as the list's rows.
"""
import logging
import sqlite3
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Signal
from PySide6.QtWidgets import QFileDialog, QVBoxLayout, QWidget

from app import dates_store, db, i18n, ics, planner
from app.i18n import t
from app.ui.date_rows import deadline_row, group_toggle, long_date, next_date_text
from app.ui.month_view import MonthView, ViewSwitch, month_start, shading, view_of
from app.ui.subject_cards import cards_row
from app.ui.theme import theme
from app.ui.two_panes import label, muted
from app.ui.widgets import clear_layout, fill_page, hold_scroll, icon_button, page_layout, primary_button, scroll_body

logger = logging.getLogger(__name__)


class DeadlinesPage(QWidget):
    """Every date of your courses."""

    exam_requested = Signal(object)   # "Revision plan" on an exam's row: exam mode (12d)
    done = Signal(str)                # M6: what the export did (the small message at the bottom)

    def __init__(self, conn: sqlite3.Connection, dates_control, show_translation: bool, views: dict | None = None,
                 planner_settings: dict | None = None, parent=None):
        """`views`: config.json's "dates_view" group (N4); `planner_settings`: its "planner" group (the holidays)."""
        super().__init__(parent)
        self.conn = conn
        self.control = dates_control
        self.show_translation = show_translation
        self.views = views if views is not None else {}
        self.planner_config = {"planner": planner_settings or {}}
        self.keep = None   # N4: saves a choice into config.json quietly (the main window gives SettingsPage.keep)
        self.today = date.today   # the tests give a pretend day
        self.past_open = False  # the "Past" group
        self.done_open = False  # R2: the "Done" group
        self.ticked_now: set[str] = set()   # R2: dates ticked while you look: they stay in place, green
        self.month_shown: date | None = None   # N4: the month shown (None: today's)
        self.chosen_day: date | None = None    # ... and the day whose dates are under it
        self._shown = None  # what the page shows now: it is only rebuilt when it changes
        self._subject_shown = None  # K11: the same list keeps where you were scrolled

        page, layout, self.eyebrow, _heading, actions = page_layout(t("nav_deadlines"), t("page_help_deadlines"))
        self.add_button = add_button = primary_button(t("add_date"), default=False, icon_name="plus")
        add_button.setObjectName("deadlines_add")   # V6: a step of the page's tour
        add_button.clicked.connect(lambda: self.control.add_deadline(self.cards.current or None))
        # M6: to Google Calendar or a phone, by hand: a file to import (no account, no internet).
        self.export_button = icon_button(t("ics_export"), "calendar")
        self.export_button.setObjectName("ics_export")
        self.export_button.setToolTip(t("ics_export_tip"))
        self.export_button.clicked.connect(self.export_calendar)
        self.view_switch = ViewSwitch(self.view, "deadlines_view")
        self.view_switch.chosen.connect(self.set_view)
        actions.addWidget(self.view_switch)
        actions.addWidget(self.export_button)
        actions.addWidget(add_button)
        # K15: the subjects as cards above the list (an "All" card first); they replace the subject menu.
        self.cards = cards_row(layout)
        self.cards.chosen.connect(lambda _subject: self.refresh())

        column, _scroll = scroll_body(layout, 0, top=False)
        self.list_part = QWidget()
        self.body = QVBoxLayout(self.list_part)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(theme.size("space-sm"))
        self.month_part = QWidget()
        month_column = QVBoxLayout(self.month_part)
        month_column.setContentsMargins(0, 0, 0, 0)
        month_column.setSpacing(theme.size("space-md"))
        self.month = MonthView(max_tags=3)
        self.month.setObjectName("deadlines_month")
        self.month.day_clicked.connect(self.choose_day)
        self.month.month_changed.connect(self._month_moved)
        month_column.addWidget(self.month)
        self.day_rows = QVBoxLayout()
        self.day_rows.setSpacing(theme.size("space-sm"))
        month_column.addLayout(self.day_rows)
        column.addWidget(self.list_part)
        column.addWidget(self.month_part)
        column.addStretch()
        fill_page(self, page)

    @property
    def view(self) -> str:
        """N4: "list" or "month"."""
        return view_of(self.views.get("deadlines"))

    def set_view(self, key: str) -> None:
        """N4: "List | Month", kept until you switch back."""
        self.views["deadlines"] = view_of(key)
        if self.keep is not None:
            self.keep(("dates_view", "deadlines"), self.views["deadlines"])
        self.view_switch.set_view(key)
        self.refresh()

    def show_day(self, day: date, today: date | None = None) -> None:
        """N4: a click on a day of Today's month: this page in Month, every subject, that day's dates under it."""
        self.cards.current = 0
        self.chosen_day = day
        self.month_shown = month_start(day)
        if self.view != "month":
            self.set_view("month")
        self.refresh(today)

    def choose_day(self, day: date) -> None:
        """A click on a day of the month: its dates under it (a day of another month: that month)."""
        self.chosen_day = day
        self.month_shown = month_start(day)
        self.refresh()

    def _month_moved(self, month: date) -> None:
        """The month's arrows: a day chosen in another month is no longer chosen."""
        self.month_shown = month
        self.chosen_day = self.month.chosen
        self.refresh()

    def refresh(self, today: date | None = None) -> None:
        """Rebuild the list when what it shows changed (also at midnight: "Tomorrow" becomes "Today")."""
        today = today or self.today()
        every = dates_store.deadline_items(self.conn, None, include_removed=True)
        self.cards.fill(self._cards(every, today))
        subject_id = self.cards.current or None
        items = [item for item in every if subject_id is None or item.subject_id == subject_id]
        # O8: "Export to a calendar" only while there is something to come. C2e: its dates are the list's when no
        # date left the calendar (a removed one takes in its AI twin only in the list with them): else read again.
        kept = [item for item in items if not item.removed]
        exported = kept if len(kept) == len(items) else dates_store.deadline_items(self.conn, subject_id)
        self.export_button.setVisible(bool(ics.coming(exported, today)))
        view = self.view
        if view == "month" and self.month_shown is None:
            self.month_shown, self.chosen_day = month_start(today), self.chosen_day or today
        self.view_switch.set_view(view)
        shown = (theme.current().mode, i18n.LANGUAGE, today, subject_id, self.past_open, self.done_open,
                 tuple(sorted(self.ticked_now)), view, self.month_shown,
                 self.chosen_day, tuple((item.key, item.title, item.translated, item.kind, item.due_date,
                                         item.due_time, item.to_check, item.done, len(item.sources), item.quote,
                                         item.removed) for item in items))
        if shown == self._shown:
            return
        self._shown = shown

        # P20: a date that left the Cyberlearn calendar is listed (marked so), not counted.
        counted = [item for item in items if dates_store.near(item, today) and not item.removed]
        late = sum(1 for item in counted if dates_store.status(item, today)[0] == "late")
        coming = sum(1 for item in counted if dates_store.upcoming(item, today)) - late  # not the ticked ones
        to_check = sum(1 for item in items if item.to_check and not item.removed)
        self.eyebrow.set_full_text(i18n.facts(
            t("count_upcoming", count=coming), t("count_late", count=late) if late else "",
            t("count_check", count=to_check) if to_check else ""))
        self.list_part.setVisible(view == "list")
        self.month_part.setVisible(view == "month")
        if view == "month":
            self._fill_month(items, today, subject_id)
        else:
            self._fill_list(items, today, subject_id)

    def _fill_list(self, items: list, today: date, subject_id: int | None) -> None:
        """R2 (the user's answer of 2026-11-26): what is still to do first (the late work, then what comes); the done
        ones in "Done (N)" and the past in "Past (N)", closed. A date ticked now stays in its place, green, until you
        leave the page (H4)."""
        top, done, past = dates_store.list_parts(items, today, self.ticked_now)
        hold_scroll(self.body, keep=subject_id == self._subject_shown)   # K11
        self._subject_shown = subject_id
        clear_layout(self.body)
        # With one subject chosen, the rows do not repeat its name.
        for item in top:
            self.body.addWidget(deadline_row(item, today, self.control, subject_id is None, self.show_translation,
                                             on_exam=self.exam_requested.emit, on_done=self._tick))
        if not top:
            self.body.addWidget(muted(t("deadlines_empty")))
        for name, group, words, is_open, toggle in (("done", done, "done_group", self.done_open, self._toggle_done),
                                                    ("past", past, "past_group", self.past_open, self._toggle_past)):
            if not group:
                continue
            self.body.addSpacing(theme.size("space-md"))
            button = group_toggle(t(words, count=len(group)), is_open, toggle)
            button.setObjectName(f"group_{name}")
            self.body.addWidget(button)
            if is_open:
                for item in group:
                    self.body.addWidget(deadline_row(item, today, self.control, subject_id is None,
                                                     self.show_translation, on_done=self._tick))
        self.body.addStretch()

    def _tick(self, item, done: bool) -> None:
        """R2: a date you tick stays where it is, green, until you leave the page."""
        if done:
            self.ticked_now.add(item.key)
        self.control.set_done(item, done)

    def _toggle_done(self) -> None:
        self.done_open = not self.done_open
        self.refresh()

    def hideEvent(self, event) -> None:
        # R2: you left the page (not a window that was minimized): the dates ticked meanwhile go into "Done".
        super().hideEvent(event)
        if not event.spontaneous() and self.ticked_now:
            self.ticked_now = set()
            self._shown = None

    def _fill_month(self, items: list, today: date, subject_id: int | None) -> None:
        """N4: the month, then the chosen day's dates as the list's rows (Done, "Looks right", "Revision plan", ⋯)."""
        calendar = planner.Calendar.from_db(self.conn, planner.make_settings(self.planner_config))
        self.month.set_dates(items, today, shading(calendar), self.month_shown, self.chosen_day)
        hold_scroll(self.day_rows, keep=subject_id == self._subject_shown)   # K11
        self._subject_shown = subject_id
        clear_layout(self.day_rows)
        if self.chosen_day is None:
            self.day_rows.addWidget(muted(t("month_choose_day")))
            return
        mine = [item for item in items if item.due_date == self.chosen_day.isoformat()]
        title = label(i18n.facts(long_date(self.chosen_day), t("month_dates", count=len(mine)) if mine else ""),
                      "strong")
        title.setObjectName("month_day_title")
        self.day_rows.addWidget(title)
        for item in mine:
            self.day_rows.addWidget(deadline_row(item, today, self.control, subject_id is None, self.show_translation,
                                                 on_exam=self.exam_requested.emit))
        if not mine:
            self.day_rows.addWidget(muted(t("month_day_empty")))

    def _cards(self, items: list, today: date) -> list[tuple]:
        """K15: "All" (what is coming, how many late), then each subject: its next date ("Exam in 12 days"),
        how many late. P20: a date that left the Cyberlearn calendar does not count."""
        items = [item for item in items if not item.removed]

        def facts(mine: list) -> tuple[str, int]:
            late = sum(1 for item in mine if dates_store.status(item, today)[0] == "late"
                       and dates_store.upcoming(item, today))
            coming = [item for item in mine if not item.done and item.due_date >= today.isoformat()]
            first = min(coming, key=lambda item: (item.due_date, item.due_time or "99:99"), default=None)
            return next_date_text(first.kind, first.due_date, today) if first else next_date_text("", "", today), late

        cards = []
        coming = sum(1 for item in items if dates_store.upcoming(item, today) and dates_store.status(item, today)[0]
                     != "late")
        late = sum(1 for item in items if dates_store.status(item, today)[0] == "late" and dates_store.upcoming(item, today))
        cards.append((0, t("all_subjects"), None, i18n.facts(t("count_upcoming", count=coming),
                                                             t("count_late", count=late) if late else "")))
        for subject in db.list_subjects(self.conn):
            text, late = facts([item for item in items if item.subject_id == subject["id"]])
            cards.append((subject["id"], subject["name"], subject["color"] or 0,
                          i18n.facts(text, t("count_late", count=late) if late else "")))
        return cards

    def _toggle_past(self) -> None:
        self.past_open = not self.past_open
        self.refresh()

    def pick_file(self, suggested: Path) -> Path | None:
        """Where to save the calendar file (the tests replace it)."""
        chosen, _kind = QFileDialog.getSaveFileName(self, t("ics_export"), str(suggested), t("ics_filter"))
        return Path(chosen) if chosen else None

    def export_calendar(self) -> None:
        """M6: the dates still to come (the chosen subject's, or all) as a .ics file where you choose."""
        today = date.today()
        subject_id = self.cards.current or None
        if not ics.coming(dates_store.deadline_items(self.conn, subject_id), today):
            self.done.emit(t("ics_nothing"))
            return
        name = t("ics_file_name")
        if subject_id:
            subject = self.conn.execute("SELECT name FROM subjects WHERE id = ?", (subject_id,)).fetchone()
            name += f" - {subject['name']}" if subject else ""
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        path = self.pick_file(Path(folder or Path.home()) / f"{name}.ics")
        if path is None:
            return
        if path.suffix.lower() != ".ics":
            path = path.with_name(path.name + ".ics")
        try:
            count = ics.export(self.conn, path, today, datetime.now(), subject_id)
        except OSError:
            logger.exception("M6: the calendar file could not be written")
            self.done.emit(t("ics_failed"))
            return
        self.done.emit(t("ics_saved", count=count, name=path.name))
