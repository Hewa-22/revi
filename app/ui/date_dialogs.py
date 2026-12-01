"""
The windows to add or edit a date or an activity (Stage 8b). A date the AI found shows the sentence
of the course it read, so you can check it; saving makes it yours (a new analysis keeps your version).
"""
import re
import sqlite3
from datetime import date

from PySide6.QtCore import QDate, QRegularExpression, Qt
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QRadioButton,
    QVBoxLayout,
)

from app import dates_store, db, planner
from app.dates_store import Item
from app.i18n import t
from app.ui.date_rows import kind_name
from app.ui.theme import theme
from app.ui.two_panes import label, muted
from app.ui.widgets import CheckedDialog, hand, integrate_title_bar, no_wheel, save_cancel, subject_dot

# A time like 9:05 or 23:59.
TIME = r"([01]?\d|2[0-3]):[0-5]\d"


class _ItemDialog(CheckedDialog):
    """What the two windows share: subject, type and title, a line for a problem, Save and Cancel."""

    def __init__(self, conn: sqlite3.Connection, item: Item | None, subject_id: int | None, kinds: tuple,
                 title: str, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.item = item
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(theme.size("dialog-width"))

        self.subject_box = hand(QComboBox())
        for subject in db.list_subjects(conn):
            self.subject_box.addItem(subject_dot(subject["color"] or 0), subject["name"], subject["id"])
        # P19: from "All subjects" no subject is chosen until you choose one.
        self.subject_box.setPlaceholderText(t("subject_choose"))
        self.subject_box.setCurrentIndex(self.subject_box.findData(item.subject_id if item else subject_id))
        # The subject of something the AI found stays: it comes from the course's own files.
        self.subject_box.setEnabled(item is None or (item.yours and not item.sources))
        self.kind_box = hand(QComboBox())
        for kind in kinds:
            self.kind_box.addItem(kind_name(kind), kind)
        self.kind_box.setCurrentIndex(max(0, self.kind_box.findData(item.kind if item else kinds[0])))
        self.title_edit = QLineEdit(item.title if item else "")

        self.form = QFormLayout()
        self.form.setSpacing(theme.size("space-sm"))
        self.form.addRow(t("field_subject"), self.subject_box)
        self.form.addRow(t("field_type"), self.kind_box)
        self.form.addRow(t("field_title"), self.title_edit)
        self.problem = label("", "error")
        self.problem.hide()

        buttons = save_cancel(self, self._try_save)
        self.layout_ = QVBoxLayout(self)
        self.layout_.setSpacing(theme.size("space-md"))
        self.layout_.addLayout(self.form)
        self.notes = QVBoxLayout()
        self.layout_.addLayout(self.notes)
        self.layout_.addWidget(self.problem)
        self.layout_.addLayout(buttons)

    def subject_id(self) -> int:
        return self.subject_box.currentData()

    def kind(self) -> str:
        return self.kind_box.currentData()

    def _date_edit(self, iso: str) -> QDateEdit:
        """A date field with a calendar that opens under it."""
        return _date_field(date.fromisoformat(iso) if iso else date.today())

    def _add_notes(self) -> None:
        """For something the AI found: the course's sentence and where it was found."""
        if self.item is None:
            return
        if self.item.quote:
            self.notes.addWidget(muted(t("course_says", quote=self.item.quote)))
        if self.item.sources:
            names = ", ".join(source.name or source.rel_path.rsplit("/", 1)[-1] for source in self.item.sources)
            self.notes.addWidget(muted(t("found_in_names", names=names), "small"))

    def check(self) -> str:
        """What is wrong, or ""."""
        if self.subject_id() is None:
            return t("subject_needed")
        return "" if self.title_edit.text().strip() else t("title_needed")


class DeadlineDialog(_ItemDialog):
    """Add or edit a date (exam, test, hand-in...)."""

    def __init__(self, conn: sqlite3.Connection, item: Item | None, subject_id: int | None, parent=None):
        super().__init__(conn, item, subject_id, dates_store.DEADLINE_KINDS,
                         t("date_edit_title") if item else t("date_add_title"), parent)
        if item is None:
            self.kind_box.setCurrentIndex(max(0, self.kind_box.findData("rendu")))
        self.date_edit = self._date_edit(item.due_date if item else "")
        self.time_edit = QLineEdit(item.due_time if item else "")
        self.time_edit.setPlaceholderText(t("time_hint"))
        self.time_edit.setValidator(QRegularExpressionValidator(QRegularExpression(TIME), self.time_edit))
        self.form.addRow(t("field_date"), self.date_edit)
        self.form.addRow(t("field_time"), self.time_edit)
        self._add_notes()
        integrate_title_bar(self)

    def check(self) -> str:
        time = self.time_edit.text().strip()
        if time and not re.fullmatch(TIME, time):
            return t("time_invalid")
        return super().check()

    def save(self) -> None:
        time = self.time_edit.text().strip()
        if time:
            hours, minutes = time.split(":")
            time = f"{int(hours):02d}:{minutes}"  # 9:05 -> 09:05
        dates_store.save_deadline(self.conn, self.item, self.subject_id(), self.kind(), self.title_edit.text(),
                                  self.date_edit.date().toString("yyyy-MM-dd"), time)


class VacationDialog(QDialog):
    """Add a vacation (Stage 12c): its name, first and last day, and "rest" (no study blocks) or
    "study" (planned like a weekend day)."""

    def __init__(self, conn: sqlite3.Connection, first: date, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.setWindowTitle(t("vacation_window"))
        self.setModal(True)
        self.setMinimumWidth(theme.size("dialog-width"))
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText(t("vacation_name_hint"))
        self.first_edit = _date_field(first)
        self.last_edit = _date_field(first)
        self.rest = hand(QRadioButton(t("vacation_rest")))
        self.study = hand(QRadioButton(t("vacation_study")))
        self.rest.setChecked(True)
        kinds = QVBoxLayout()
        kinds.addWidget(self.rest)
        kinds.addWidget(self.study)
        form = QFormLayout()
        form.setSpacing(theme.size("space-sm"))
        form.addRow(t("vacation_name"), self.name_edit)
        form.addRow(t("vacation_first"), self.first_edit)
        form.addRow(t("vacation_last"), self.last_edit)
        form.addRow(t("vacation_kind"), kinds)
        buttons = save_cancel(self, self.accept)
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.size("space-md"))
        layout.addLayout(form)
        layout.addLayout(buttons)
        integrate_title_bar(self)

    def save(self) -> tuple[date, date]:
        """Save it (the two days in any order); returns (first day, last day)."""
        first, last = sorted((self.first_edit.date().toPython(), self.last_edit.date().toPython()))
        planner.add_vacation(self.conn, first, last, "study" if self.study.isChecked() else "rest",
                             self.name_edit.text().strip())
        return first, last


def _date_field(day: date) -> QDateEdit:
    """A date field with a calendar that opens under it. Always left to right: in Arabic, Qt showed
    "21.12.2026" as "2026.12.21" (the checks of Stage 16). The direction must come before the
    format: Qt reads the format's order once, when it is given."""
    edit = no_wheel(QDateEdit(QDate(day.year, day.month, day.day)))
    edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    edit.setCalendarPopup(True)
    edit.setDisplayFormat("dd.MM.yyyy")
    return edit


class ActivityDialog(_ItemDialog):
    """Add or edit an activity (TP, série, quiz...)."""

    def __init__(self, conn: sqlite3.Connection, item: Item | None, subject_id: int | None, parent=None):
        super().__init__(conn, item, subject_id, dates_store.ACTIVITY_KINDS,
                         t("activity_edit_title") if item else t("activity_add_title"), parent)
        self.has_date = hand(QCheckBox(t("has_date")))
        self.has_date.setChecked(item is None or bool(item.due_date))
        self.date_edit = self._date_edit(item.due_date if item else "")
        self.date_edit.setEnabled(self.has_date.isChecked())
        self.has_date.toggled.connect(self.date_edit.setEnabled)
        when = QHBoxLayout()
        when.addWidget(self.has_date)
        when.addWidget(self.date_edit, stretch=1)
        self.week_box = hand(QComboBox())
        self.required = hand(QCheckBox(t("field_required")))
        self.required.setChecked(item.required if item else True)
        self.form.addRow(t("field_date"), when)
        self.form.addRow(t("field_week"), self.week_box)
        self.form.addRow("", self.required)
        self.subject_box.currentIndexChanged.connect(self._fill_weeks)
        self._fill_weeks()
        self._add_notes()
        integrate_title_bar(self)

    def _fill_weeks(self) -> None:
        """The subject's weeks (A01, A02...), as on its page; no weeks: no field."""
        weeks = dates_store.subject_units(self.conn, self.subject_id()) if self.subject_id() else []
        self.week_box.clear()
        self.week_box.addItem("—", "")
        for week in weeks:
            self.week_box.addItem(week, week)
        if self.item is not None:
            self.week_box.setCurrentIndex(max(0, self.week_box.findData(self.item.week)))
        self.form.setRowVisible(self.week_box, bool(weeks))

    def save(self) -> None:
        due = self.date_edit.date().toString("yyyy-MM-dd") if self.has_date.isChecked() else ""
        dates_store.save_activity(self.conn, self.item, self.subject_id(), self.kind(), self.title_edit.text(), due,
                                  self.week_box.currentData() or "", self.required.isChecked())
