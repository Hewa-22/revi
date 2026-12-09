"""
What happens when you click on a marks card (Stage 15): the grade of a date, "Not graded",
"+ Grade", a grade's chip (edit or delete it), the parts window and "Use these". It saves
(app/marks.py), then sends `changed`: the main window refreshes the Marks page, the subject page,
exam mode and the sidebar's count.
"""
import sqlite3
from datetime import date

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QDialog

from app import marks
from app.i18n import t
from app.ui.widgets import done_with, question
from app.ui.marks_card import mark_value_text
from app.ui.marks_dialogs import GradeDialog, PartsDialog


def ask(dialog: QDialog) -> bool:
    """Open a window; True when you saved it. (The tests replace this: they fill the window.)"""
    return dialog.exec() == QDialog.DialogCode.Accepted


def confirm_delete(parent, count: int) -> bool:
    """The question before removed parts take their grades with them. "Cancel" is the default."""
    return question(parent, t("parts_delete_title"), t("parts_delete_text", count=count), "",
                    [("delete", t("parts_delete_yes"), True), ("cancel", t("cancel"), False)], icon="trash") == "delete"


def confirm_grade_delete(parent, title: str, value: str) -> bool:
    """P42: the question before a grade is deleted (there is no Undo). "Cancel" is the default."""
    return question(parent, t("grade_delete_title"), t("grade_delete_text", title=title, grade=value), "",
                    [("delete", t("grade_delete_yes"), True), ("cancel", t("cancel"), False)], icon="trash") == "delete"


class MarksControl(QObject):
    """Your actions on the marks."""

    changed = Signal()

    def __init__(self, conn: sqlite3.Connection, settings_group: dict | None = None, window=None):
        super().__init__(window)
        self.conn = conn
        self.window = window
        self.settings = marks.make_settings({"marks": settings_group or {}})
        self.today = date.today      # the tests give a pretend day
        self.ask = ask
        self.confirm = confirm_delete
        self.confirm_grade = confirm_grade_delete

    def state(self, subject_id: int) -> marks.SubjectMarks | None:
        return marks.subject_marks(self.conn, subject_id, self.today(), self.settings)

    def states(self) -> list[marks.SubjectMarks]:
        return marks.all_subjects(self.conn, self.today(), self.settings)

    def waiting_count(self) -> int:
        return marks.waiting_count(self.conn, self.today(), self.settings)

    def grade_date(self, subject_id: int, part_id: int, item, text: str) -> bool:
        """The grade typed beside a date waiting for it; False when it is not a grade."""
        found = marks.parse_grade(text, self.settings)
        if found is None:
            return False
        marks.grade_date(self.conn, subject_id, part_id, item, *found)
        self.changed.emit()
        return True

    def not_graded(self, subject_id: int, part_id: int, item) -> None:
        marks.grade_date(self.conn, subject_id, part_id, item, None, "")
        self.changed.emit()

    def add_grade(self, subject_id: int) -> None:
        self._grade_window(subject_id, None)

    def edit_grade(self, subject_id: int, mark: marks.Mark) -> None:
        self._grade_window(subject_id, mark)

    def _grade_window(self, subject_id: int, mark: marks.Mark | None) -> None:
        state = self.state(subject_id)
        if state is None or not state.parts:
            return
        dialog = GradeDialog(self.conn, self.settings, state, mark, self.window)
        try:
            if not self.ask(dialog):
                return
            if dialog.deleted and not self.confirm_grade(self.window, mark.title,
                                                         mark_value_text(mark, self.settings)):
                return
            dialog.save()
        finally:
            done_with(dialog)   # P43
        self.changed.emit()

    def choose_part(self, subject_id: int, part_id: int, item) -> None:
        """P41: the part a date counts in, chosen on the card."""
        marks.choose_part(self.conn, subject_id, part_id, item)
        self.changed.emit()

    def edit_parts(self, subject_id: int, proposed: bool = False) -> None:
        """The parts window; `proposed`: filled with the course's parts ("Change…")."""
        state = self.state(subject_id)
        if state is None:
            return
        dialog = PartsDialog(self.conn, state, self.window)
        try:
            if proposed:
                dialog.fill(state.proposal)
            if not self.ask(dialog):
                return
            removed = dialog.removed_grades()
            if removed and not self.confirm(self.window, removed):
                return
            dialog.save()
        finally:
            done_with(dialog)   # P43
        self.changed.emit()

    def use_proposal(self, subject_id: int) -> None:
        marks.use_proposal(self.conn, subject_id)
        self.changed.emit()
