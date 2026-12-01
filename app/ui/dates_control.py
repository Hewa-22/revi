"""
What happens when you click in your dates and activities (Stage 8b): "Looks right", Done, Edit,
Add, Delete and "Open where it was found". It saves (app/dates_store.py), then sends `changed`:
the main window refreshes the pages, the subject cards and the Fiche de cours.
"""
import sqlite3
from pathlib import Path, PurePosixPath

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog

from app import dates_store
from app.dates_store import Item
from app.i18n import t
from app.ui.date_dialogs import ActivityDialog, DeadlineDialog
from app.ui.widgets import done_with, question


def ask_delete(parent, item: Item) -> bool:
    """The question before deleting. "Cancel" is the default: Enter and Esc never delete.
    (The tests replace this function.)"""
    title = t("delete_date_title") if item.what == "deadline" else t("delete_activity_title")
    return question(parent, title, t("delete_text", title=item.title), "" if item.yours else t("delete_ai_note"),
                    [("delete", t("delete_yes"), True), ("cancel", t("cancel"), False)], icon="trash") == "delete"


class DatesControl(QObject):
    """Your actions on dates and activities. M3: a tick, "Mark the past ones done" and a delete can be undone."""

    changed = Signal()  # something was saved: refresh
    undoable = Signal(str, object)   # M3: (what was done, the rows as they were): the done message offers "Undo"

    def __init__(self, conn: sqlite3.Connection, etudes: Path, window=None):
        super().__init__(window)
        self.conn = conn
        self.etudes = etudes
        self.window = window

    def confirm(self, item: Item) -> None:
        dates_store.confirm(self.conn, item)
        self.changed.emit()

    def set_done(self, item: Item, done: bool) -> None:
        before = dates_store.snapshot(self.conn, [item])
        dates_store.set_done(self.conn, item, done)
        self.changed.emit()
        self.undoable.emit(t("undo_done" if done else "undo_not_done", title=item.title), before)

    def set_all_done(self, items: list[Item]) -> None:
        """"Mark the past ones done" for a group of activities."""
        items = [item for item in items if not item.done]
        before = dates_store.snapshot(self.conn, items)
        for item in items:
            dates_store.set_done(self.conn, item, True)
        self.changed.emit()
        if items:
            self.undoable.emit(t("undo_all_done", count=len(items)), before)

    def undo(self, rows: list) -> None:
        """M3: "Undo": the rows as they were before the last action."""
        dates_store.restore(self.conn, rows)
        self.changed.emit()

    def edit(self, item: Item) -> None:
        self._open(DeadlineDialog if item.what == "deadline" else ActivityDialog, item, item.subject_id)

    def add_deadline(self, subject_id: int | None = None) -> None:
        self._open(DeadlineDialog, None, subject_id)

    def add_activity(self, subject_id: int | None = None) -> None:
        self._open(ActivityDialog, None, subject_id)

    def delete(self, item: Item) -> None:
        if ask_delete(self.window, item):
            before = dates_store.snapshot(self.conn, [item])
            dates_store.delete(self.conn, item)
            self.changed.emit()
            self.undoable.emit(t("undo_deleted", title=item.title), before)

    def open_source(self, item: Item) -> None:
        """The page or file it was found in: the real website, else the file on this PC."""
        if not item.sources:
            return
        source = item.sources[0]
        if source.url:
            QDesktopServices.openUrl(QUrl(source.url))
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.etudes / PurePosixPath(source.rel_path))))

    def _open(self, dialog_class, item: Item | None, subject_id: int | None) -> None:
        dialog = dialog_class(self.conn, item, subject_id, self.window)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                dialog.save()
                self.changed.emit()
        finally:
            done_with(dialog)   # P43
