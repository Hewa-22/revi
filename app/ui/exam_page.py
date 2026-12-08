"""
Exam mode (Stage 12d): one exam or test on one page.
  - what it covers: the weeks its text names, or every lecture found before its date; you can
    change it (a check box per lecture; "As its text says" takes your changes back)
  - the lectures it covers that are not studied yet, with Continue
  - the old exams of its subject (O13): each with its year, its correction and its analysis ("Add old exams…",
    "Analyze"), then the corrections that are none of theirs
  - what the old exams ask (O13, counted here for free): their form year by year, the lectures it covers that they
    ask most, every time or never
  - the similar exams made for it (O13: "Make a similar exam"), each opening on its own page
  - the lectures it covers with their exercises like the exam (O14), each opening on its lecture's page
  - its revision plan: the blocks of the plan that are for it, day by day, and what does not fit
  - in its header, the grade needed for 4.0 when it is one of its subject's grades still to come (Stage 15)
It opens from the exam's row on Deadlines & Exams, from a card on Today during its revision days,
and from the date tag of the subject's header.
"""
import sqlite3
from datetime import date, datetime, timedelta
from functools import partial

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QVBoxLayout, QWidget

from app import dates_store, exam_exercises, i18n, marks, old_exams, planner, progress_store, study_store
from app.i18n import t
from app.ui.date_rows import group_toggle, kind_name, local_date, long_date, next_date_text
from app.ui.plan_widgets import BlockTile, late_text
from app.ui.subject_page import ring_with_word
from app.ui.theme import theme
from app.ui.two_panes import FlowLayout, Hero, chip, empty_state, label, muted
from app.ui.widgets import (Card, ProgressRing, VerticalScroll, clear_layout, hand, help_button, hold_scroll,
                            progress_bar, push_button, short_check, side_margins, small_button)

ASKED_SHOWN = 5   # the lectures asked most that the comparison lists (and that "Exercises like the exam" shows)
NAMES_SHOWN = 6   # the lectures named in one line ("Never asked: …"), then "and N more"


def points_text(value: float | None) -> str:
    """Points as the exam writes them: 40, 2.5."""
    return f"{value:g}" if value is not None else "?"


def names_of(rows: list) -> str:
    """Lectures' names in one line: the first NAMES_SHOWN, then "and N more" (the batch of stage 8: a line of 30)."""
    names = ", ".join(study_store.name_of(row) for row in rows[:NAMES_SHOWN])
    return names + (t("names_more", count=len(rows) - NAMES_SHOWN) if len(rows) > NAMES_SHOWN else "")


def form_text(form: old_exams.Form) -> str:
    """An old exam's form in one line: its exercises, points, length and kinds ("calculation 75 %")."""
    facts = [t("exam_form_exercises", count=form.exercises)]
    if form.points:
        facts.append(t("exam_form_points", points=points_text(form.points)))
    if form.minutes:
        facts.append(t("time_minutes", minutes=form.minutes))
    facts += [t("exam_form_kind", kind=t("exercise_kind_" + kind), percent=round(100 * share))
              for kind, share in form.kinds.items()]
    return i18n.facts(*facts)


class ExamPage(QWidget):
    """One exam or test: what it covers, what is left, the old exams, and its revision plan."""

    back_requested = Signal()
    continue_requested = Signal(int, int, int)   # (file id, section id or 0, page or 0)
    document_requested = Signal(int)             # an old exam or a correction: its page
    block_clicked = Signal(object)               # a block of its plan: the Today page shows its details
    changed = Signal()                           # what it covers changed: the plan changed
    add_old_requested = Signal(str)              # O13, "Add old exams…": the subject's name
    mock_requested = Signal(int)                 # O13: a similar exam's page (its id)
    exercises_requested = Signal(int)            # O14: a lecture's exercises like the exam (its file id)

    def __init__(self, conn: sqlite3.Connection, config: dict, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.config = config
        self.clock = datetime.now
        self.provider = ""          # the AI used now: for its practice questions
        self.marks_control = None   # the needed grade (Stage 15): the main window gives it
        self.study = None           # O13: the study controller (the AI's requests), the main window gives it
        self.exams: list[old_exams.OldExam] = []
        self.covered: list = []
        self.others_open = False    # O14: "Other lectures (N)" of "Exercises like the exam" opened
        self.item: dates_store.Item | None = None
        self._shown = None
        self.back_button = push_button(t("exam_back"), "crumb")
        self.back_button.setObjectName("exam_back")
        self.back_button.clicked.connect(self.back_requested)
        self.hero = Hero()
        holder = QWidget()
        self.body = QVBoxLayout(holder)
        side_margins(self.body, bottom=theme.size("space-xxl"))
        self.body.setSpacing(theme.size("space-lg"))
        self.body.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll = VerticalScroll(holder)
        top = QVBoxLayout()
        side_margins(top)
        top.setSpacing(theme.size("space-md"))
        back = QHBoxLayout()
        back.addWidget(self.back_button)
        back.addStretch()
        back.addWidget(help_button(t("page_help_exam"), "page_help"))   # M2
        top.addLayout(back)
        top.addWidget(self.hero)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.size("space-md"), 0, 0)
        layout.setSpacing(theme.size("space-lg"))
        layout.addLayout(top)
        layout.addWidget(scroll, stretch=1)

    def show_exam(self, item: dates_store.Item) -> None:
        self.item = item
        self._shown = None
        self.refresh()

    def refresh(self) -> None:
        if self.item is None:
            return
        moment = self.clock()
        today = moment.date()
        key = planner.exam_key(self.item)
        # The exam again: its title or sentence may have changed since the page opened.
        item = next((found for found in dates_store.deadline_items(self.conn, self.item.subject_id)
                     if planner.exam_key(found) == key), None)
        if item is None:
            self._gone()
            return
        self.item = item
        settings = planner.make_settings(self.config)
        lectures, covered = planner.exam_lectures(self.conn, item)
        covered_ids = {row["id"] for row in covered}
        mine = planner.scope_overrides(self.conn, item.subject_id).get(key, {})
        progress = progress_store.document_progress(self.conn, [row["id"] for row in lectures])
        exams, corrections = old_exams.old_exams_of(self.conn, item.subject, self.provider)
        comparison = old_exams.compare(self.conn, exams, covered)
        mocks = old_exams.mocks_of(self.conn, key, self.provider)
        exercises = exam_exercises.counts(self.conn, [row["id"] for row in covered], self.provider)
        analyzing = self.study.analyzing_old_exams() if self.study is not None else False
        making = self.study.making_mock(item) if self.study is not None else False
        due = date.fromisoformat(item.due_date)
        start = due - timedelta(days=settings.revision_days.get(item.kind, 0))
        plan = planner.make_plan(self.conn, self.config, today, moment.time().replace(second=0, microsecond=0),
                                 days=max(1, (due - today).days), provider=self.provider)
        blocks = [block for block in plan.blocks if any(work.exam == key for work, _, _ in block.pieces)]
        late = [work for work in plan.late if work.exam == key]
        needed = (marks.exam_needed(self.marks_control.state(item.subject_id), item)
                  if self.marks_control is not None else None)
        shown = (theme.current().mode, i18n.LANGUAGE, today, key, item.title, item.quote, item.due_time,
                 tuple(row["id"] for row in lectures), tuple(sorted(covered_ids)), tuple(sorted(mine.items())),
                 tuple(sorted(progress.items())),
                 tuple((exam.id, exam.year, study_store.name_of(exam.row), exam.correction["id"] if exam.correction
                        is not None else 0, exam.analyzed_at, exam.changed) for exam in exams),
                 tuple(row["id"] for row in corrections), analyzing, making,
                 tuple((mock.id, mock.scored, mock.made_at) for mock in mocks), tuple(sorted(exercises.items())),
                 tuple((block.day, block.start, tuple((work.row["id"], work.kind, piece.number, round(minutes))
                                                      for work, piece, minutes in block.pieces)) for block in blocks),
                 tuple((work.row["id"], work.kind, round(work.minutes)) for work in late), repr(needed))
        if shown == self._shown:
            return
        self._shown = shown
        self.exams, self.covered = exams, covered
        self._header(item, covered, progress, today, start, needed)
        hold_scroll(self.body)   # K11: after a click the page stays where you were
        clear_layout(self.body)
        self.body.addWidget(self._covers_card(item, lectures, covered_ids, mine))
        self.body.addWidget(self._left_card(covered, progress))
        self.body.addWidget(self._old_card(exams, corrections, analyzing, comparison.older))
        if comparison.forms:
            self.body.addWidget(self._compare_card(comparison))
        self.body.addWidget(self._mock_card(exams, mocks, making))
        self.body.addWidget(self._exercises_card(covered, exercises, comparison.asked))
        self.body.addWidget(self._plan_card(blocks, late, today, start))

    def _gone(self) -> None:
        self._shown = None
        self.hero.set_subject(None)
        self.hero.heading.setText("")
        self.hero.meta_label.setText("")
        self.hero.set_lead(None)
        self.hero.set_tags([])
        clear_layout(self.body)
        self.body.addWidget(empty_state("calendar", t("exam_gone")))

    # ----- the parts -----

    def _header(self, item, covered: list, progress: dict, today: date, start: date,
                needed: marks.Needed | None = None) -> None:
        studied = sum(progress.get(row["id"], (0, 0))[0] for row in covered)
        total = sum(progress.get(row["id"], (0, 0))[1] for row in covered)
        percent = round(100 * studied / total) if total else None
        ring = ProgressRing(percent, item.color, t("percent_value", value=percent or 0),
                            name=f"exam:{item.subject_id}:{item.due_date}", on_band=True)
        self.hero.set_subject(item.color)
        self.hero.set_lead(ring_with_word(ring))
        self.hero.heading.setText(item.title)
        when = local_date(date.fromisoformat(item.due_date), "dddd d MMMM")
        self.hero.meta_label.setText(i18n.facts(item.subject, kind_name(item.kind), when, item.due_time,
                                                next_date_text(item.kind, item.due_date, today)))
        tag = label(t("revision_now") if today >= start else t("revision_from", date=local_date(start, "ddd d MMM")),
                    "hero_caption", wrap=False)
        tags = [tag]
        if needed is not None:
            grade_tag = label(needed_tag(needed), "hero_caption", wrap=False)
            grade_tag.setObjectName("exam_needed")
            tags.append(grade_tag)
        self.hero.set_tags(tags)

    def _covers_card(self, item, lectures: list, covered_ids: set, mine: dict) -> Card:
        box = Card(shadow=False)
        box.setObjectName("covers")
        top = QHBoxLayout()
        top.addWidget(label(t("exam_covers_title"), "card_title", wrap=False))
        top.addStretch()
        if mine:
            reset = small_button(t("scope_reset"), "refresh-cw")
            reset.setObjectName("scope_reset")
            reset.clicked.connect(self._reset)
            top.addWidget(reset)
        box.layout().addLayout(top)
        # The weeks of the subject, as on its page (a week is a folder of several documents).
        rows = study_store.documents(self.conn, item.subject)
        labels = [group.label for group in study_store.page_groups(rows) if group.kind == "unit"]
        named = sorted(planner.covered_units(f"{item.title} {item.quote}", labels), key=study_store.natural_key)
        if mine:
            rule = t("scope_yours")
        elif named:
            rule = t("scope_named", weeks=", ".join(named))
        else:
            rule = t("scope_all")
        box.layout().addWidget(muted(rule, "small"))
        boxes = FlowLayout(spacing=theme.size("space-sm"))
        for row in lectures:
            check = short_check(hand(QCheckBox(study_store.name_of(row))))
            check.setObjectName(f"covers:{row['id']}")
            check.setChecked(row["id"] in covered_ids)
            check.toggled.connect(partial(self._set_covered, row["id"]))
            boxes.addWidget(check)
        box.layout().addLayout(boxes)
        return box

    def _left_card(self, covered: list, progress: dict) -> Card:
        box = Card(shadow=False)
        box.setObjectName("left")
        box.layout().addWidget(label(t("exam_left_title"), "card_title", wrap=False))
        left = [row for row in covered if progress.get(row["id"], (0, 0))[0] < progress.get(row["id"], (0, 0))[1]]
        if not left:
            box.layout().addWidget(muted(t("exam_all_studied")))
        for row in left:
            studied, total = progress[row["id"]]
            line = QHBoxLayout()
            texts = QVBoxLayout()
            texts.setSpacing(0)
            texts.addWidget(label(study_store.name_of(row), "strong"))
            texts.addWidget(muted(t("lecture_progress", studied=studied, count=total), "small"))
            line.addLayout(texts, stretch=1)
            point = progress_store.next_in_document(self.conn, row)
            go = small_button(t("continue_button"), "play")
            go.setObjectName(f"continue:{row['id']}")
            go.clicked.connect(partial(self.continue_requested.emit, row["id"],
                                       point.section["id"] if point and point.section is not None else 0,
                                       point.page if point else 0))
            line.addWidget(go)
            box.layout().addLayout(line)
        return box

    def _open_button(self, row, words: str, icon: str):
        button = small_button(words, icon)
        button.setObjectName(f"open:{row['id']}")
        button.setToolTip(study_store.name_of(row))
        button.clicked.connect(partial(self.document_requested.emit, row["id"]))
        return button

    def _old_card(self, exams: list, corrections: list, analyzing: bool, older: bool = False) -> Card:
        """O13: the subject's old exams, each with its year, its correction and what its analysis found; "Add old
        exams…" and "Analyze" (`older`: lectures were found after their analyses: "Analyze again" counts them); then the
        corrections that are none of theirs (a série's)."""
        box = Card(shadow=False)
        box.setObjectName("old")
        top = FlowLayout(spacing=theme.size("space-sm"), one_line=True)
        top.addWidget(label(t("exam_old_exams_title"), "card_title", wrap=False))
        add = small_button(t("old_exams_add_button"), "plus")
        add.setObjectName("add_old_exams")
        add.clicked.connect(partial(self.add_old_requested.emit, self.item.subject))
        top.addWidget(add)
        waiting = [exam for exam in exams if exam.analysis is None or exam.changed]
        again = not waiting and older
        if again:
            waiting = list(exams)
        if analyzing:
            top.addWidget(muted(t("old_exams_analyzing"), "small"))
        elif waiting and self.study is not None:
            analyze = small_button(t("old_exams_analyze_again" if again else "old_exams_analyze", count=len(waiting)),
                                   "sparkles")
            analyze.setObjectName("analyze_old_exams")
            analyze.setToolTip(t("old_exams_analyze_tip"))
            analyze.clicked.connect(partial(self._analyze, waiting))
            top.addWidget(analyze)
        box.layout().addLayout(top)
        if not exams:
            box.layout().addWidget(muted(t("exam_no_old_exams")))
        for exam in exams:
            line = QHBoxLayout()
            texts = QVBoxLayout()
            texts.setSpacing(0)
            texts.addWidget(label(study_store.name_of(exam.row), "strong"))
            texts.addWidget(muted(self._analysis_line(exam), "small"))
            line.addLayout(texts, stretch=1)
            if exam.year:
                line.addWidget(chip(exam.year), alignment=Qt.AlignmentFlag.AlignTop)
            if exam.correction is not None:
                line.addWidget(self._open_button(exam.correction, t("old_exams_correction_button"), "check"),
                               alignment=Qt.AlignmentFlag.AlignTop)
            line.addWidget(self._open_button(exam.row, t("open_document"), "book-open"),
                           alignment=Qt.AlignmentFlag.AlignTop)
            box.layout().addLayout(line)
        if corrections:
            box.layout().addSpacing(theme.size("space-sm"))
            box.layout().addWidget(label(t("exam_corrections_title", count=len(corrections)), "strong", wrap=False))
            for row in corrections:
                line = QHBoxLayout()
                line.addWidget(label(study_store.name_of(row)), stretch=1)
                line.addWidget(chip(kind_name(row["document_type"] or "corrige")))
                line.addWidget(self._open_button(row, t("open_document"), "book-open"))
                box.layout().addLayout(line)
        return box

    @staticmethod
    def _analysis_line(exam: old_exams.OldExam) -> str:
        """What an old exam's analysis found ("5 exercises · 40 points · 120 min"), or that it waits for one."""
        if exam.analysis is None:
            return t("old_exam_not_analyzed")
        form = form_text(old_exams.form_of(exam))
        return t("old_exam_changed", form=form) if exam.changed else form

    def _compare_card(self, comparison: old_exams.Comparison) -> Card:
        """O13: what the analyzed old exams ask, over the years and in the lectures this exam covers (free)."""
        box = Card(shadow=False)
        box.setObjectName("compare")
        box.layout().addWidget(label(t("exam_compare_title"), "card_title", wrap=False))
        box.layout().addWidget(label(t("exam_compare_years"), "strong", wrap=False))
        for form in comparison.forms:
            line = muted(i18n.facts(form.exam.year or study_store.name_of(form.exam.row), form_text(form)), "small")
            line.setObjectName(f"form:{form.exam.id}")
            box.layout().addWidget(line)
        if comparison.asked:
            box.layout().addSpacing(theme.size("space-sm"))
            box.layout().addWidget(label(t("exam_compare_asked"), "strong", wrap=False))
            for asked in comparison.asked[:ASKED_SHOWN]:
                line = QHBoxLayout()
                line.setSpacing(theme.size("space-md"))
                line.addWidget(label(study_store.name_of(asked.row)), stretch=2)
                percent = round(100 * asked.share)
                line.addWidget(progress_bar(percent, self.item.color, name=f"asked:{asked.row['id']}"), stretch=1)
                facts = muted(t("exam_compare_share", percent=percent, count=asked.exams,
                                total=len(comparison.forms)), "small")
                facts.setObjectName(f"asked_text:{asked.row['id']}")
                line.addWidget(facts)
                box.layout().addLayout(line)
        if comparison.every_time:
            every = muted(t("exam_compare_every", names=names_of([asked.row for asked in comparison.every_time])))
            every.setObjectName("every_time")
            box.layout().addWidget(every)
        if comparison.never:
            never = muted(t("exam_compare_never", names=names_of(comparison.never)))
            never.setObjectName("never_asked")
            box.layout().addWidget(never)
        if comparison.outside:
            box.layout().addWidget(muted(t("exam_compare_outside", count=comparison.outside), "small"))
        if comparison.older:
            box.layout().addWidget(muted(t("exam_compare_older"), "small"))
        box.layout().addWidget(muted(t("exam_compare_plan"), "small"))
        return box

    def _mock_card(self, exams: list, mocks: list, making: bool) -> Card:
        """O13: the similar exams made for this exam (each opens on its page), and "Make a similar exam" once an old
        exam is analyzed (the newest is its model)."""
        box = Card(shadow=False)
        box.setObjectName("mocks")
        top = FlowLayout(spacing=theme.size("space-sm"), one_line=True)
        top.addWidget(label(t("exam_mocks_title"), "card_title", wrap=False))
        analyzed = [exam for exam in exams if exam.analysis is not None]
        if making:
            top.addWidget(muted(t("mock_making"), "small"))
        elif analyzed and self.study is not None:
            make = small_button(t("mock_make"), "sparkles")
            make.setObjectName("make_mock")
            make.setToolTip(t("mock_make_tip"))
            make.clicked.connect(self._make_mock)
            top.addWidget(make)
        box.layout().addLayout(top)
        if not analyzed:
            box.layout().addWidget(muted(t("mock_needs_analysis") if exams else t("mock_needs_old_exam")))
        elif not mocks and not making:
            box.layout().addWidget(muted(t("mock_none")))
        for number, mock in enumerate(mocks, start=1):
            line = QHBoxLayout()
            made = local_date(datetime.fromisoformat(mock.made_at).date(), "ddd d MMM")
            result = (t("mock_result", points=points_text(mock.scored), total=points_text(mock.exam.total_points))
                      if mock.scored is not None else t("mock_not_tried"))
            texts = QVBoxLayout()
            texts.setSpacing(0)
            texts.addWidget(label(t("mock_name", number=len(mocks) - number + 1), "strong"))
            texts.addWidget(muted(i18n.facts(t("mock_made", date=made), result), "small"))
            line.addLayout(texts, stretch=1)
            button = small_button(t("open_document"), "play")
            button.setObjectName(f"mock:{mock.id}")
            button.clicked.connect(partial(self.mock_requested.emit, mock.id))
            line.addWidget(button, alignment=Qt.AlignmentFlag.AlignTop)
            box.layout().addLayout(line)
        return box

    def _exercises_card(self, covered: list, counts: dict, asked: list) -> Card:
        """O14: the lectures it covers with their exercises like the exam (each opens them on the lecture's page): the
        ones that have some, and the ones the old exams ask most; the others behind "Other lectures (N)" (the batch of
        stage 8: a subject of 36 lectures made a list of 36 lines)."""
        box = Card(shadow=False)
        box.setObjectName("exercises")
        box.layout().addWidget(label(t("exam_exercises_title"), "card_title", wrap=False))
        box.layout().addWidget(muted(t("exam_exercises_intro"), "small"))
        first = [item.row["id"] for item in asked[:ASKED_SHOWN] if not counts.get(item.row["id"])]
        shown = ([row for row in covered if counts.get(row["id"])]
                 + [row for file_id in first for row in covered if row["id"] == file_id])
        rest = [row for row in covered if row not in shown]
        for row in shown:
            box.layout().addLayout(self._exercises_line(row, counts.get(row["id"], 0)))
        if rest:
            toggle = group_toggle(t("exam_exercises_others", count=len(rest)), self.others_open, self._toggle_others)
            toggle.setObjectName("exercises_others")
            box.layout().addWidget(toggle, alignment=Qt.AlignmentFlag.AlignLeft)
            if self.others_open:
                for row in rest:
                    box.layout().addLayout(self._exercises_line(row, counts.get(row["id"], 0)))
        return box

    def _exercises_line(self, row, count: int) -> QHBoxLayout:
        line = QHBoxLayout()
        line.addWidget(label(study_store.name_of(row)), stretch=1)
        line.addWidget(muted(t("exam_exercises_count", count=count) if count else t("exam_exercises_none"), "small"))
        button = small_button(t("open_document"), "target")
        button.setObjectName(f"exercises:{row['id']}")
        button.clicked.connect(partial(self.exercises_requested.emit, row["id"]))
        line.addWidget(button)
        return line

    def _toggle_others(self) -> None:
        self.others_open = not self.others_open
        self._shown = None
        self.refresh()

    def _analyze(self, exams: list) -> None:
        if self.study is not None and self.item is not None:
            self.study.analyze_old_exams(self.item.subject, exams)
            self.refresh()

    def _make_mock(self) -> None:
        if self.study is not None and self.item is not None:
            self.study.make_mock_exam(self.item, self.exams, self.covered)
            self.refresh()

    def _plan_card(self, blocks: list, late: list, today: date, start: date) -> Card:
        box = Card(shadow=False)
        box.setObjectName("revision")
        box.layout().addWidget(label(t("revision_plan"), "card_title", wrap=False))
        if today < start:
            box.layout().addWidget(muted(t("revision_starts", date=local_date(start, "dddd d MMMM")), "small"))
        if not blocks:
            box.layout().addWidget(muted(t("revision_empty")))
        days = sorted({block.day for block in blocks})
        for day in days:
            box.layout().addWidget(label(long_date(day), "strong", wrap=False))
            tiles = FlowLayout(spacing=theme.size("space-sm"))
            for block in [block for block in blocks if block.day == day]:
                tile = BlockTile(block)
                tile.setObjectName(f"block:{day.isoformat()}:{planner.clock(block.start)}")
                tile.clicked.connect(partial(self.block_clicked.emit, block))
                tiles.addWidget(tile)
            box.layout().addLayout(tiles)
        if late:
            box.layout().addWidget(label(t("revision_late", count=len(late)), "strong"))
            for work in late:
                box.layout().addWidget(muted(late_text(work), "small"))
        return box

    # ----- your changes -----

    def _set_covered(self, file_id: int, covered: bool) -> None:
        planner.set_covered(self.conn, self.item, file_id, covered)
        self.refresh()
        self.changed.emit()

    def _reset(self) -> None:
        planner.reset_covered(self.conn, self.item)
        self.refresh()
        self.changed.emit()


def needed_tag(needed: marks.Needed) -> str:
    """The grade needed for 4.0, in exam mode's header (Stage 15)."""
    target, grade = marks.grade_text(needed.target), marks.grade_text(needed.grade)
    if needed.state == "safe":
        return t("exam_needed_safe", target=target)
    if needed.state == "out_of_reach":
        return t("exam_needed_out", target=target)
    if needed.count == 1:
        return t("exam_needed_here", target=target, grade=grade)
    return t("exam_needed_average", target=target, grade=grade, count=needed.count)
