"""
M4 (the eighth round): the quick search at the top of the sidebar; Ctrl+F puts the cursor in it. A word finds
subjects, lectures, sections, dates and activities on this PC (app/search.py); the results come in a list under
the box; a click on one, or Enter, opens its place.
"""
from PySide6.QtCore import QModelIndex, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QCompleter, QLineEdit

from app import search
from app.i18n import t
from app.ui.theme import theme

WAIT_MS = 200          # the search runs once you stop typing for this long
POPUP_WIDTH = 460      # the sidebar is narrow: the list is wider
ICONS = {"subject": "layout-grid", "lecture": "file-text", "section": "book-open", "date": "calendar",
         "activity": "check", "note": "pencil"}


class SearchBox(QLineEdit):
    chosen = Signal(object)   # a search.Hit: its place opens

    def __init__(self, conn, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.setObjectName("search_box")
        self.setPlaceholderText(t("search_placeholder"))
        self.setClearButtonEnabled(True)
        self.addAction(theme.icon("search", "text-muted"), QLineEdit.ActionPosition.LeadingPosition)
        self.hits: list[search.Hit] = []
        self.model = QStandardItemModel(self)
        self.completer = QCompleter(self.model, self)
        self.completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self.completer.setWidget(self)   # only its list: it never changes what you typed
        self.completer.activated[QModelIndex].connect(self._activated)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(WAIT_MS)
        self.timer.timeout.connect(self.run)
        self.textEdited.connect(lambda _text: self.timer.start())
        self.returnPressed.connect(self._first)

    def run(self) -> None:
        """Search now, and show what it found under the box."""
        self.timer.stop()
        self.hits = search.find(self.conn, self.text())
        self.model.clear()
        for hit in self.hits:
            text = f"{hit.title}  ·  {hit.where}" if hit.where else hit.title
            # One isolated run (FSI, never closed): shortened, its "…" stays at its own end, also in Arabic.
            row = QStandardItem(theme.icon(ICONS[hit.kind], "text-muted"), "\u2068" + text)
            row.setToolTip(t(f"search_kind_{hit.kind}"))
            self.model.appendRow(row)
        if not self.hits:
            if len(self.text().strip()) >= 2:
                empty = QStandardItem(t("search_nothing"))
                empty.setEnabled(False)
                self.model.appendRow(empty)
            else:
                self.completer.popup().hide()
                return
        width = max(self.width(), POPUP_WIDTH)
        left = self.width() - width if self.layoutDirection() == Qt.LayoutDirection.RightToLeft else 0
        self.completer.complete(QRect(left, 0, width, self.height()))

    def _activated(self, index: QModelIndex) -> None:
        if 0 <= index.row() < len(self.hits):
            self._open(self.hits[index.row()])

    def _first(self) -> None:
        """Enter: the result chosen in the list with the arrows (P43: the line got Enter first and opened the first
        result), else the first one."""
        if self.timer.isActive():
            self.run()
        popup = self.completer.popup()
        chosen = popup.selectionModel().selectedIndexes() if popup.isVisible() else []
        row = chosen[0].row() if chosen else 0
        if 0 <= row < len(self.hits):
            self._open(self.hits[row])

    def _open(self, hit: search.Hit) -> None:
        self.completer.popup().hide()
        self.clear()
        self.hits = []
        self.clearFocus()
        self.chosen.emit(hit)
