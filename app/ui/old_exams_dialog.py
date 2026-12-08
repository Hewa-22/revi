"""
O13 (stage 8), "Add old exams…" (the exam page's old exams and the subject page's "Exams"): the files you chose, each
with its year (guessed from its name) and its correction when there is one. "Add" copies them into the subject's folder
"Anciens examens\\<year>" (old_exams.add_files(); the originals stay where they are), and the search for files finds
them. The window that chooses the files is the main window's `pick_old_exams` (the tests replace it).
"""
from functools import partial
from pathlib import Path

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (QDialog, QFileDialog, QGridLayout, QHBoxLayout, QLineEdit, QPushButton, QVBoxLayout,
                               QWidget)

from app import old_exams
from app.i18n import t
from app.scanner import SUPPORTED_EXTENSIONS
from app.ui.theme import theme
from app.ui.two_panes import label, muted
from app.ui.widgets import (ElidedLabel, dialog_header, integrate_title_bar, isolated, primary_button, push_button,
                            small_button)

YEAR_TEXT = r"[^<>:\"/\\|?*]{0,40}"   # a year or a session ("2024", "2023-24", "Janvier 2024")
NAME_SHOWN = 26   # a correction's name on its button, then "…" (all of it under the mouse)


def short_name(name: str) -> str:
    return name if len(name) <= NAME_SHOWN else isolated(name[:NAME_SHOWN - 1].rstrip() + "…")


def file_filter() -> str:
    """The file window's filter: the kinds of files the app reads."""
    return t("old_exams_filter", patterns=" ".join(f"*{suffix}" for suffix in sorted(SUPPORTED_EXTENSIONS)))


def pick_files(parent, start: str = "") -> list[Path]:
    """The window that chooses old exams (or a correction), several at once."""
    chosen, _kind = QFileDialog.getOpenFileNames(parent, t("old_exams_add_title"), start or str(Path.home()),
                                                 file_filter())
    return [Path(path) for path in chosen]


class OldExamsDialog(QDialog):
    """The old exams to add to one subject: their years and corrections."""

    def __init__(self, subject: str, paths: list[Path], parent=None):
        super().__init__(parent)
        self.subject = subject
        self.setWindowTitle(t("old_exams_add_title"))
        self.setModal(True)
        # The batch of stage 8: at the dates' width a file's name was cut to 3 letters.
        self.setMinimumWidth(theme.size("dialog-width") * 3 // 2)
        # The tests replace it: it gives the files chosen ([] when you closed the window).
        self.pick = partial(pick_files, self)
        self.items: list[dict] = []   # each exam: {"path", "year" (its field), "correction" (a path or None)}
        layout = QVBoxLayout(self)
        margin = theme.size("space-xl")
        layout.setContentsMargins(margin, theme.size("space-sm"), margin, margin)
        layout.setSpacing(theme.size("space-lg"))
        layout.addLayout(dialog_header("graduation-cap", t("old_exams_add_title"),
                                       t("old_exams_add_text", subject=subject)))
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(theme.size("space-md"))
        self.grid.setVerticalSpacing(theme.size("space-sm"))
        self.grid.setColumnStretch(0, 1)
        holder = QWidget()
        holder.setLayout(self.grid)
        layout.addWidget(holder)
        more = small_button(t("old_exams_more"), "plus")
        more.setObjectName("old_exams_more")
        more.clicked.connect(self._more)
        row = QHBoxLayout()
        row.addWidget(more)
        row.addStretch()
        layout.addLayout(row)
        # The folder's path as one value: in Arabic its parts kept their order only so.
        path = "\\".join((subject, old_exams.OLD_EXAMS_FOLDER, t("old_exams_year_folder")))
        layout.addWidget(muted(t("old_exams_where", path=path), "small"))
        self.add_button = primary_button(t("old_exams_add_yes"), default=False)
        self.add_button.setObjectName("old_exams_add")
        self.add_button.clicked.connect(self.accept)
        cancel = push_button(t("cancel"))
        cancel.setObjectName("old_exams_cancel")
        cancel.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(self.add_button)
        layout.addLayout(buttons)
        for path in paths:
            self._add(path)
        self._fill()
        integrate_title_bar(self)

    def _add(self, path: Path) -> None:
        if any(item["path"] == path for item in self.items):
            return
        year = QLineEdit(old_exams.year_of(path.name))
        year.setPlaceholderText(t("old_exams_year_hint"))
        year.setValidator(QRegularExpressionValidator(QRegularExpression(YEAR_TEXT), year))
        year.setFixedWidth(theme.size("mark-field-width"))
        self.items.append({"path": path, "year": year, "correction": None})

    def _fill(self) -> None:
        """One line per exam: its name, its year, its correction (choose one, or take it away), and "Remove"."""
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget() is not None and not any(item.widget() is entry["year"] for entry in self.items):
                item.widget().hide()
                item.widget().deleteLater()
        if self.items:
            for column, words in enumerate((t("old_exams_file"), t("old_exams_year"), t("old_exams_correction"))):
                self.grid.addWidget(label(words, "strong", wrap=False), 0, column)
        for number, item in enumerate(self.items, start=1):
            name = ElidedLabel(item["path"].name)
            name.setToolTip(str(item["path"]))
            self.grid.addWidget(name, number, 0)
            item["year"].setObjectName(f"old_exam_year:{number}")
            self.grid.addWidget(item["year"], number, 1)
            correction = item["correction"]
            choose = small_button(short_name(correction.name) if correction is not None
                                  else t("old_exams_choose_correction"), "check" if correction is not None else "plus")
            choose.setObjectName(f"old_exam_correction:{number}")
            choose.setToolTip(str(correction) if correction is not None else t("old_exams_correction_tip"))
            choose.clicked.connect(partial(self._correction, number - 1))
            self.grid.addWidget(choose, number, 2)
            remove = small_button("", "x")
            remove.setObjectName(f"old_exam_remove:{number}")
            remove.setToolTip(t("old_exams_remove"))
            remove.clicked.connect(partial(self._remove, number - 1))
            self.grid.addWidget(remove, number, 3)
        if not self.items:
            self.grid.addWidget(muted(t("old_exams_none_chosen")), 0, 0, 1, 4)
        self.add_button.setEnabled(bool(self.items))
        self.add_button.setText(t("old_exams_add_count", count=len(self.items)) if self.items
                                else t("old_exams_add_yes"))
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)   # Enter in a year's field does nothing (neither adds nor closes)

    def _more(self) -> None:
        for path in self.pick():
            self._add(path)
        self._fill()

    def _correction(self, index: int) -> None:
        """Choose the exam's correction; a second click on a chosen one takes it away."""
        item = self.items[index]
        if item["correction"] is not None:
            item["correction"] = None
        else:
            chosen = self.pick(str(item["path"].parent))
            item["correction"] = chosen[0] if chosen else None
        self._fill()

    def _remove(self, index: int) -> None:
        item = self.items.pop(index)
        item["year"].deleteLater()
        self._fill()

    def result_items(self) -> list[old_exams.NewOldExam]:
        """What "Add" copies: each exam with its year and its correction."""
        return [old_exams.NewOldExam(item["path"], item["year"].text().strip(), item["correction"])
                for item in self.items]
