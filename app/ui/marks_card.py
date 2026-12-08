"""
A subject's marks card (Stage 15), on the Marks page and on the subject's page ("Marks" in its
list): its average, each part with its weight, a bar from 1 to 6 (a mark at the pass grade) and its
grades as chips; the grade needed for 4.0 and for your goal; the conditions; the past dates that
wait for a grade, each with a field; the dates whose part you choose (P41: several parts take their
kind); "+ Grade" and "Parts and weights". A subject without parts:
the course's parts when its files give them ("Use these"), else what to do.
"""
from datetime import date
from functools import partial

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from app import i18n, marks
from app.i18n import t
from app.ui.date_rows import kind_name, local_date
from app.ui.marks_dialogs import rule_text
from app.ui.theme import theme
from app.ui.two_panes import FlowLayout, chip, empty_state, hint_row, label, muted
from app.ui.widgets import Bar, Card, SubjectChip, hand, push_button, restyle, small_button

MARKS = {"met": "✓", "failed": "✗", "open": "○"}
TONES = {"met": "done", "failed": "late", "open": ""}


class GradeBar(Bar):
    """A part's average on a bar from 1 to 6, in the subject's colour, with a thin mark at the pass
    grade (drawn here: a progress bar has no such mark)."""

    def __init__(self, average: float | None, pass_grade: float, color: int, name: str):
        super().__init__(0 if average is None else round(100 * (average - marks.LOWEST) / (marks.HIGHEST - marks.LOWEST)),
                         name)
        self.setProperty("subject", str(color % 10))
        self.pass_grade = pass_grade
        self.setToolTip(t("marks_bar_tip", grade=marks.grade_text(pass_grade)))

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        share = (self.pass_grade - marks.LOWEST) / (marks.HIGHEST - marks.LOWEST)
        x = round(self.width() * share)
        if self.layoutDirection() == Qt.LayoutDirection.RightToLeft:
            x = self.width() - x
        width = theme.size("grade-tick")
        painter = QPainter(self)
        painter.fillRect(QRect(x - width // 2, 0, width, self.height()), theme.color("text-muted"))
        painter.end()


def needed_text(needed: marks.Needed, goal: bool) -> str:
    """"For 4.0: 3.6 at Examen écrit (16 Nov)", "For your goal 5.0: …", "4.0 is reached whatever…"."""
    target = marks.grade_text(needed.target)
    start = t("marks_for_goal", target=target) if goal else t("marks_for_pass", target=target)
    grade = marks.grade_text(needed.grade)
    if needed.state == "safe":
        body = t("marks_need_safe")
    elif needed.state == "out_of_reach":
        body = t("marks_need_out", grade=grade)
    elif needed.slot is not None:
        item = needed.slot.item
        body = t("marks_need_at", grade=grade, title=item.title,
                 date=local_date(date.fromisoformat(item.due_date), "d MMM"))
    elif needed.part:
        body = t("marks_need_in", grade=grade, part=needed.part)
    else:
        body = t("marks_need_average", grade=grade, count=needed.count)
    text = t("marks_need_line", start=start, body=body)
    if needed.minimum_of and needed.state != "safe":
        text += " " + t("marks_need_minimum", part=needed.minimum_of)
    return text


def condition_text(condition: marks.Condition) -> str:
    if condition.kind == "minimum":
        return t("marks_condition_minimum", part=condition.part, grade=marks.grade_text(condition.minimum))
    if condition.missed:
        first = condition.missed[0].title
        more = len(condition.missed) - 1
        return t("marks_condition_missed_more", title=first, count=more) if more else t("marks_condition_missed",
                                                                                         title=first)
    return t("marks_condition_hand_ins")


def mark_value_text(mark: marks.Mark, settings: marks.MarkSettings) -> str:
    """"5.5", "A ≈ 4.5", or "not graded"."""
    if mark.grade is not None:
        return marks.grade_text(mark.grade)
    if mark.level:
        value = settings.levels.get(mark.level)
        return t("marks_level_value", level=mark.level, grade=marks.grade_text(value)) if value else mark.level
    return t("marks_not_graded")


def average_caption(state: marks.SubjectMarks) -> str:
    if state.average is None:
        return t("marks_no_grade")
    if state.complete:
        return t("marks_final_passed") if state.passed else t("marks_final_failed")
    return t("marks_so_far", count=state.grade_count)


class MarksCard(Card):
    """One subject's marks. `with_title`: its name at the top (the Marks page), which opens its page."""

    subject_requested = Signal(str)

    def __init__(self, state: marks.SubjectMarks, control, with_title: bool = True, shadow: bool = True,
                 parent=None):
        super().__init__(parent, shadow=shadow)
        self.state = state
        self.control = control
        self.fields: dict[str, QLineEdit] = {}   # the grade fields of the dates waiting, by the date's key
        self.with_title = with_title
        self.setObjectName(f"marks:{state.subject_id}")
        layout = self.layout()
        layout.setSpacing(theme.size("space-md"))
        layout.addLayout(self._top(with_title))
        if not state.parts:
            layout.addWidget(self._no_parts())
            return
        for part in state.parts:
            layout.addLayout(self._part(part))
        lines = [needed_text(state.needed, False)] if state.needed else []
        if state.goal_needed:
            lines.append(needed_text(state.goal_needed, True))
        if lines or state.conditions:
            layout.addWidget(_line())
        for number, text in enumerate(lines):
            line = label(text, "strong" if number == 0 else "")
            line.setObjectName("needed" if number == 0 else "goal_needed")
            layout.addWidget(line)
        if state.conditions:
            conditions = FlowLayout(spacing=theme.size("space-xs"))
            for condition in state.conditions:
                tag = chip(f"{MARKS[condition.state]} {condition_text(condition)}", TONES[condition.state])
                tag.setObjectName(f"condition:{condition.kind}")
                conditions.addWidget(tag)
            layout.addLayout(conditions)
        if state.waiting:
            layout.addWidget(_line())
            layout.addWidget(label(t("marks_waiting", count=len(state.waiting)), "strong"))
            for part, slot in state.waiting:
                layout.addLayout(self._waiting_row(part, slot))
        if state.unsure:
            layout.addWidget(_line())
            layout.addWidget(label(t("marks_which_part", count=len(state.unsure)), "strong"))
            for unsure in state.unsure:
                layout.addLayout(self._unsure_row(unsure))
        buttons = QHBoxLayout()
        buttons.setSpacing(theme.size("space-sm"))
        add = small_button(t("marks_add_grade"), "plus")
        add.setObjectName("add_grade")
        add.clicked.connect(partial(control.add_grade, state.subject_id))
        edit = small_button(t("marks_parts_button"), "pencil")
        edit.setObjectName("edit_parts")
        edit.clicked.connect(partial(control.edit_parts, state.subject_id))
        buttons.addWidget(add)
        buttons.addWidget(edit)
        buttons.addStretch()
        layout.addLayout(buttons)

    # ----- the parts of the card -----

    def _top(self, with_title: bool) -> QHBoxLayout:
        state = self.state
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-md"))
        if with_title:
            row.addWidget(SubjectChip(state.color))
            name = push_button(state.subject, "title_link")
            name.setObjectName("subject_title")
            name.clicked.connect(partial(self.subject_requested.emit, state.subject))
            titles = QVBoxLayout()
            titles.setSpacing(0)
            titles.addWidget(name, alignment=Qt.AlignmentFlag.AlignLeading)
            weight = t("marks_weight", weight=f"{state.weight:g}") if state.weight else ""
            if weight:
                titles.addWidget(muted(weight, "small"))
            row.addLayout(titles)
        row.addStretch()
        numbers = QVBoxLayout()
        numbers.setSpacing(0)
        average = label(marks.grade_text(state.average) if state.average is not None else "—", "number", wrap=False)
        average.setObjectName("average")
        average.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        caption = muted(average_caption(state), "small")
        caption.setWordWrap(False)
        numbers.addWidget(average, alignment=Qt.AlignmentFlag.AlignTrailing)
        numbers.addWidget(caption, alignment=Qt.AlignmentFlag.AlignTrailing)
        row.addLayout(numbers)
        return row

    def _part(self, part: marks.PartState) -> QVBoxLayout:
        state = self.state
        box = QVBoxLayout()
        box.setSpacing(theme.size("space-xs"))
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-md"))
        facts = [t("marks_part_weight", weight=f"{part.part.weight:g}")]
        if part.part.minimum is not None:
            facts.append(t("marks_part_minimum", grade=marks.grade_text(part.part.minimum)))
        name = label(part.part.name, "strong", wrap=False)
        row.addWidget(name)
        row.addWidget(muted(i18n.facts(*facts), "small"))
        row.addStretch()
        bar = GradeBar(part.average, state.pass_grade, state.color, f"marks:{state.subject_id}:{part.part.id}")
        bar.setFixedWidth(theme.size("grade-bar-width"))
        row.addWidget(bar)
        value = label(marks.grade_text(marks.round_grade(part.average, 0.1)) if part.average is not None else "—",
                      "strong", wrap=False)
        value.setObjectName(f"part_average:{part.part.id}")
        value.setMinimumWidth(theme.size("grade-value-width"))
        value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(value)
        box.addLayout(row)
        chips = FlowLayout(spacing=theme.size("space-xs"))
        dated = {slot.mark.id for slot in part.slots if slot.mark is not None}
        for slot in part.slots:
            if slot.mark is not None:
                chips.addWidget(self._mark_chip(slot.mark, slot.item.title))
            elif not slot.past:
                when = local_date(date.fromisoformat(slot.item.due_date), "d MMM")
                tag = chip(i18n.facts(slot.item.title, when, "—"))
                tag.setToolTip(t("marks_coming_tip", kind=kind_name(slot.item.kind)))
                chips.addWidget(tag)
        for mark in part.marks:
            if mark.id not in dated:
                chips.addWidget(self._mark_chip(mark, mark.title))
        if chips.count():
            box.addLayout(chips)
        return box

    def _mark_chip(self, mark: marks.Mark, title: str):
        """A grade as a small button: a click edits it (or deletes it)."""
        button = push_button(i18n.facts(title, mark_value_text(mark, self.control.settings)), "grade_chip")
        button.setObjectName(f"mark:{mark.id}")
        if not mark.graded:
            button.setProperty("tone", "muted")
        if mark.weight != 1:
            button.setToolTip(t("marks_weight_tip", weight=f"{mark.weight:g}"))
        button.clicked.connect(partial(self.control.edit_grade, self.state.subject_id, mark))
        return button

    def _waiting_row(self, part: marks.PartState, slot: marks.Slot) -> QHBoxLayout:
        """A past date without a grade: its name and day, a field, Save and "Not graded"."""
        item = slot.item
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-sm"))
        when = local_date(date.fromisoformat(item.due_date), "ddd d MMM")
        row.addWidget(label(i18n.facts(item.title, when), "", wrap=True), stretch=1)
        field = QLineEdit()
        field.setObjectName(f"grade_field:{item.key}")
        field.setPlaceholderText(t("marks_grade_field"))
        field.setFixedWidth(theme.size("number-field-width"))
        field.setToolTip(t("marks_grade_wrong", levels=", ".join(self.control.settings.levels)))
        save = small_button(t("marks_save_grade"))
        save.setObjectName(f"save_grade:{item.key}")
        skip = small_button(t("marks_not_graded_button"))
        skip.setObjectName(f"not_graded:{item.key}")
        skip.setToolTip(t("marks_not_graded_tip"))
        save.clicked.connect(partial(self._save_grade, part.part.id, item, field))
        field.returnPressed.connect(partial(self._save_grade, part.part.id, item, field))
        skip.clicked.connect(partial(self.control.not_graded, self.state.subject_id, part.part.id, item))
        self.fields[item.key] = field
        for widget in (field, save, skip):
            row.addWidget(widget)
        return row

    def _unsure_row(self, unsure: marks.Unsure) -> QHBoxLayout:
        """P41: a date that several parts take: its name and day, and the parts to choose from."""
        item = unsure.item
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-sm"))
        when = local_date(date.fromisoformat(item.due_date), "ddd d MMM")
        row.addWidget(label(i18n.facts(item.title, when), "", wrap=True), stretch=1)
        box = hand(QComboBox())
        box.setObjectName(f"part_choice:{item.key}")
        box.setPlaceholderText(t("marks_choose_part"))
        box.setToolTip(t("marks_which_part_tip"))
        for part in unsure.parts:
            box.addItem(part.name, part.id)
        box.setCurrentIndex(-1)
        box.activated.connect(partial(self._part_chosen, item, box))
        row.addWidget(box)
        return row

    def _part_chosen(self, item, box: QComboBox, index: int) -> None:
        self.control.choose_part(self.state.subject_id, box.itemData(index), item)

    def _save_grade(self, part_id: int, item, field: QLineEdit) -> None:
        if not self.control.grade_date(self.state.subject_id, part_id, item, field.text()):
            restyle(field, "problem", "true")
            field.setFocus()

    def _no_parts(self) -> QWidget:
        """No parts yet: the course's parts with "Use these", or what to do."""
        state = self.state
        if state.proposal:
            parts = ", ".join(rule_text((part.name, part.weight, None, "")) for part in state.proposal)
            use = small_button(t("marks_use_proposal"), "check")
            use.setObjectName("use_proposal")
            use.clicked.connect(partial(self.control.use_proposal, state.subject_id))
            change = small_button(t("marks_change_proposal"), "pencil")
            change.setObjectName("change_proposal")
            change.clicked.connect(partial(self.control.edit_parts, state.subject_id, True))
            box = hint_row(t("marks_proposal", parts=parts), use)
            box.layout().addWidget(change)
            return box
        button = small_button(t("marks_set_up"), "plus")
        button.setObjectName("set_up_parts")
        button.clicked.connect(partial(self.control.edit_parts, state.subject_id))
        if self.with_title:
            return hint_row(t("marks_empty_text"), button)   # the Marks page: one line per subject like this
        return empty_state("chart-line", t("marks_empty_title", subject=state.subject), t("marks_empty_text"), button)


def _line() -> QFrame:
    line = QFrame()
    line.setProperty("role", "pane_line")
    return line
