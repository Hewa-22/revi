"""
The page of one subject (Stage 8), as cards since N1 (stage 7, look A: docs/design/proposals/look-a-weeks-as-cards.png):
  - a white header card: the ring of what you studied, the name and its facts, the next date and "Review hard parts"
    as small buttons, and "Continue", which goes on where you stopped (progress_store.continue_point);
  - the weeks as small cards in a row (the name, a bar, "✓ done", "now" or the %), then the files in no week as
    cards at the row's end (Lectures, Exercises and TP, Exams, Course information, Not analyzed yet);
  - the chosen week: its lectures as cards, two in a row, each with its exercises inside it (study_store.
    lecture_cards: by their number; the others in "Exercises of this week"), then its other files; "Review hard
    parts" shows the subject's hard parts there instead;
  - beside it, the subject's dates (R2: what is still to do first; "Done" and "Past" closed).
The page remembers the week or group you looked at last in each subject while the app runs (the first time: the
newest week). Clicking a document opens its lecture page. A subject's marks are on the Marks page (N1).
"""
import sqlite3
from datetime import date
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from app import dates_store, i18n, planner, progress_store, study, study_store
from app.analysis import FRENCH_TERMS
from app.i18n import t
from app.ui import motion
from app.ui.boards import MAIN, SIDE, CardGrid, TrackBoard
from app.ui.date_rows import compact_date_row, group_toggle, local_date, next_date_text
from app.ui.focus_timer import timer_tip
from app.ui.layout_edit import LayoutEditor, layout_buttons, show_editing
from app.ui.progress_control import reason_text
from app.ui.theme import theme
from app.ui.two_panes import FlowLayout, chip, empty_state, hint_row, label, muted
from app.ui.week_cards import DocumentCard, ExerciseLine, WeekCard
from app.ui.widgets import (Card, ElidedLabel, KindChip, ProgressRing, VerticalScroll, clear_layout, hand, help_button,
                            hold_scroll, icon_button, progress_bar, push_button, side_margins, small_button)

# The key of the subject's hard parts, shown in the week's place ("Review hard parts", N1).
HARD = "hard"
# N2: the page's two cards in their original layout: the opened week, and the Dates card beside it (it may hide).
SUBJECT_CARDS = [("week", MAIN), ("dates", SIDE)]
# The colour of each state's tag on a card (theme.qss: QLabel[role="chip"][tone=...]).
STATE_TONES = {"new": "fresh", "started": "check", "done": "done"}


class SubjectHeader(Card):
    """N1: the page's header, a white card: `lead` (the ring), the title with a line of facts and a line of small
    buttons (`tags`), and `side` (the page's main button)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("subject_header")
        self.heading = label("", "header_title")
        self.meta_label = label("", "muted")
        self.lead = QHBoxLayout()
        self.tags = FlowLayout(spacing=theme.size("space-sm"))
        self.side = QVBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(theme.size("space-xs"))
        titles.addWidget(self.heading)
        titles.addWidget(self.meta_label)
        titles.addLayout(self.tags)
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-lg"))
        row.addLayout(self.lead)
        row.addLayout(titles, stretch=1)
        row.addLayout(self.side)
        space = theme.size("space-xl")
        self.layout().setContentsMargins(space, theme.size("space-lg"), space, theme.size("space-lg"))
        self.layout().addLayout(row)

    def set_lead(self, widget: QWidget | None) -> None:
        clear_layout(self.lead)
        if widget is not None:
            self.lead.addWidget(widget, alignment=Qt.AlignmentFlag.AlignVCenter)

    def set_side(self, widget: QWidget | None) -> None:
        clear_layout(self.side)
        if widget is not None:
            self.side.addWidget(widget, alignment=Qt.AlignmentFlag.AlignVCenter)

    def set_tags(self, widgets: list) -> None:
        clear_layout(self.tags)
        for widget in widgets:
            self.tags.addWidget(widget)


class ContinueButton(QPushButton):
    """N1: "▷ Continue · <where>", the header's main button: one line, at most @continue-max-width, shortened with
    "…" where it does not fit (all of it under the mouse). Never the default button."""

    def __init__(self, words: str, parent=None):
        super().__init__(parent)
        hand(self)
        self.setProperty("role", "primary")
        self.setObjectName("continue")
        self.setAutoDefault(False)
        self.words = words
        icon = QLabel()
        size = theme.size("icon-size")
        icon.setPixmap(theme.icon("play", "on-accent").pixmap(QSize(size, size), self.devicePixelRatioF()))
        self.text_label = ElidedLabel(words)
        self.text_label.setProperty("role", "on_accent")
        row = QHBoxLayout(self)
        row.setContentsMargins(theme.size("space-lg"), 0, theme.size("space-lg"), 0)
        row.setSpacing(theme.size("space-sm"))
        row.addWidget(icon)
        row.addWidget(self.text_label, stretch=1)
        for part in (icon, self.text_label):
            # Clicks go through the texts to the button.
            part.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setMaximumWidth(theme.size("continue-max-width"))
        # A narrow window shortens it (the whole page got as wide as its whole text).
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def text(self) -> str:
        return self.words

    def _width(self, words: str) -> int:
        margins = self.layout().contentsMargins()
        self.text_label.ensurePolished()
        return (margins.left() + theme.size("icon-size") + self.layout().spacing() + margins.right() + 2
                + self.text_label.fontMetrics().horizontalAdvance(words))

    def sizeHint(self) -> QSize:
        return QSize(min(self._width(self.words), self.maximumWidth()), super().sizeHint().height())

    def minimumSizeHint(self) -> QSize:
        # At least its first word: "Continue …".
        return QSize(min(self._width(self.words.split(" ")[0] + " …"), self.maximumWidth()),
                     super().minimumSizeHint().height())


class SubjectPage(QWidget):
    """One subject: a header, its weeks as cards, the chosen week's documents as cards, and its dates beside them."""

    document_opened = Signal(int)   # a document was clicked: its file id
    back_requested = Signal()       # "← Subjects"
    files_requested = Signal(str)   # "All files": the Files page for this subject
    # A hard part's "Open" or "Explain" (Stage 9): (file id, section id, "" or the language).
    section_opened = Signal(int, int, str)
    # "Continue" in the header or on a card (part D2): (file id, section id or 0, page or 0).
    continue_requested = Signal(int, int, int)
    # "Practise" on a card (part D2): (file id, 0 = all the questions of the lecture).
    practice_requested = Signal(int, int)
    # The "In the plan" switch changed (Stage 12b): the Today page follows.
    plan_changed = Signal()
    delete_requested = Signal(str)       # "Delete subject" (2026-11-18): the main window asks, then deletes
    file_delete_requested = Signal(int)  # a card's "Delete": its file id
    already_requested = Signal(str)      # "Already studied…" (F3): the main window opens the window
    old_exams_requested = Signal(str)    # O13, "Add old exams…" in the "Exams" card: the subject's name
    # The header's date tag when the next date is an exam or test: exam mode (12d).
    exam_requested = Signal(object)

    def __init__(self, conn: sqlite3.Connection, analysis_control, show_translation: bool, parent=None,
                 etudes: Path | None = None, dates_control=None, progress_control=None, practice_control=None,
                 layouts: dict | None = None):
        """`layouts`: config.json's "layouts" (N2: where the week and the Dates card go)."""
        super().__init__(parent)
        self.conn = conn
        self.analysis = analysis_control
        self.show_translation = show_translation
        self.etudes = etudes
        self.dates_control = dates_control
        self.progress_control = progress_control  # the focus timer of a card (part D2)
        self.practice = practice_control          # which lectures have practice questions
        self.subject = ""
        self.subject_id = 0
        self.color = 0
        self.weeks = True                     # J5: the units are weeks (else "parts")
        self.dates: list[dates_store.Item] = []  # its dates (Stage 8b)
        self.dates_open = {"done": False, "past": False}   # R2: the closed groups of the Dates card
        self.ticked_now: set[str] = set()     # R2: dates ticked while you look: they stay in place, green
        self.groups: list[study_store.PageGroup] = []
        self.packs: dict[str, str] = {}       # sha256 -> "ready" / "later"
        self.reading: dict[int, int] = {}     # file id -> the page you reached
        self.studied: dict[int, tuple] = {}   # file id -> (sections studied, all) (Stage 9)
        self.hard: list[tuple] = []           # its hard parts: (lecture, section, reasons)
        self.states: dict[int, str] = {}      # file id -> "done", "started", "new" or "" (part D2)
        self.with_cards: set[int] = set()     # the files that have practice questions
        self.point: progress_store.ContinuePoint | None = None  # where "Continue" goes
        self.current_key = ""                 # the week or group shown now
        self.week_cards: dict[str, WeekCard] = {}
        self._shown = None  # what the page shows now: it is only rebuilt when it changes
        # The week or group you looked at last in each subject (until the app closes).
        self.chosen: dict[str, str] = {}

        # The top line: "← Subjects", then the page's quiet buttons and its "?" on the other side.
        self.back_button = push_button(t("back_subjects"), "crumb")
        self.back_button.clicked.connect(self.back_requested)
        # Stage 12b: a subject switched off gets no study blocks (the sample files, a subject you only follow).
        self.plan_box = hand(QCheckBox(t("in_plan")))
        self.plan_box.setObjectName("in_plan")
        self.plan_box.setToolTip(t("in_plan_tip"))
        self.plan_box.toggled.connect(self._set_in_plan)
        files_button = small_button(t("subject_all_files"), "list")
        files_button.clicked.connect(lambda: self.files_requested.emit(self.subject))
        already_button = small_button(t("already_button"), "check")
        already_button.setObjectName("already_studied")
        already_button.setToolTip(t("already_button_tip"))
        already_button.clicked.connect(lambda: self.already_requested.emit(self.subject))
        delete_button = small_button(t("delete_subject"), "trash")
        delete_button.setObjectName("delete_subject")
        delete_button.clicked.connect(lambda: self.delete_requested.emit(self.subject))
        # N2: "Edit layout": the Dates card beside the week, under it or hidden; the week one column, two or all.
        self.edit_button, self.original_button = layout_buttons(self.edit_layout)
        # O24: the buttons go on to a second line when the window is narrow.
        self.actions = FlowLayout(spacing=theme.size("space-sm"), one_line=True)
        for widget in (self.plan_box, files_button, already_button, delete_button, self.edit_button,
                       self.original_button):
            self.actions.addWidget(widget)
        self.help = help_button(t("page_help_subject_cards"), "page_help")   # M2
        crumbs = QHBoxLayout()
        side_margins(crumbs)
        crumbs.setSpacing(theme.size("space-sm"))
        crumbs.addWidget(self.back_button, alignment=Qt.AlignmentFlag.AlignTop)
        crumbs.addStretch()
        crumbs.addLayout(self.actions)
        crumbs.addWidget(self.help, alignment=Qt.AlignmentFlag.AlignTop)

        # Everything under it scrolls as one page: the header, the weeks, the chosen week and the dates.
        holder = QWidget()
        column = QVBoxLayout(holder)
        side_margins(column, bottom=theme.size("space-xl"))
        column.setSpacing(theme.size("space-lg"))
        self.header = SubjectHeader()
        self.heading = self.header.heading
        self.meta_label = self.header.meta_label
        column.addWidget(self.header)
        self.problem_label = label("", "error")
        self.problem_label.hide()
        column.addWidget(self.problem_label)
        # J3: one line that says how the page is divided.
        self.guide_label = muted("", "small")
        self.guide_label.setObjectName("page_guide")
        column.addWidget(self.guide_label)
        self.weeks_row = FlowLayout(spacing=theme.size("space-md"))
        column.addLayout(self.weeks_row)
        self.group_area = QWidget()
        self.group_area.setObjectName("group_area")
        self.group_layout = QVBoxLayout(self.group_area)
        self.group_layout.setContentsMargins(0, 0, 0, 0)
        self.group_layout.setSpacing(theme.size("space-md"))
        self.dates_card = Card()
        self.dates_card.setObjectName("dates_card")
        self.board = TrackBoard(spacing=theme.size("space-xl"))
        self.layout_editor = LayoutEditor("subject", self.board, SUBJECT_CARDS, {"dates"}, layouts, self)
        self.layout_editor.place({"week": self.group_area, "dates": self.dates_card})
        self.original_button.clicked.connect(self.layout_editor.reset)
        column.addLayout(self.board)
        column.addStretch()
        self.scroll = VerticalScroll(holder)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.size("space-md"), 0, 0)
        layout.setSpacing(theme.size("space-md"))
        layout.addLayout(crumbs)
        layout.addWidget(self.scroll, stretch=1)

    def show_subject(self, name: str) -> None:
        if name != self.subject:
            self.ticked_now = set()
            self.current_key = ""
            self.scroll.verticalScrollBar().setValue(0)
        self.subject = name
        self._shown = None
        self.refresh()

    def show_problem(self, text: str) -> None:
        self.problem_label.setText(text)
        self.problem_label.setVisible(bool(text))

    def hideEvent(self, event) -> None:
        # R2: you left the page (not a window that was minimized): the dates ticked meanwhile go into "Done".
        super().hideEvent(event)
        if not event.spontaneous() and self.ticked_now:
            self.ticked_now = set()
            self._shown = None

    def refresh(self) -> None:
        """Rebuild the page when what it shows changed."""
        if not self.subject:
            return
        rows = study_store.documents(self.conn, self.subject)
        ids = [row["id"] for row in rows]
        provider = self.analysis.provider.name
        # C2e: one query for the lectures' packs and one for the PDFs' pages, not one for each.
        packs = study_store.pack_statuses(self.conn, [row["sha256"] for row in rows if row["document_type"] == "cours"],
                                          provider)
        reading = study_store.reading_pages(self.conn, [row["id"] for row in rows
                                                        if row["rel_path"].lower().endswith(".pdf")])
        found = self.conn.execute("SELECT id, COALESCE(color, 0) AS color, in_plan FROM subjects WHERE name = ?",
                                  (self.subject,)).fetchone()
        self.subject_id = found["id"] if found else 0
        color = found["color"] if found else 0
        self.plan_box.blockSignals(True)
        self.plan_box.setChecked(bool(found["in_plan"]) if found else True)
        self.plan_box.blockSignals(False)
        dates = dates_store.deadline_items(self.conn, self.subject_id, include_removed=True) if self.subject_id else []
        studied = progress_store.document_progress(self.conn, ids)
        seconds = progress_store.document_seconds(self.conn, ids)
        hard = progress_store.hard_parts(self.conn, self.subject)
        numbers = progress_store.subject_progress(self.conn, self.subject_id) if self.subject_id else None
        point = progress_store.continue_point(self.conn, rows)
        with_cards = self.practice.files_with_cards(self.subject_id) if self.practice is not None else set()
        today = date.today()
        # The day the subject's first files were found: a file found later, in the last days, is "new".
        since = min((row["first_seen"] for row in rows), default="")
        states = {row["id"]: progress_store.document_state(
            row, *studied.get(row["id"], (0, 0)), seconds.get(row["id"], 0), reading.get(row["id"]), today, since)
            for row in rows}
        shown = (theme.current().mode, i18n.LANGUAGE, self.subject, color, today, tuple(self.dates_open.items()),
                 tuple(sorted(self.ticked_now)), tuple(
            (row["id"], row["rel_path"], row["display_name"], row["name_translated"], row["document_type"],
             row["section_count"], row["minutes"], row["difficulty"], row["subject_color"],
             packs.get(row["sha256"], ""), reading.get(row["id"]), states[row["id"]]) for row in rows), tuple(
            (item.key, item.title, item.kind, item.due_date, item.due_time, item.to_check, item.done, item.removed)
            for item in dates), tuple(sorted(studied.items())),
            tuple((section["id"], tuple(reasons)) for _row, section, reasons in hard),
            (numbers.percent, round(numbers.speed, 1) if numbers and numbers.speed else None) if numbers else None,
            (point.row["id"], point.section["id"] if point.section is not None else 0, point.number, point.count,
             point.page, point.started) if point else None,
            tuple(sorted(with_cards)))
        if shown == self._shown:
            return
        self._shown = shown
        self.packs, self.reading, self.dates, self.studied, self.hard = packs, reading, dates, studied, hard
        self.states, self.with_cards, self.point, self.color = states, with_cards, point, color
        self.groups = study_store.page_groups(rows)
        if rows and not any(group.kind == "exams" for group in self.groups):
            # O13: the "Exams" card is always there: "Add old exams…" is in it.
            place = next((index for index, group in enumerate(self.groups) if group.kind in ("info", "waiting")),
                         len(self.groups))
            self.groups.insert(place, study_store.PageGroup("exams"))

        # The header: the ring, the name, the facts, the next date, the hard parts, "Continue".
        percent = numbers.percent if numbers else None
        ring = ProgressRing(percent, color, t("percent_value", value=percent or 0), name=f"ring:{self.subject}")
        ring.setObjectName("studied_ring")
        ring.setToolTip(t("subject_studied", percent=percent or 0))
        self.header.set_lead(ring)
        self.heading.setText(self.subject)
        minutes = sum(row["minutes"] or 0 for row in rows)
        files = (t("subject_meta", count=len(rows), time=study_time(minutes)) if minutes
                 else t("subject_files", count=len(rows)))
        # Your speed (Stage 9), after 1 hour of study time.
        speed = t("speed_line", factor=f"{numbers.speed:.1f}") if numbers and numbers.speed else ""
        self.meta_label.setText(i18n.facts(files, speed))
        self.header.set_tags(self._header_tags(today))
        self.header.set_side(self._continue_button(percent))

        # The weeks' row, then the files in no week at its end.
        units = [group for group in self.groups if group.kind == "unit"]
        self.weeks = study_store.units_are_weeks([group.label for group in units])
        self.guide_label.setText(t("subject_guide_cards_weeks" if self.weeks else "subject_guide_cards_parts"))
        self.guide_label.setVisible(bool(units))
        self._fill_weeks()
        self._fill_dates(today)
        keys = [group.key for group in self.groups] + ([HARD] if self.hard else [])
        key = self.chosen.get(self.subject, "")
        if key not in keys:
            # The first time: the newest week (probably this week's lessons), else the first group with files (O13:
            # an empty "Exams" only holds "Add old exams…").
            key = units[-1].key if units else next((group.key for group in self.groups if group.rows),
                                                   self.groups[0].key if self.groups else "")
        self._mark_chosen(key)
        self._show_group(key)

    def edit_layout(self, editing: bool) -> None:
        """N2: "Edit layout" (a second click: "Done")."""
        self.layout_editor.set_editing(editing)
        show_editing(self.edit_button, self.original_button, editing)

    def choose(self, key: str) -> None:
        """You chose a week, a group or "Review hard parts": show it, and remember it."""
        self.chosen[self.subject] = key
        self._mark_chosen(key)
        if key != self.current_key:
            # Only on your click, never on a refresh: what you chose fades in.
            motion.cross_fade(self.group_area, partial(self._show_group, key))

    def _mark_chosen(self, key: str) -> None:
        for card in self.week_cards.values():
            card.set_chosen(card.key == key)

    def group_name(self, group: study_store.PageGroup) -> str:
        """"A03", or "Lectures", "Course information"..."""
        return group.label if group.kind == "unit" else t("group_" + group.kind)

    # ----- the header -----

    def _header_tags(self, today: date) -> list:
        """The next date of the subject, as a small button (an exam's: its revision plan), and "Review hard parts"."""
        tags = []
        coming = [item for item in self.dates if not item.removed
                  and dates_store.status(item, today)[0] in ("today", "tomorrow", "soon")]
        if coming:
            item = coming[0]
            day = local_date(date.fromisoformat(item.due_date), "ddd d MMM")
            button = self._tag(i18n.facts(next_date_text(item.kind, item.due_date, today), day, item.due_time),
                               "calendar", "next_date")
            button.setToolTip(item.title)
            if item.kind in planner.EXAM_KINDS:
                button.clicked.connect(partial(self.exam_requested.emit, item))  # exam mode (12d)
            else:
                button.clicked.connect(self.show_dates)
            tags.append(button)
        if self.hard:
            button = self._tag(t("subject_review_hard", count=len(self.hard)), "target", "review_hard")
            button.setToolTip(t("hard_intro"))
            button.clicked.connect(partial(self.choose, HARD))
            tags.append(button)
        return tags

    @staticmethod
    def _tag(text: str, icon: str, name: str):
        button = push_button(text, "header_tag")
        button.setObjectName(name)
        theme.set_icon(button, icon)
        size = theme.size("icon-size-small")
        button.setIconSize(QSize(size, size))
        return button

    def show_dates(self) -> None:
        """The header's next date: the Dates card comes into view (under the week in a narrow window)."""
        QTimer.singleShot(0, partial(self.scroll.ensureWidgetVisible, self.dates_card))

    def _continue_button(self, percent: int | None) -> QWidget | None:
        """"Continue · <where>" (or "Start"), shortened with "…" (all of it under the mouse). Everything studied: a few
        words instead. Nothing to study yet: nothing."""
        point = self.point
        if point is None:
            if percent == 100:
                return label(t("all_studied"), "header_done", wrap=False)
            return None
        name = study_store.name_of(point.row)
        if point.page:
            where = i18n.facts(name, t("results_page", page=point.page))
        elif point.section is not None and point.started:
            where = i18n.facts(name, t("section_position", number=point.number, count=point.count))
        else:
            where = name
        words = i18n.facts(t("continue_button") if point.started else t("start_button"), where)
        button = ContinueButton(words)
        button.setToolTip(i18n.lines(words, point.section["title_fr"] if point.section is not None else ""))
        button.clicked.connect(partial(self._go, point))
        return button

    def _go(self, point: progress_store.ContinuePoint) -> None:
        self.continue_requested.emit(point.row["id"], point.section["id"] if point.section is not None else 0,
                                     point.page)

    # ----- the weeks' row -----

    def _group_numbers(self, group: study_store.PageGroup) -> tuple[int, int]:
        """(sections studied, sections) of a week's lectures (Stage 9); a week without a lecture: of its documents."""
        counts = {row["id"]: self.studied.get(row["id"], (0, 0)) for row in group.rows}
        lectures = [counts[row["id"]] for row in group.rows if row["document_type"] == "cours" and counts[row["id"]][1]]
        to_study = lectures or [count for count in counts.values() if count[1]]
        return sum(done for done, _all in to_study), sum(total for _done, total in to_study)

    def _all_studied(self, group: study_store.PageGroup) -> bool:
        """Is every section of the week's lectures studied? (Stage 9)"""
        done, total = self._group_numbers(group)
        return bool(total) and done == total

    def _unit_state(self, group: study_store.PageGroup) -> str:
        """A week: "done" (all its lecture sections studied), "started" (something in one of its documents), or ""."""
        if self._all_studied(group):
            return "done"
        if any(self.states.get(row["id"]) in ("started", "done") for row in group.rows):
            return "started"
        return ""

    def _unit_tip(self, group: study_store.PageGroup) -> str:
        minutes = sum(row["minutes"] or 0 for row in group.rows)
        state = self._unit_state(group)
        return i18n.facts(t("group_meta", count=len(group.rows), time=study_time(minutes)) if minutes
                          else t("subject_files", count=len(group.rows)), t("row_" + state) if state else "")

    def _fill_weeks(self) -> None:
        """A card per week, then a card per group of files in no week; each opens like a week."""
        clear_layout(self.weeks_row)
        self.week_cards = {}
        now = self.point.row["id"] if self.point is not None else None
        for group in self.groups:
            done, total = self._group_numbers(group)
            percent = round(100 * done / total) if total else None
            if group.kind == "unit":
                title = study_store.short_unit_label(group.label)
                tip = self._unit_tip(group)
                tip = tip if title == group.label else i18n.lines(group.label, tip)
            else:
                title, tip = self.group_name(group), t("subject_files", count=len(group.rows))
            if group.kind == "exams" and not group.rows:
                line, percent = t("subject_exams_add_line"), None
            elif percent is None or group.kind in ("info", "waiting", "exams"):
                line, percent = t("subject_files", count=len(group.rows)), None
            elif total and done == total:
                line = t("week_card_done")
            elif any(row["id"] == now for row in group.rows):
                line = t("week_card_now")
            else:
                line = t("percent_value", value=percent)
            card = WeekCard(group.key, title, line, percent, self.color, tip, bar_name=f"week:{self.subject}:{group.key}")
            card.clicked.connect(partial(self.choose, group.key))
            self.weeks_row.addWidget(card)
            self.week_cards[group.key] = card

    # ----- the chosen week or group -----

    def _show_group(self, key: str) -> None:
        """The documents of one week or group as cards, or the hard parts."""
        hold_scroll(self.scroll)   # K11: the page stays where you were
        self.current_key = key
        clear_layout(self.group_layout)
        self._fill_group(key)
        # N2: the cards in your layout (in "Edit layout", their bars stay over the new rows).
        self.layout_editor.place({"week": self.group_area, "dates": self.dates_card if self.subject_id else None})

    def _fill_group(self, key: str) -> None:
        if key == HARD:
            self._show_hard()
            return
        group = next((group for group in self.groups if group.key == key), None)
        if group is None:
            self.group_layout.addWidget(self._no_files())
            return
        header = QHBoxLayout()
        header.setSpacing(theme.size("space-md"))
        # A long name (Electronique's "C1 base, appareils et composants") wraps in a narrow window.
        header.addWidget(label(self.group_name(group), "card_title"))
        minutes = sum(row["minutes"] or 0 for row in group.rows)
        header.addWidget(muted(t("group_meta", count=len(group.rows), time=study_time(minutes)) if minutes
                               else t("subject_files", count=len(group.rows))), stretch=1)
        if group.overview is not None:
            # The week's own page is a button, not a card.
            week = small_button(t("unit_week_page"), "external-link")
            week.setObjectName("week_page")
            week.clicked.connect(partial(self._open_page, group.overview))
            header.addWidget(week, alignment=Qt.AlignmentFlag.AlignTop)
        if group.kind == "exams":
            add = small_button(t("old_exams_add_button"), "plus")
            add.setObjectName("add_old_exams")
            add.setToolTip(t("subject_exams_add_tip"))
            add.clicked.connect(partial(self.old_exams_requested.emit, self.subject))
            header.addWidget(add, alignment=Qt.AlignmentFlag.AlignTop)
        self.group_layout.addLayout(header)
        if group.kind == "exams" and not group.rows:
            self.group_layout.addWidget(empty_state("graduation-cap", t("subject_exams_empty_title"),
                                                    t("subject_exams_empty")))
            return
        if group.kind == "waiting":
            # What to do about files that are not analyzed (it asks first, as always).
            analyze = small_button(t("analyze_these"), "sparkles")
            analyze.setObjectName("analyze_these")
            analyze.clicked.connect(partial(self.analysis.ask_files, [row["id"] for row in group.rows]))
            self.group_layout.addWidget(hint_row(t("waiting_hint"), analyze))
        in_unit = group.kind == "unit"
        cards, others = study_store.lecture_cards(group.rows, group.label) if in_unit else ([], group.rows)
        grid = self._grid()
        for card in cards:
            if card.lecture is None:
                grid.add(self._exercises_card(card.exercises))
            else:
                grid.add(self._document(card.lecture, in_unit, card.exercises))
        for row in others:
            grid.add(self._document(row, in_unit))
        self.group_layout.addLayout(grid)

    @staticmethod
    def _grid() -> CardGrid:
        """Two cards in a row, or one when the room is narrow."""
        return CardGrid(columns=2, spacing=theme.size("space-md"), least=theme.size("document-card-width"))

    def _no_files(self) -> QWidget:
        """A subject without files: what to do, and its folder."""
        button = None
        folder = self.etudes / self.subject if self.etudes is not None else None
        if folder is not None and folder.is_dir():
            button = icon_button(t("open_folder"), "folder-open")
            button.setObjectName("open_subject_folder")
            button.clicked.connect(partial(_open, QUrl.fromLocalFile(str(folder)).toString()))
        return empty_state("folder-open", t("empty_files_title"), t("subject_page_empty"), button)

    def _show_hard(self) -> None:
        """The hard parts of the subject's lectures (Stage 9), as cards in the week's place (N1), each with Open,
        Explain, Videos and Search. Open and Explain go to the part on its lecture page."""
        header = QVBoxLayout()
        header.setSpacing(theme.size("space-xs"))
        header.addWidget(label(t("subject_hard_title", count=len(self.hard)), "card_title", wrap=False))
        header.addWidget(muted(t("hard_intro"), "small"))
        self.group_layout.addLayout(header)
        grid = self._grid()
        for row, section, reasons in self.hard:
            box = Card(shadow=False)
            box.setProperty("compact", "true")
            box.setObjectName(f"hard:{section['id']}")
            layout = box.layout()
            layout.setContentsMargins(theme.size("space-lg"), theme.size("space-md"), theme.size("space-lg"),
                                      theme.size("space-md"))
            layout.setSpacing(theme.size("space-xs"))
            layout.addWidget(label(section["title_fr"], "strong"))
            translated = study_store.useful_translation(section["title_fr"], section["title_translated"])
            if self.show_translation and translated:
                layout.addWidget(muted(translated, "small"))
            facts = [t("hard_in", name=study_store.name_of(row)),
                     t("time_minutes", minutes=section["est_minutes"]) if section["est_minutes"] else "",
                     ", ".join(reason_text(reason, section) for reason in reasons)]
            layout.addWidget(muted(i18n.facts(*facts), "small"))
            layout.addLayout(self._hard_buttons(row, section))
            layout.addStretch()
            grid.add(box)
        self.group_layout.addLayout(grid)

    def _hard_buttons(self, row, section) -> FlowLayout:
        """Open, Explain (it opens the part, then asks), Videos, Search."""
        buttons = FlowLayout(spacing=theme.size("space-sm"))
        opener = small_button(t("open_section"), "book-open")
        opener.setObjectName("open_section")
        opener.clicked.connect(partial(self.section_opened.emit, row["id"], section["id"], ""))
        buttons.addWidget(opener)
        explain = small_button(t("explain"), "sparkles")
        menu = QMenu(explain)
        for language in ("en", "fr", "ar"):
            menu.addAction(t("explain_in_" + language), partial(self.section_opened.emit, row["id"], section["id"],
                                                                language))
        explain.setMenu(menu)
        buttons.addWidget(explain)
        words_en = study_store.words(section["keywords_en"]) or [section["title_fr"]]
        words_fr = study_store.words(section["keywords_fr"]) or [section["title_fr"]]
        videos = small_button(t("videos"), "external-link")
        videos.clicked.connect(partial(_open, study.search_url("youtube", words_en)))
        buttons.addWidget(videos)
        search = small_button(t("search"), "search")
        menu = QMenu(search)
        menu.addAction(t("search_google_en"), partial(_open, study.search_url("google", words_en)))
        menu.addAction(t("search_google_fr"), partial(_open, study.search_url("google", words_fr)))
        menu.addAction(t("search_youtube_fr"), partial(_open, study.search_url("youtube", words_fr)))
        search.setMenu(menu)
        buttons.addWidget(search)
        return buttons

    def _open_page(self, row) -> None:
        """A week's own page: the real website (or the file on this PC)."""
        if row["url"]:
            QDesktopServices.openUrl(QUrl(row["url"]))
        elif self.etudes is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.etudes / row["rel_path"])))

    # ----- one document -----

    def _document(self, row, in_unit: bool, exercises=()) -> DocumentCard:
        """One document as a card: the icon of its kind, its name (and translation) with its state tags, a line of
        facts and, for a lecture, how far you are, then its exercises (N1). In a week the facts start with its kind
        (Cours, TP...), because a week mixes them. The last line of text shares its room with the actions that
        appear under the mouse."""
        box = DocumentCard()
        box.setObjectName(f"document:{row['id']}")
        box.clicked.connect(partial(self.document_opened.emit, row["id"]))
        box.body.addWidget(KindChip(row["document_type"], row["subject_color"]), alignment=Qt.AlignmentFlag.AlignTop)
        box.body.addLayout(box.lines, stretch=1)
        name = study_store.name_of(row)
        box.top.addWidget(label(name, "strong"), stretch=1)
        for tag in self._tags(row):
            box.top.addWidget(tag, alignment=Qt.AlignmentFlag.AlignTop)
        translated = study_store.useful_translation(name, row["name_translated"])
        if self.show_translation and translated:
            box.lines.addWidget(muted(translated, "small"))
        facts = [document_meta(row)]
        kind = FRENCH_TERMS.get(row["document_type"] or "", "")
        if in_unit and kind:
            facts.insert(0, kind[:1].upper() + kind[1:])
        page = self.reading.get(row["id"])
        if page and page > 1:
            facts.append(t("reading_stopped", page=page))
        if self.packs.get(row["sha256"]) == "ready":
            facts.append(t("pack_ready_fact"))
        last = muted(i18n.facts(*facts), "small")
        studied, total = self.studied.get(row["id"], (0, 0))
        is_lecture = row["document_type"] == "cours" and bool(total)
        if is_lecture:
            # How far you are in this lecture (Stage 9).
            box.lines.addWidget(last)
            last = muted(t("lecture_progress", studied=studied, count=total), "small")
            last.setObjectName("lecture_progress")
        bottom = QHBoxLayout()
        bottom.setSpacing(theme.size("space-sm"))
        bottom.addWidget(last, stretch=1)
        bottom.addWidget(box.actions, alignment=Qt.AlignmentFlag.AlignBottom)
        box.lines.addLayout(bottom)
        if is_lecture:
            # Its name lets the bar fill up when the page opens (part D1).
            box.lines.addWidget(progress_bar(round(100 * studied / total), row["subject_color"],
                                             name=f"lecture:{row['id']}"))
        self._fill_actions(box, row)
        for exercise in exercises:
            box.inside.addWidget(self._exercise_line(exercise))
        return box

    def _exercise_line(self, row) -> ExerciseLine:
        """An exercise inside its lecture's card (N1): a click opens it; its actions under the mouse."""
        line = ExerciseLine(row["document_type"], row["subject_color"], study_store.name_of(row))
        line.setObjectName(f"exercise:{row['id']}")
        line.setToolTip(i18n.facts(FRENCH_TERMS.get(row["document_type"] or "", ""), document_meta(row)))
        line.clicked.connect(partial(self.document_opened.emit, row["id"]))
        for tag in self._tags(row):
            line.tags.addWidget(tag)
        self._fill_actions(line, row, icons_only=True)
        # As tall with its actions as without: the card does not move when the mouse comes.
        margins = line.layout().contentsMargins()
        line.setMinimumHeight(margins.top() + line.actions.sizeHint().height() + margins.bottom())
        return line

    def _exercises_card(self, rows: list) -> Card:
        """N1: the week's exercises that belong to none of its lectures, in one card at its end."""
        box = Card(shadow=False)
        box.setObjectName("week_exercises")
        space = theme.size("space-lg")
        box.layout().setContentsMargins(space, space, space, space)
        top = QHBoxLayout()
        top.setSpacing(theme.size("space-md"))
        top.addWidget(KindChip("tp", self.color))
        top.addWidget(label(t("week_exercises" if self.weeks else "part_exercises"), "strong"), stretch=1)
        top.addWidget(muted(t("subject_files", count=len(rows)), "small"), alignment=Qt.AlignmentFlag.AlignVCenter)
        box.layout().addLayout(top)
        for row in rows:
            box.layout().addWidget(self._exercise_line(row))
        box.layout().addStretch()
        return box

    def _tags(self, row) -> list[QLabel]:
        """The card's state (New, In progress, Done), and "Hard part" when it has hard parts."""
        tags = []
        state = self.states.get(row["id"], "")
        if state:
            tag = chip(t("row_" + state), STATE_TONES[state])
            tag.setObjectName("state_tag")
            tags.append(tag)
        hard = sum(1 for lecture, _section, _reasons in self.hard if lecture["id"] == row["id"])
        if hard:
            tag = chip(t("hard_tag") if hard == 1 else t("hard_tags", count=hard), "soon")
            tag.setObjectName("hard_tag")
            tags.append(tag)
        return tags

    def _fill_actions(self, box, row, icons_only: bool = False) -> None:
        """What a card offers under the mouse: go on where you stopped in this document (or start it), practise its
        questions, the focus timer on its next part, and Delete. Only "Continue" keeps its words on a card (the
        others: an icon, its name under the mouse); an exercise's line has icons only."""
        to_study = bool(row["section_count"]) and self.states.get(row["id"]) != "done"
        if to_study:
            started = self.states.get(row["id"]) == "started"
            go = _action(t("continue_button") if started else t("start_button"), "play", "row_continue", icons_only)
            go.clicked.connect(partial(self.continue_document, row))
            box.buttons.addWidget(go)
        if row["id"] in self.with_cards:
            practise = _action(t("practise"), "layers", "row_practise", True)
            practise.clicked.connect(partial(self.practice_requested.emit, row["id"], 0))
            box.buttons.addWidget(practise)
        if to_study and self.progress_control is not None:
            timer = _action(t("row_timer"), "clock", "row_timer", True)
            timer.setToolTip(i18n.lines(t("row_timer"), timer_tip(self.progress_control.timer.settings())))
            timer.clicked.connect(partial(self.start_timer, row))
            box.buttons.addWidget(timer)
        delete = _action(t("delete_file"), "trash", "row_delete", True)
        delete.clicked.connect(partial(self.file_delete_requested.emit, row["id"]))
        box.buttons.addWidget(delete)

    def continue_document(self, row) -> None:
        """"Continue" or "Start" on a card: the document's next part that is not studied; a PDF you were reading also
        opens at its page."""
        point = progress_store.next_in_document(self.conn, row)
        if point is None:
            self.document_opened.emit(row["id"])
        else:
            self._go(point)

    def _set_in_plan(self, in_plan: bool) -> None:
        if self.subject_id:
            planner.set_in_plan(self.conn, self.subject_id, in_plan)
            self.plan_changed.emit()

    def start_timer(self, row) -> None:
        """"Timer" on a card: the focus timer on the document's next part that is not studied."""
        point = progress_store.next_in_document(self.conn, row)
        if point is not None and point.section is not None:
            self.progress_control.start_timer(row, point.section)

    # ----- the dates -----

    def _fill_dates(self, today: date) -> None:
        """The subject's dates beside the week (N1), in R2's order: what is still to do (the late work first, then
        what comes), then "Done" and "Past", closed until you open them."""
        layout = self.dates_card.layout()
        clear_layout(layout)
        self.dates_card.setVisible(bool(self.subject_id))
        title = QHBoxLayout()
        title.setSpacing(theme.size("space-sm"))
        title.addWidget(label(t("pane_dates"), "card_title", wrap=False), stretch=1)
        if self.dates_control is not None:
            add = small_button(t("add_date"), "plus")
            add.setObjectName("add_date")
            add.clicked.connect(lambda: self.dates_control.add_deadline(self.subject_id))
            title.addWidget(add)
        layout.addLayout(title)
        top, done, past = dates_store.list_parts(self.dates, today, self.ticked_now)
        for item in top:
            layout.addWidget(self._date_row(item, today))
        if not top:
            layout.addWidget(muted(t("subject_no_dates") if not self.dates else t("deadlines_empty"), "small"))
        for name, items, words in (("done", done, "done_group"), ("past", past, "past_group")):
            if not items:
                continue
            toggle = group_toggle(t(words, count=len(items)), self.dates_open[name], partial(self._toggle, name))
            toggle.setObjectName(f"dates_{name}")
            layout.addWidget(toggle)
            if self.dates_open[name]:
                for item in items:
                    layout.addWidget(self._date_row(item, today))
        layout.addStretch()

    def _date_row(self, item, today: date) -> QWidget:
        return compact_date_row(item, today, self.dates_control, self.show_translation, on_done=self._tick,
                                on_exam=self.exam_requested.emit)

    def _tick(self, item, done: bool) -> None:
        """R2: a date you tick stays where it is, green, until you leave the page."""
        if done:
            self.ticked_now.add(item.key)
        self.dates_control.set_done(item, done)

    def _toggle(self, name: str) -> None:
        self.dates_open[name] = not self.dates_open[name]
        self.refresh()


def _action(words: str, icon: str, name: str, icon_only: bool):
    """A card's action: a small button with its icon, and its words (or only the icon, the words under the mouse)."""
    button = small_button("" if icon_only else words, icon)
    button.setObjectName(name)
    if icon_only:
        button.setToolTip(words)
    return button


def _open(address: str) -> None:
    """Open a web address (or a folder of this PC) the way Windows opens it."""
    QDesktopServices.openUrl(QUrl(address))


def ring_with_word(ring: ProgressRing) -> QWidget:
    """A header's ring with the word "studied" under it, like on the subject cards (the lecture page's header)."""
    holder = QWidget()
    column = QVBoxLayout(holder)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(2)
    column.addWidget(ring, alignment=Qt.AlignmentFlag.AlignHCenter)
    column.addWidget(label(t("studied_label"), "hero_caption", wrap=False), alignment=Qt.AlignmentFlag.AlignHCenter)
    return holder


def document_meta(row) -> str:
    """'8 section(s) · 4 h 25 min · difficulty 3/5', or why there is nothing to show."""
    if not row["document_type"]:
        return t("document_not_analyzed")
    if not row["section_count"]:
        return t("document_no_sections")
    return t("document_meta", sections=row["section_count"], time=study_time(row["minutes"] or 0),
             difficulty=int(row["difficulty"] or 0))


study_time = i18n.duration   # C3f: the name the pages import ("4 h 25 min")
