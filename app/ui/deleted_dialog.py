"""
"Deleted (N)" on the Files page: what you deleted with the app's buttons (a subject, a file), the
newest first, each with "Restore". A copy still in the Recycle Bin comes back with your progress; a
downloaded file whose copy left the Recycle Bin is downloaded again at the next update.
"""
from datetime import datetime
from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from app import deleting
from app.i18n import t
from app.ui.widgets import RowHover, close_row, dialog_header, integrate_title_bar, push_button


class DeletedDialog(QDialog):
    restored = Signal()   # something came back: the main window searches for files and refreshes

    def __init__(self, conn, etudes: Path, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.etudes = etudes
        self.items: list[deleting.Deleted] = []
        self.setWindowTitle(t("deleted_title"))
        self.resize(860, 480)
        layout = QVBoxLayout(self)
        layout.addLayout(dialog_header("undo", t("deleted_title"), t("deleted_hint")))   # G5
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels([t("col_deleted_kind"), t("col_deleted_name"), t("col_subject"),
                                              t("col_deleted_at"), t("col_restore")])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.row_hover = RowHover(self.table)   # a row is one unit (G1)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, stretch=1)
        self.empty = QLabel(t("no_deleted"))
        layout.addWidget(self.empty, stretch=1, alignment=Qt.AlignmentFlag.AlignTop)
        layout.addLayout(close_row(self))
        self.reload()
        integrate_title_bar(self)

    def reload(self) -> None:
        self.items = deleting.deleted(self.conn)
        self.table.setRowCount(len(self.items))
        for index, item in enumerate(self.items):
            when = datetime.fromisoformat(item.deleted_at).strftime("%d.%m.%Y %H:%M")
            for column, text in enumerate([t("deleted_kind_" + item.kind), item.name, item.subject, when]):
                cell = QTableWidgetItem(text)
                cell.setToolTip(text)
                self.table.setItem(index, column, cell)
            button = push_button(t("restore"))
            button.setObjectName(f"restore:{item.kind}:{item.id}")
            button.clicked.connect(partial(self.restore, index))
            self.table.setCellWidget(index, 4, button)
        self.table.setVisible(bool(self.items))
        self.empty.setVisible(not self.items)

    def restore(self, index: int) -> None:
        item = self.items[index]
        if item.kind == "subject":
            outcome = deleting.restore_subject(self.conn, self.etudes, item.id)
        else:
            outcome = deleting.restore_file(self.conn, self.etudes, item.id)
        result = QLabel(t("restore_" + outcome))
        result.setObjectName(f"restored:{item.kind}:{item.id}")
        self.table.setCellWidget(index, 4, result)
        if outcome != "gone":
            self.restored.emit()
