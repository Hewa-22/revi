"""
The windows of the marks (Stage 15): the parts of a subject's grade (with the hand-in condition,
your goal and the subject's weight in the average of all subjects), and one grade.
"""
import sqlite3
from datetime import date
from functools import partial

from PySide6.QtCore import QRegularExpression, Qt
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QVBoxLayout,
)

from app import i18n, marks
from app.analysis import plain
from app.i18n import t
from app.ui.date_rows import local_date
from app.ui.theme import theme
from app.ui.two_panes import label, muted
from app.ui.widgets import CheckedDialog, hand, integrate_title_bar, save_cancel, small_button

WEIGHT = r"\d{0,3}([.,]\d{0,2})?"
GRADE = r"[1-6]([.,]\d{0,2})?"


def number(text: str) -> float | None:
    """A number typed with a point or a comma; None when empty or wrong."""
    try:
        return float(text.strip().replace(",", "."))
    except ValueError:
        return None


def _field(text: str, pattern: str, hint: str = "", width: str = "number-field-width") -> QLineEdit:
    edit = QLineEdit(text)
    edit.setValidator(QRegularExpressionValidator(QRegularExpression(pattern), edit))
    if hint:
        edit.setPlaceholderText(hint)
    if width:
        edit.setFixedWidth(theme.size(width))
    return edit


def rule_text(rule: tuple) -> str:
    """One of the course's grading rules: "Examen écrit · 60 % · min. 4.0 · its note"."""
    component, weight, minimum, note = rule
    return i18n.facts(component, t("marks_part_weight", weight=f"{weight:g}") if weight else "",
                      t("marks_part_minimum", grade=marks.grade_text(minimum)) if minimum else "", note)


class PartRow:
    """The fields of one part in the parts window."""

    def __init__(self, part_id: int | None, name: str, weight: float | None, minimum: float | None, kind: str):
        self.part_id = part_id
        self.name_edit = QLineEdit(name)
        self.weight_edit = _field(f"{weight:g}" if weight else "", WEIGHT)
        self.minimum_edit = _field(marks.grade_text(minimum) if minimum else "", GRADE, "—")
        self.kind_box = hand(QComboBox())
        for value in ("",) + marks.DATE_KINDS:
            self.kind_box.addItem(t("parts_dates_" + (value or "none")), value)
        self.kind_box.setCurrentIndex(max(0, self.kind_box.findData(kind)))
        # A new part's kind of dates follows its name ("QCM": tests) until you choose one yourself.
        self.kind_chosen = bool(part_id)
        self.kind_box.activated.connect(self._chosen)
        self.name_edit.textEdited.connect(self._guess)
        self.remove_button = small_button("", "x")
        self.remove_button.setToolTip(t("parts_remove"))

    def widgets(self) -> list:
        return [self.name_edit, self.weight_edit, self.minimum_edit, self.kind_box, self.remove_button]

    def _chosen(self) -> None:
        self.kind_chosen = True

    def _guess(self, name: str) -> None:
        if not self.kind_chosen:
            self.kind_box.setCurrentIndex(max(0, self.kind_box.findData(marks.guess_kind(name))))

    def value(self) -> marks.PartInput:
        minimum = number(self.minimum_edit.text())
        return marks.PartInput(self.part_id, self.name_edit.text().strip(), number(self.weight_edit.text()) or 0.0,
                               minimum, self.kind_box.currentData())


class PartsDialog(CheckedDialog):
    """The parts of a subject's grade and their weights (together 100 %), each with an optional
    minimum and the kind of dates its grades come from; the hand-in condition; your goal; the
    subject's weight in the average of all subjects."""

    def __init__(self, conn: sqlite3.Connection, state: marks.SubjectMarks, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.state = state
        self.rows: list[PartRow] = []
        self.setWindowTitle(t("parts_window", subject=state.subject))
        self.setModal(True)
        self.setMinimumWidth(theme.size("parts-dialog-width"))
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.size("space-md"))
        layout.addWidget(muted(t("parts_intro")))
        if state.course_rules:
            layout.addWidget(label(t("parts_course_says"), "strong"))
            for rule in state.course_rules:
                layout.addWidget(muted("• " + rule_text(rule), "small"))
        if state.proposal and not state.parts:
            use = small_button(t("parts_use_course"), "check")
            use.setObjectName("use_course")
            use.clicked.connect(partial(self.fill, state.proposal))
            layout.addWidget(use, alignment=Qt.AlignmentFlag.AlignLeading)

        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(theme.size("space-sm"))
        self.grid.setVerticalSpacing(theme.size("space-xs"))
        for column, key in enumerate(("parts_name", "parts_weight", "parts_minimum", "parts_dates")):
            self.grid.addWidget(label(t(key), "small", wrap=False), 0, column)
        self.grid.setColumnStretch(0, 1)
        layout.addLayout(self.grid)
        add = small_button(t("parts_add"), "plus")
        add.setObjectName("add_part")
        add.clicked.connect(lambda: self.add_row())
        self.total_label = label("", "small", wrap=False)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addStretch()
        row.addWidget(self.total_label)
        layout.addLayout(row)
        for part in state.parts:
            self.add_row(part.part.id, part.part.name, part.part.weight, part.part.minimum, part.part.dates_kind)

        self.hand_ins_box = hand(QCheckBox(t("parts_hand_ins")))
        self.hand_ins_box.setChecked(state.hand_ins_required)
        layout.addWidget(self.hand_ins_box)
        self.goal_edit = _field(marks.grade_text(state.goal) if state.goal else "", GRADE, "—")
        self.weight_edit = _field(f"{state.weight:g}" if state.weight else "", WEIGHT, "1")
        form = QFormLayout()
        form.setSpacing(theme.size("space-sm"))
        form.addRow(t("parts_goal"), self.goal_edit)
        form.addRow(t("parts_subject_weight"), self.weight_edit)
        layout.addLayout(form)
        layout.addWidget(muted(t("parts_subject_weight_hint"), "small"))
        self.problem = label("", "error")
        self.problem.hide()
        layout.addWidget(self.problem)
        layout.addLayout(save_cancel(self, self._try_save, name="save"))
        self._show_total()
        integrate_title_bar(self)

    def add_row(self, part_id: int | None = None, name: str = "", weight: float | None = None,
                minimum: float | None = None, kind: str = "") -> PartRow:
        row = PartRow(part_id, name, weight, minimum, kind)
        line = self.grid.rowCount()
        for column, widget in enumerate(row.widgets()):
            self.grid.addWidget(widget, line, column)
        row.weight_edit.textChanged.connect(self._show_total)
        row.remove_button.clicked.connect(partial(self.remove_row, row))
        self.rows.append(row)
        self._show_total()
        return row

    def remove_row(self, row: PartRow) -> None:
        for widget in row.widgets():
            self.grid.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        self.rows.remove(row)
        self._show_total()

    def fill(self, proposed: list) -> None:
        """"Use the course's parts": its parts replace the rows."""
        for row in list(self.rows):
            self.remove_row(row)
        for part in proposed:
            self.add_row(None, part.name, part.weight, part.minimum, part.dates_kind)

    def _total(self) -> float:
        return sum(number(row.weight_edit.text()) or 0.0 for row in self.rows)

    def _show_total(self) -> None:
        self.total_label.setText(t("parts_total", total=f"{self._total():g}") if self.rows else "")

    def removed_grades(self) -> int:
        """How many grades the parts you removed hold (they are deleted with them)."""
        kept = {row.part_id for row in self.rows if row.part_id}
        return marks.graded_in(self.conn, [part.part.id for part in self.state.parts if part.part.id not in kept])

    def check(self) -> str:
        """What is wrong, or ""."""
        parts = [row.value() for row in self.rows]
        if any(not part.name for part in parts):
            return t("parts_name_needed")
        if len({plain(part.name) for part in parts}) < len(parts):
            return t("parts_name_twice")
        if any(part.weight <= 0 for part in parts):
            return t("parts_weight_wrong")
        if parts and abs(self._total() - 100) > 0.01:
            return t("parts_total_wrong", total=f"{self._total():g}")
        grades = [part.minimum for part in parts] + [number(self.goal_edit.text())]
        texts = [row.minimum_edit.text() for row in self.rows] + [self.goal_edit.text()]
        if any(text.strip() and (grade is None or not marks.LOWEST <= grade <= marks.HIGHEST)
               for grade, text in zip(grades, texts)):
            return t("parts_grade_wrong")
        if self.weight_edit.text().strip() and not (number(self.weight_edit.text()) or 0) > 0:
            return t("parts_subject_weight_wrong")
        return ""

    def save(self) -> None:
        weight = number(self.weight_edit.text())
        marks.save_parts(self.conn, self.state.subject_id, [row.value() for row in self.rows],
                         self.hand_ins_box.isChecked(), number(self.goal_edit.text()), weight if weight else None)


class GradeDialog(CheckedDialog):
    """Add a grade, or change or delete one. A grade is a number from 1 to 6 or a level (TBA, A,
    NA); the grade of a date may stay empty: "not graded"."""

    def __init__(self, conn: sqlite3.Connection, settings: marks.MarkSettings, state: marks.SubjectMarks,
                 mark: marks.Mark | None = None, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.settings = settings
        self.state = state
        self.mark = mark
        self.deleted = False
        self.setWindowTitle(t("grade_edit_title") if mark else t("grade_add_title"))
        self.setModal(True)
        self.setMinimumWidth(theme.size("dialog-width"))
        self.part_box = hand(QComboBox())
        for part in state.parts:
            self.part_box.addItem(part.part.name, part.part.id)
        self.part_box.setCurrentIndex(max(0, self.part_box.findData(mark.part_id if mark else None)))
        self.title_edit = QLineEdit(mark.title if mark else "")
        self.title_edit.setPlaceholderText(t("grade_title_hint"))
        levels = ", ".join(settings.levels)
        text = (mark.level or (marks.grade_text(mark.grade) if mark.grade is not None else "")) if mark else ""
        self.grade_edit = QLineEdit(text)
        self.grade_edit.setPlaceholderText(t("grade_value_hint", levels=levels))
        self.weight_edit = _field(f"{mark.weight:g}" if mark else "1", WEIGHT, "", "")
        self.weight_edit.setToolTip(t("grade_weight_hint"))
        form = QFormLayout()
        form.setSpacing(theme.size("space-sm"))
        form.addRow(t("grade_part"), self.part_box)
        form.addRow(t("grade_title"), self.title_edit)
        form.addRow(t("grade_value"), self.grade_edit)
        form.addRow(t("grade_weight"), self.weight_edit)
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.size("space-md"))
        layout.addLayout(form)
        layout.addWidget(muted(t("grade_weight_hint"), "small"))
        if mark is not None and mark.day:
            layout.addWidget(muted(t("grade_of_date", date=local_date(date.fromisoformat(mark.day), "ddd d MMM yyyy")),
                                   "small"))
        self.problem = label("", "error")
        self.problem.hide()
        layout.addWidget(self.problem)
        buttons = save_cancel(self, self._try_save, name="save")
        if mark is not None:
            delete = small_button(t("grade_delete"), "x")
            delete.setObjectName("delete_grade")
            delete.clicked.connect(self._delete)
            buttons.insertWidget(0, delete)
        layout.addLayout(buttons)
        integrate_title_bar(self)

    def parsed(self) -> tuple[float | None, str] | None:
        return marks.parse_grade(self.grade_edit.text(), self.settings)

    def check(self) -> str:
        if not self.title_edit.text().strip():
            return t("title_needed")
        if not self.grade_edit.text().strip():
            # Only the grade of a date may be empty: that date gives no grade.
            if not (self.mark is not None and self.mark.day):
                return t("grade_needed")
        elif self.parsed() is None:
            return t("marks_grade_wrong", levels=", ".join(self.settings.levels))
        if not (number(self.weight_edit.text()) or 0) > 0:
            return t("grade_weight_wrong")
        return ""

    def _delete(self) -> None:
        self.deleted = True
        self.accept()

    def save(self) -> None:
        if self.deleted:
            marks.delete_mark(self.conn, self.mark.id)
            return
        grade, level = self.parsed() or (None, "")
        marks.save_mark(self.conn, self.state.subject_id, self.mark.id if self.mark else None,
                        self.part_box.currentData(), self.title_edit.text(), grade, level,
                        number(self.weight_edit.text()) or 1.0)
