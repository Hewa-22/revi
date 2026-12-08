"""
The Today page (Stage 12b), the first page of the app, like the reference image
(docs/design/reference-main-window.webp):
  - the upcoming dates in the big place (K24), each with its "done" box first (H4: a ticked one stays, green; the
    others red); I2: every date not done yet, the nearest first, then the ones ticked today at the end
  - the study blocks beside them, compact: a click shows a block's details, with "Start the timer" and "Open the
    lecture" (H4); "Show all": the next days' blocks under them; K25: where you stopped, one line at their top
  - the subject cards, the exams in their revision days (12d), the practice reviews, your vacations
  - "Day off": the day shown gets no blocks; the plan (app/planner.py) moves them to the next days
O20 (stage 6): Today | Week show the same cards in the same places, for one day or seven. ‹ › moves the day (the dates
card keeps every date not done yet, I2) or the week (its dates, its seven days' blocks by day, its reviews); "behind"
(O19) and the vacations are in both. N4: "List | Month" on the dates card (kept in config.json): the month of the day
or week shown, two dates a day; a click on a day opens Deadlines & Exams on that day, in Month.
"""
import sqlite3
from datetime import date, datetime, timedelta
from functools import partial

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app import analysis_store, dates_store, db, i18n, planner, progress_store, study_store
from app.i18n import t
from app.ui.boards import MAIN, SIDE, TrackBoard
from app.ui.date_dialogs import VacationDialog
from app.ui.date_rows import DateTile, greeting_line, local_date, long_date, next_date_text, state_tag
from app.ui.layout_edit import LayoutEditor, layout_buttons, show_editing
from app.ui.month_view import MonthView, ViewSwitch, month_start, shading, view_of
from app.ui.plan_widgets import BlockTile, aim_text, block_lines, dot_label
from app.ui.theme import theme
from app.ui.two_panes import FlowLayout, empty_state, label, muted
from app.ui.week_view import DAYS_AHEAD, WEEKS_AHEAD, BehindBox, day_header, navigation, vacations_card
from app.ui.widgets import (Card, ElidedLabel, SubjectChip, VerticalScroll, clear_layout, done_with, fill_page, hand,
                            hold_scroll, icon_button, page_layout, primary_button, progress_bar, push_button,
                            question, scroll_body, small_button)

CARDS_PER_ROW = 2
DATES_SEEN = 4       # K17: the "Upcoming dates" card is about this many rows high
SHOW_ALL_DAYS = 6    # H4's "Show all": the blocks of this many days after the day shown
# N2: the page's cards in their original layout (the dates in the big place, K24), and the ones you may hide (the
# user's answer of 2026-11-26: not the dates and the blocks, what you need each day).
TODAY_CARDS = [("dates", MAIN), ("blocks", SIDE), ("subjects", MAIN), ("exams", SIDE), ("reviews", SIDE),
               ("vacations", SIDE)]
TODAY_HIDEABLE = {"subjects", "exams", "reviews", "vacations"}


class PeekList(VerticalScroll):
    """K17: a list that shows about its first `rows` rows; the others are reached with the wheel inside
    it (at its end the wheel goes on scrolling the page: Qt passes it on). Rows differ in height: they
    are measured at the list's width. O24: never narrower than its rows (a row was cut on the right)."""

    def __init__(self, rows: int, spacing: int, parent=None):
        super().__init__(parent=parent)
        self.rows = rows
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        holder = QWidget()
        holder.setObjectName("peek_holder")
        self.lines = QVBoxLayout(holder)
        self.lines.setContentsMargins(0, 0, 0, 0)
        self.lines.setSpacing(spacing)
        self.setWidget(holder)
        self.viewport().setAutoFillBackground(False)
        holder.setAutoFillBackground(False)

    def _height(self) -> int:
        width = max(1, self.viewport().width())
        shown = [self.lines.itemAt(number).widget() for number in range(min(self.rows, self.lines.count()))]
        heights = [widget.heightForWidth(width) if widget.hasHeightForWidth() else widget.sizeHint().height()
                   for widget in shown if widget is not None]
        return sum(heights) + self.lines.spacing() * max(0, len(heights) - 1) + 2 * self.frameWidth()

    def sizeHint(self) -> QSize:
        return QSize(super().sizeHint().width(), self._height())

    def minimumSizeHint(self) -> QSize:
        return QSize(super().minimumSizeHint().width(), self._height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.updateGeometry()   # another width: the rows' heights may change


class TodayPage(QWidget):
    """Today's plan or the week's: the dates, the study blocks, the subjects, the exams, the reviews, the vacations."""

    subject_requested = Signal(str)              # a subject card: its page
    continue_requested = Signal(int, int, int)   # "Continue": (file id, section id or 0, page or 0)
    practice_requested = Signal(int, int)        # "Short review": (file id, 0 = the whole lecture)
    reviews_requested = Signal()                 # the reviews due: the Practice page
    dates_requested = Signal()                   # "All dates": the Deadlines & Exams page
    day_requested = Signal(object)               # N4: a day of the month: Deadlines & Exams on that day, in Month
    add_subject_requested = Signal()
    done = Signal(str)                           # the small "done" message
    document_requested = Signal(int)             # 12d: an old exam's block opens its page
    exam_requested = Signal(object)              # 12d: an exam's card opens exam mode
    date_done = Signal(object, bool)             # H4: a date's "done" box (the item, ticked?)
    undoable = Signal(str, object)               # R7: what "Done" or "Hide" did, and the function of its "Undo"
    plan_changed = Signal()                      # R7: a document left the plan ("Do not plan it"), or came back

    def __init__(self, conn: sqlite3.Connection, progress_control=None, practice_control=None,
                 planner_settings: dict | None = None, views: dict | None = None, layouts: dict | None = None,
                 parent=None, behind: dict | None = None):
        """`views`: config.json's "dates_view" group (N4: "List | Month"); `layouts`: its "layouts" (N2); `behind`: its
        "behind" (R7: the fold of "You are behind")."""
        super().__init__(parent)
        self.conn = conn
        self.progress_control = progress_control
        self.practice = practice_control
        self.config = {"planner": planner_settings or {}}
        self.dates_views = views if views is not None else {}
        self.behind_settings = behind if behind is not None else {}
        self.behind_all = False      # R7: "Show all" of "You are behind" (until the app closes)
        self.keep = None             # N4: saves a choice into config.json quietly (the main window gives it)
        self.clock = datetime.now    # the tests give a pretend moment
        self.span = 0                # O20: 0 one day, 1 a week (the Today | Week switch)
        self.day_offset = 0          # the day shown: this many days after today
        self.week_offset = 0         # the week shown: this many weeks after this one
        self.month_shown: date | None = None   # N4: the dates card's month, once its own arrows moved it
        self.plan: planner.Plan | None = None
        self.blocks: list[planner.Block] = []
        self.show_all = False   # "Show all" (H4): the next days' blocks under the day's
        self._shown = None

        page, layout, self.greeting_label, _heading, actions = page_layout(t("today_title"), t("page_help_today"))
        # Today | Week (Stage 12c, the user's choice): two views of the plan on one page. O24: the pair stays together
        # when the page's buttons go on to a second line.
        self.view_buttons = QButtonGroup(self)
        pair = QWidget()
        segments = QHBoxLayout(pair)
        segments.setContentsMargins(0, 0, theme.size("space-sm"), 0)
        segments.setSpacing(theme.size("space-sm"))
        for number, key in enumerate(("view_today", "view_week")):
            button = push_button(t(key), "segment")
            button.setObjectName(key)
            button.setCheckable(True)
            button.setChecked(number == 0)
            self.view_buttons.addButton(button, number)
            segments.addWidget(button)
        self.view_buttons.idClicked.connect(self.show_view)
        actions.addWidget(pair)
        self.day_off_button = icon_button(t("day_off"), "moon")
        self.day_off_button.setObjectName("day_off")
        self.day_off_button.setCheckable(True)
        self.day_off_button.setToolTip(t("day_off_tip"))
        self.day_off_button.toggled.connect(self._set_day_off)
        add_button = primary_button(t("add_subject"), default=False, icon_name="plus")
        add_button.clicked.connect(self.add_subject_requested)
        # N2: "Edit layout": move a card, make it bigger or smaller, hide it (not the dates and the blocks).
        self.edit_button, self.original_button = layout_buttons(self.edit_layout)
        actions.addWidget(self.day_off_button)
        actions.addWidget(self.edit_button)
        actions.addWidget(self.original_button)
        actions.addWidget(add_button)

        self.column, _scroll = scroll_body(layout, theme.size("space-lg"))
        self.top = QVBoxLayout()   # the day's arrows and "You are behind": always at the top
        self.top.setSpacing(theme.size("space-lg"))
        self.column.addLayout(self.top)
        # K24: the dates in the big place and the blocks beside them; two independent columns, each card as tall as
        # it needs (the user's choice of 2026-11-26: in Week the dates card took the blocks' height, and the
        # subjects started only under the blocks); N2: in your layout.
        self.board = TrackBoard(spacing=theme.size("space-lg"))
        self.column.addLayout(self.board)
        self.column.addStretch()
        self.layout_editor = LayoutEditor("today", self.board, TODAY_CARDS, TODAY_HIDEABLE, layouts, self)
        self.original_button.clicked.connect(self.layout_editor.reset)
        fill_page(self, page)

    # ----- which days -----

    def show_view(self, number: int) -> None:
        """0: one day, 1: a week."""
        self.view_buttons.button(number).setChecked(True)
        self.span = number
        self.month_shown = None
        self.refresh()

    def go(self, steps: int) -> None:
        """‹ ›: +1 the next day (or week), -1 the one before, 0 back to today (or this week)."""
        if self.span == 0:
            self.day_offset = 0 if steps == 0 else max(0, min(DAYS_AHEAD, self.day_offset + steps))
        else:
            self.week_offset = 0 if steps == 0 else max(0, min(WEEKS_AHEAD, self.week_offset + steps))
        self.month_shown = None
        self.refresh()

    def shown_days(self, today: date) -> tuple[date, date]:
        """The first and the last day shown: one day, or a week from Monday to Sunday."""
        if self.span == 0:
            day = today + timedelta(days=self.day_offset)
            return day, day
        monday = today - timedelta(days=today.weekday()) + timedelta(weeks=self.week_offset)
        return monday, monday + timedelta(days=6)

    @property
    def dates_view(self) -> str:
        return view_of(self.dates_views.get("today"))

    @property
    def provider(self) -> str:
        """The AI used now (its practice questions count in the revision days)."""
        return getattr(self.practice, "provider_name", "")

    # ----- what the page shows -----

    def refresh(self) -> None:
        """Compute the plan again and rebuild the page when what it shows changed."""
        moment = self.clock()
        today = moment.date()
        self.greeting_label.set_full_text(greeting_line(moment))
        first, last = self.shown_days(today)
        start = max(first, today)
        horizon = last + timedelta(days=SHOW_ALL_DAYS if self.span == 0 else 0)
        self.plan = planner.make_plan(self.conn, self.config, today, moment.time().replace(second=0, microsecond=0),
                                      days=(horizon - today).days + 1, provider=self.provider)
        kinds = {day.day: day for day in self.plan.days}
        self.blocks = [block for block in self.plan.blocks if first <= block.day <= last]
        later = [block for block in self.plan.blocks if block.day > last] if self.span == 0 else []
        off_day = first if self.span == 0 else today
        items = dates_store.deadline_items(self.conn)
        exams = self._exams_soon(items, start, last)
        last_studied = progress_store.last_studied(self.conn)
        where = self._where_data(last_studied)
        dates = self._dates_shown(items, today, first, last)
        # N4: the month shows every date; the list only some.
        month_dates = items if self.dates_view == "month" else []
        reviews = self._reviews(today, start, last)
        subjects = self._subjects_data(today)
        vacations = self.conn.execute("SELECT * FROM vacations WHERE last_day >= ? ORDER BY first_day",
                                      (today.isoformat(),)).fetchall()
        month = self._month(first, last)
        self.day_off_button.blockSignals(True)
        self.day_off_button.setChecked(kinds[off_day].kind == "off")
        self.day_off_button.blockSignals(False)
        self.day_off_button.setToolTip(t("day_off_tip") if off_day == today else t("day_off_tip_then"))
        shown = (theme.current().mode, i18n.LANGUAGE, today, self.span, first, self.show_all, self.dates_view, month,
                 tuple((day.day, day.kind, day.name) for day in self.plan.days if first <= day.day <= last),
                 bool(later), tuple(self._block_key(block) for block in self.blocks + (later if self.show_all else [])),
                 where[1:] if where else None, last_studied[1][:10] if last_studied else None,
                 tuple((item.key, item.title, item.due_date, item.done, item.to_check) for item in dates + month_dates),
                 reviews,
                 tuple(subjects), tuple((item.key, item.title, item.due_date) for item in exams),
                 tuple((work.row["id"], work.kind, round(work.minutes), work.aim, work.hand_in is not None)
                       for work in self.plan.behind), self.behind_folded, self.behind_all,
                 tuple(tuple(row) for row in vacations))
        if shown == self._shown:
            return
        self._shown = shown
        hold_scroll(self.column)   # K11: after a click the page stays where you were
        clear_layout(self.top)
        clear_layout(self.board)
        self.top.addLayout(self._navigation(first, last))
        if self.plan.behind:
            box = BehindBox(self.plan.behind, today, self.behind_folded, self.behind_all)
            box.open_requested.connect(self.document_requested)
            box.done_requested.connect(self.behind_done)
            box.hide_requested.connect(self.hide_behind)
            box.fold_requested.connect(self.fold_behind)
            box.all_requested.connect(self.show_all_behind)
            self.top.addWidget(box)
        subjects_part = self._subjects_part(subjects, today)
        subjects_part.setObjectName("subjects")
        vacations = vacations_card(vacations, self.add_vacation, self.delete_vacation)
        vacations.setObjectName("vacations")
        self.layout_editor.place({
            "dates": self._dates_card(dates, month_dates, today, month),   # K24: the big place
            "blocks": self._blocks_card(kinds, later, where, last_studied, today, first, last),
            "subjects": subjects_part,
            "exams": self._exams_card(exams, today) if exams else None,
            "reviews": self._reviews_card(reviews, today),
            "vacations": vacations})

    def edit_layout(self, editing: bool) -> None:
        """N2: "Edit layout" (a second click: "Done")."""
        self.layout_editor.set_editing(editing)
        show_editing(self.edit_button, self.original_button, editing)

    @staticmethod
    def _block_key(block: planner.Block) -> tuple:
        """What a block's tile shows (the page is built again only when it changes)."""
        return (block.day, block.start, tuple(
            (work.row["id"], work.kind, piece.number, round(minutes), work.aim, work.aim_title)
            for work, piece, minutes in block.pieces))

    def _dates_shown(self, items: list, today: date, first: date, last: date) -> list:
        """The card's dates. One day (I2, the user's answers): every date not done yet, the nearest first ("I don't
        want to forget something because it was the fifth or sixth"), whatever day the arrows show; then the ones
        ticked today, green, at the end: they leave the card the next day. A week (O20): its dates by day, the ones
        still to do first (this week also the late ones before it), then the ones ticked, green."""
        if self.span == 0:
            ticked = [item for item in items if item.done and item.done_at[:10] == today.isoformat()
                      and dates_store.near(item, today)]
            return [item for item in items if not item.done and dates_store.upcoming(item, today)] + ticked
        week = [item for item in items if item.due_date and first.isoformat() <= item.due_date <= last.isoformat()]
        late = [item for item in items if self.week_offset == 0 and item.due_date and item.due_date < first.isoformat()
                and not item.done and dates_store.upcoming(item, today)]
        return late + [item for item in week if not item.done] + [item for item in week if item.done]

    def _month(self, first: date, last: date) -> date:
        """N4: the month the dates card shows: the day's, or the one with most of the week's days (its Thursday),
        until the card's own arrows move it."""
        return self.month_shown or month_start(first if self.span == 0 else first + timedelta(days=3))

    def _where_data(self, last: tuple | None) -> tuple | None:
        """(the subject's row, the place to go on, whether its lecture has questions)."""
        if last is None:
            return None
        subject = self.conn.execute("SELECT id, name, COALESCE(color, 0) AS color FROM subjects WHERE id = ?",
                                    (last[0],)).fetchone()
        if subject is None:
            return None
        point = progress_store.continue_point(self.conn, study_store.documents(self.conn, subject["name"]))
        with_cards = (point is not None and self.practice is not None
                      and point.row["id"] in self.practice.files_with_cards(subject["id"]))
        key = (point.row["id"], point.section["id"] if point.section is not None else 0, point.page) if point else None
        return point, subject["name"], subject["color"], key, with_cards

    def _exams_soon(self, items: list, first: date, last: date) -> list:
        """The exams and tests in their revision days (12d) on a day shown: from 10 days before a written exam, 2
        before a QCM (settings), of the subjects in the plan."""
        settings = planner.make_settings(self.config)
        in_plan = {row["id"] for row in self.conn.execute("SELECT id FROM subjects WHERE in_plan = 1")}
        found = []
        for item in items:
            days = settings.revision_days.get(item.kind, 0)
            if (item.kind in planner.EXAM_KINDS and item.subject_id in in_plan and days and item.due_date
                    and not item.done):
                due = date.fromisoformat(item.due_date)
                if first < due and due - timedelta(days=days) <= last:
                    found.append(item)
        return found

    def _reviews(self, today: date, first: date, last: date) -> tuple[int, bool]:
        """O20: the practice questions of the days shown, and whether they can be practised now. Today's are today's
        reviews (at most the daily limit); a later day's, the questions whose next review falls on it (each day at
        most the limit): a guess, since your answers move them."""
        if self.practice is None:
            return 0, False
        count = self.practice.numbers().today if first <= today else 0
        due_days = getattr(self.practice, "due_days", None)
        if due_days is not None and last > today:
            count += sum(due_days(max(first, today + timedelta(days=1)), last).values())
        return count, first <= today

    def _subjects_data(self, today: date) -> list[tuple]:
        soonest = analysis_store.next_dates(self.conn, today)
        found = []
        for subject in db.list_subjects(self.conn):
            next_date = soonest.get(subject["id"])
            found.append((subject["name"], subject["color"] or 0,
                          progress_store.subject_progress(self.conn, subject["id"]).percent,
                          next_date["kind"] if next_date else "", next_date["due_date"] if next_date else ""))
        return found

    # ----- the cards -----

    def _title_row(self, title: str, *sides) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(label(title, "card_title", wrap=False))
        row.addStretch()
        for side in sides:
            row.addWidget(side)
        return row

    def _navigation(self, first: date, last: date) -> QHBoxLayout:
        """O20: ‹ the day › or ‹ the week ›, and "Today" / "This week" away from them."""
        if self.span == 0:
            return navigation(long_date(first), "day", t("day_before"), t("day_after"), self.day_offset > 0,
                              self.day_offset < DAYS_AHEAD, t("go_today"), self.go)
        title = t("week_range", first=local_date(first, "d MMM"), last=local_date(last, "d MMM"))
        return navigation(title, "week", t("week_before"), t("week_after"), self.week_offset > 0,
                          self.week_offset < WEEKS_AHEAD, t("this_week"), self.go)

    def _blocks_card(self, kinds: dict, later: list, where: tuple | None, last: tuple | None, today: date,
                     first: date, end: date) -> Card:
        """K24: beside the dates, compact; K25: where you stopped, in one line at its top. One day: its blocks ("Show
        all": the next days'); a week: each day from today on with its blocks, as "Show all" does."""
        box = Card()
        box.setObjectName("blocks")
        settings = planner.make_settings(self.config)
        sides = []
        if later:
            more = small_button(t("blocks_show_less") if self.show_all else t("blocks_show_all"),
                                "" if self.show_all else "chevron-down")
            more.setObjectName("show_all_blocks")
            more.setToolTip(t("blocks_show_all_tip"))
            more.clicked.connect(self._toggle_show_all)
            sides.append(more)
        box.layout().addLayout(self._title_row(t("blocks_title"), *sides))
        # Under the title (the column is narrow): how long a block and its break are.
        box.layout().addWidget(muted(t("blocks_caption", block=settings.block, pause=settings.pause), "small"))
        line = self._continue_line(where, last, today)
        if line is not None:
            box.layout().addWidget(line)
        if self.span == 1:
            for offset in range((end - first).days + 1):
                day = first + timedelta(days=offset)
                if day < today:   # the days before today are over
                    continue
                blocks = [block for block in self.blocks if block.day == day]
                box.layout().addSpacing(theme.size("space-xs"))
                box.layout().addWidget(day_header(day, today, kinds.get(day), len(blocks)))
                if blocks:
                    box.layout().addLayout(self._tiles(blocks))
                else:
                    box.layout().addWidget(muted(t("no_block_day"), "small"))
            box.layout().addStretch()
            return box
        if self.blocks:
            box.layout().addLayout(self._tiles(self.blocks))
        else:
            kind = kinds[first].kind
            if first > today:
                text = {"off": t("blocks_day_off_then"), "rest": t("blocks_rest_then")}.get(kind, t("blocks_none_day"))
                title = t("no_blocks_title_then")
            else:
                title = t("no_blocks_title")
                if kind == "off":
                    text = t("blocks_day_off")
                elif kind == "rest":
                    text = t("blocks_rest")
                else:
                    text = t("blocks_over") if later else t("blocks_nothing")
            box.layout().addWidget(empty_state("moon" if kind in ("off", "rest") else "clock", title, text))
        if self.show_all:
            for each_day in sorted({block.day for block in later}):
                blocks = [block for block in later if block.day == each_day]
                top = QHBoxLayout()
                when = long_date(each_day)
                top.addWidget(label(i18n.facts(t("state_tomorrow"), when) if each_day == today + timedelta(days=1)
                                    else when, "strong", wrap=False))
                top.addStretch()
                top.addWidget(muted(t("blocks_count", count=len(blocks)), "small"))
                box.layout().addSpacing(theme.size("space-sm"))
                box.layout().addLayout(top)
                box.layout().addLayout(self._tiles(blocks))
        box.layout().addStretch()
        return box

    def _tiles(self, blocks: list) -> FlowLayout:
        """Blocks as tiles side by side; a click shows the block's details (H4)."""
        tiles = FlowLayout(spacing=theme.size("space-md"))
        today = self.clock().date()
        for block in blocks:
            tile = BlockTile(block)
            clock = planner.clock(block.start)
            # Today's blocks by their time; in the week and the next days, with their day.
            tile.setObjectName(f"block:{clock}" if block.day == today and self.span == 0
                               else f"block:{block.day.isoformat()}:{clock}")
            tile.clicked.connect(partial(self.show_block, block))
            tiles.addWidget(tile)
        return tiles

    def _toggle_show_all(self) -> None:
        self.show_all = not self.show_all
        self.refresh()

    def _continue_line(self, where: tuple | None, last: tuple | None, today: date) -> QFrame | None:
        """K25: "Where you stopped: TeleInfo · Cours 7 … · page 3" with "Continue"; None when nothing is left to
        continue (nothing studied yet, or every lecture studied)."""
        if where is None or where[0] is None:
            return None
        point, name, color, _key, _with_cards = where
        line = QFrame()
        line.setObjectName("continue_line")
        line.setProperty("role", "continue_line")
        row = QHBoxLayout(line)
        space = theme.size("space-sm")
        row.setContentsMargins(space, space // 2, space // 2, space // 2)
        row.setSpacing(space)
        row.addWidget(dot_label(color))
        days = (today - date.fromisoformat(last[1][:10])).days
        when = (t("last_study_today") if days <= 0 else t("last_study_yesterday") if days == 1
                else t("last_study_days", days=days))
        # One line: shortened with "…" when the column is narrow (all of it under the mouse).
        place = ElidedLabel(t("where_line", place=i18n.facts(name, self._place(point))))
        place.setProperty("role", "small")
        line.setToolTip(i18n.lines(place.full_text, when))
        row.addWidget(place, stretch=1)
        go = small_button(t("continue_button"), "play")
        go.setObjectName("where_continue")
        go.clicked.connect(partial(self.continue_requested.emit, point.row["id"],
                                   point.section["id"] if point.section is not None else 0, point.page))
        row.addWidget(go, alignment=Qt.AlignmentFlag.AlignVCenter)
        return line

    @staticmethod
    def _place(point: progress_store.ContinuePoint) -> str:
        """"Cours 1 - Base… · page 3", or "Cours A02 · Section 2 of 5", as on the subject page."""
        name = study_store.name_of(point.row)
        if point.page:
            return i18n.facts(name, t("results_page", page=point.page))
        if point.section is not None:
            return i18n.facts(name, t("section_position", number=point.number, count=point.count))
        return name

    def _exams_card(self, exams: list, today: date) -> Card:
        """The exams in their revision days, each with its revision plan (exam mode, 12d)."""
        box = Card()
        box.setObjectName("exams")
        box.layout().addLayout(self._title_row(t("exams_soon_title")))
        for item in exams:
            row = QHBoxLayout()
            texts = QVBoxLayout()
            texts.setSpacing(0)
            texts.addWidget(label(item.title, "strong"))
            texts.addWidget(muted(i18n.facts(item.subject, next_date_text(item.kind, item.due_date, today)), "small"))
            row.addLayout(texts, stretch=1)
            button = small_button(t("revision_plan"), "graduation-cap")
            button.setObjectName(f"exam:{item.key}")
            button.clicked.connect(partial(self.exam_requested.emit, item))
            row.addWidget(button, alignment=Qt.AlignmentFlag.AlignTop)
            box.layout().addLayout(row)
        return box

    def _dates_card(self, dates: list, month_dates: list, today: date, month: date) -> Card:
        """The dates in the big place, as a list or on a month (N4). K17: the list is about its first 4 rows high; the
        others are reached with the wheel inside it (at its end the wheel goes on scrolling the page), and a quiet "+6
        more ↓" says they are there."""
        box = Card()
        box.setObjectName("dates")
        switch = ViewSwitch(self.dates_view, "today_view")
        switch.chosen.connect(self.set_dates_view)
        more = small_button(t("all_dates"), "calendar")
        more.setObjectName("all_dates")
        more.clicked.connect(self.dates_requested)
        box.layout().addLayout(self._title_row(t("upcoming_title") if self.span == 0 else t("week_dates_title"),
                                               switch, more))
        if self.dates_view == "month":
            view = MonthView(max_tags=2)
            view.setObjectName("today_month")
            calendar = planner.Calendar.from_db(self.conn, planner.make_settings(self.config))
            view.set_dates(month_dates, today, shading(calendar), month)
            view.day_clicked.connect(self.day_requested)
            view.month_changed.connect(self._month_moved)
            box.layout().addWidget(view)
            return box
        if not dates:
            box.layout().addWidget(muted(t("empty_dates_title") if self.span == 0 else t("week_dates_empty")))
        rows = PeekList(DATES_SEEN, box.layout().spacing())
        rows.setObjectName("dates_list")
        box.layout().addWidget(rows)
        for item in dates:
            # H4: its "done" box first (as on the Activities page); a ticked date stays, green,
            # and the others are red until you tick them.
            line = QFrame()
            line.setObjectName(f"today_date:{item.key}")
            line.setProperty("role", "date_line")
            line.setProperty("state", "done" if item.done else "to_do" if item.tickable else "")
            row = QHBoxLayout(line)
            space = theme.size("space-sm")
            row.setContentsMargins(space, space, space, space)
            row.setSpacing(theme.size("space-md"))
            if item.tickable:
                done = hand(QCheckBox())
                done.setObjectName("date_done")
                done.setChecked(item.done)
                done.setToolTip(t("done_check"))
                done.toggled.connect(partial(self.date_done.emit, item))
                row.addWidget(done)
            row.addWidget(DateTile(item.due_date))
            texts = QVBoxLayout()
            texts.setSpacing(0)
            texts.addWidget(label(item.title, "strong"))
            texts.addWidget(muted(item.subject, "small"))
            row.addLayout(texts, stretch=1)
            tag = state_tag(item, today)
            if tag is not None:
                row.addWidget(tag, alignment=Qt.AlignmentFlag.AlignTop)
            rows.lines.addWidget(line)
        if len(dates) > DATES_SEEN:
            hidden = muted(t("dates_more", count=len(dates) - DATES_SEEN), "small")
            hidden.setObjectName("dates_more")
            bar = rows.verticalScrollBar()
            # At the end of the list it says nothing more.
            bar.valueChanged.connect(lambda value: hidden.setVisible(value < bar.maximum()))
            box.layout().addWidget(hidden)
        return box

    def _reviews_card(self, reviews: tuple[int, bool], today: date) -> Card:
        """The day's reviews, or the week's (O20); "Practise" only for today's."""
        count, now = reviews
        first, _last = self.shown_days(today)
        box = Card()
        box.setObjectName("reviews")
        if self.span == 1:
            title = t("reviews_week_title")
        else:
            title = t("reviews_title") if first == today else t("reviews_day_title",
                                                                 date=local_date(first, "ddd d MMM"))
        box.layout().addLayout(self._title_row(title))
        if not count:
            box.layout().addWidget(muted(t("reviews_none") if now and self.span == 0 else t("reviews_none_then")))
            return box
        row = QHBoxLayout()
        exact = self.span == 0 and first == today
        row.addWidget(label(t("reviews_due", count=count) if exact else t("reviews_about", count=count)), stretch=1)
        if now:
            start = small_button(t("practise"), "layers")
            start.setObjectName("start_reviews")
            start.clicked.connect(self.reviews_requested)
            row.addWidget(start)
        box.layout().addLayout(row)
        return box

    def _subjects_part(self, subjects: list[tuple], today: date) -> QWidget:
        part = QWidget()
        layout = QVBoxLayout(part)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.size("space-md"))
        layout.addWidget(label(t("nav_subjects"), "card_title"))
        cards = QGridLayout()
        cards.setSpacing(theme.size("space-lg"))
        for column in range(CARDS_PER_ROW):
            cards.setColumnStretch(column, 1)
        for number, (name, color, percent, kind, due) in enumerate(subjects):
            box = Card(clickable=True)
            box.setObjectName(f"today_subject:{name}")
            box.clicked.connect(partial(self.subject_requested.emit, name))
            top = QHBoxLayout()
            top.setSpacing(theme.size("space-sm"))
            top.addWidget(SubjectChip(color))
            title = ElidedLabel(name)   # O24: a long name never makes the page scroll sideways
            title.setProperty("role", "strong")
            top.addWidget(title, stretch=1)
            top.addWidget(label(t("percent_value", value=percent or 0), "card_title", wrap=False))
            box.layout().addLayout(top)
            box.layout().addWidget(progress_bar(percent or 0, color, name=f"today:{name}"))
            box.layout().addWidget(muted(next_date_text(kind, due, today), "small"))
            cards.addWidget(box, number // CARDS_PER_ROW, number % CARDS_PER_ROW)
        if not subjects:
            layout.addWidget(muted(t("subjects_empty")))
        layout.addLayout(cards)
        return part

    # ----- your actions -----

    def set_dates_view(self, key: str) -> None:
        """N4: "List | Month" on the dates card, kept until you switch back."""
        self.dates_views["today"] = view_of(key)
        if self.keep is not None:
            self.keep(("dates_view", "today"), self.dates_views["today"])
        self.refresh()

    def _month_moved(self, month: date) -> None:
        """N4: the card's month arrows."""
        self.month_shown = month
        self.refresh()

    def show_block(self, block: planner.Block) -> None:
        """A block was clicked (H4; it started the timer at once): what it holds, its time and why
        it is planned, with "Start the timer" and "Open the lecture" (a practice block: "Practise";
        an old exam: "Open the exam")."""
        if not block.pieces:
            return
        work, piece, _ = block.pieces[0]
        day = "" if block.day == self.clock().date() else long_date(block.day)
        text = i18n.facts(work.row["subject"], day, f"{planner.clock(block.start)} – {planner.clock(block.end)}")
        details = i18n.lines(*block_lines(block), aim_text(work))
        main = {"practice": ("start", t("practise"), True),
                "old_exam": ("start", t("block_open_exam"), True)}.get(
            work.kind, ("start", t("block_start_timer"), True))
        buttons = [main]
        if work.kind != "old_exam":
            buttons.append(("open", t("block_open_lecture"), False))
        buttons.append(("close", t("close"), False))
        answer = question(self, t("block_details_title"), text, details, buttons, safe="start", escape="close",
                          icon="clock")
        if answer == "start":
            self.start_block(block)
        elif answer == "open":
            self.continue_requested.emit(work.row["id"], piece.section["id"] if piece.section is not None else 0, 0)

    def start_block(self, block: planner.Block) -> None:
        """"Start the timer" in a block's details, or "Start" on its pop-up card: the focus timer on
        its first section. Before an exam (12d), a practice block starts the lecture's questions and
        an old exam opens its page."""
        if not block.pieces:
            return
        work, piece, _ = block.pieces[0]
        if work.kind == "practice":
            self.practice_requested.emit(work.row["id"], 0)
        elif work.kind == "old_exam":
            self.document_requested.emit(work.row["id"])
        elif self.progress_control is not None:
            self.progress_control.start_timer(work.row, piece.section)

    # ----- R7: "You are behind" -----

    @property
    def behind_folded(self) -> bool:
        return bool(self.behind_settings.get("folded"))

    def fold_behind(self, folded: bool) -> None:
        """"Fold" (the box in one line) or "Show": kept in config.json until you change it."""
        self.behind_settings["folded"] = folded
        if self.keep is not None:
            self.keep(("behind", "folded"), folded)
        self.refresh()

    def show_all_behind(self, show_all: bool) -> None:
        self.behind_all = show_all
        self.refresh()

    def behind_done(self, work: planner.Work) -> None:
        """"Done": a TP's hand-in is ticked done (H4, with the dates' own "Undo"); else the document counts as studied
        before the app (F3: the user's answer of round 2)."""
        if work.hand_in is not None:
            self.date_done.emit(work.hand_in, True)
            return
        if self.progress_control is None:
            return
        file_id = work.row["id"]
        self.progress_control.studied_before(file_id, True)
        self.refresh()
        self.undoable.emit(t("toast_behind_studied", name=study_store.name_of(work.row)),
                           partial(self._undo_studied, file_id))

    def _undo_studied(self, file_id: int) -> None:
        self.progress_control.studied_before(file_id, False)
        self.refresh()

    def hide_behind(self, work: planner.Work, until: date | None) -> None:
        """"Hide": the row until that day (its last day hidden), or (None) "Do not plan it": the document leaves the
        plan until "Plan it again" on its page."""
        moment = self.clock()
        file_id, name = work.row["id"], study_store.name_of(work.row)
        before = planner.hide(self.conn, file_id, until, moment)
        self.refresh()
        if until is None:
            self.plan_changed.emit()
            text = t("toast_behind_never", name=name)
        elif until <= moment.date():
            text = t("toast_behind_today", name=name)
        else:
            text = t("toast_behind_until", name=name, date=local_date(until, "ddd d MMM"))
        self.undoable.emit(text, partial(self._unhide, file_id, before))

    def _unhide(self, file_id: int, before: tuple | None) -> None:
        planner.restore_hidden(self.conn, file_id, before)
        self.refresh()
        self.plan_changed.emit()

    def _set_day_off(self, off: bool) -> None:
        """"Day off" for the day shown (the user's answer of stage 6; in the week: today)."""
        today = self.clock().date()
        day = self.shown_days(today)[0] if self.span == 0 else today
        planner.set_day_off(self.conn, day, off)
        self.refresh()
        if day == today:
            self.done.emit(t("toast_day_off") if off else t("toast_day_on"))
        else:
            when = local_date(day, "ddd d MMM")
            self.done.emit(t("toast_day_off_then", date=when) if off else t("toast_day_on_then", date=when))

    @staticmethod
    def ask(dialog: QDialog) -> bool:
        """Show a window and wait for its answer (the tests answer it themselves)."""
        return dialog.exec() == QDialog.DialogCode.Accepted

    def add_vacation(self) -> None:
        today = self.clock().date()
        first = self.shown_days(today)[0]
        dialog = VacationDialog(self.conn, max(first, today), self)
        try:
            if not self.ask(dialog):
                return
            first, last = dialog.save()
        finally:
            done_with(dialog)   # P43
        self.refresh()
        self.done.emit(t("toast_vacation", first=local_date(first, "d MMM"), last=local_date(last, "d MMM")))

    def delete_vacation(self, vacation_id: int) -> None:
        planner.delete_vacation(self.conn, vacation_id)
        self.refresh()
        self.done.emit(t("toast_vacation_deleted"))
