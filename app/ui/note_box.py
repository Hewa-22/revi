"""
M5 (the eighth round): the box of your note on a whole document or on one section. It is kept as you type (a moment
after the last key, and when the box loses the keyboard or closes) and grows with its text.
"""
from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QTextEdit

from app import notes_store

SAVE_MS = 500
MIN_LINES = 3
MAX_LINES = 14   # a longer note scrolls inside its box


class NoteBox(QTextEdit):
    saved = Signal()

    def __init__(self, conn, file_id: int, section_id: int, placeholder: str = "", parent=None):
        super().__init__(parent)
        self.conn = conn
        self.file_id = file_id
        self.section_id = section_id
        self.setObjectName(f"note:{section_id}")
        self.setProperty("role", "note")
        self.setAcceptRichText(False)
        self.setTabChangesFocus(True)
        self.setPlaceholderText(placeholder)
        self._saved = notes_store.note(conn, file_id, section_id)
        self.setPlainText(self._saved)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(SAVE_MS)
        self.timer.timeout.connect(self.save)
        self.textChanged.connect(self.timer.start)
        self.textChanged.connect(self._fit)
        self._fit()

    def save(self) -> None:
        self.timer.stop()
        text = self.toPlainText()
        if text != self._saved:
            notes_store.save(self.conn, self.file_id, self.section_id, text)
            self._saved = text
            self.saved.emit()

    def focusOutEvent(self, event) -> None:
        self.save()
        super().focusOutEvent(event)

    def hideEvent(self, event) -> None:
        # The page is built again (or left): what you typed is kept first.
        self.save()
        super().hideEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        """As tall as its text, from MIN_LINES to MAX_LINES lines."""
        document = self.document()
        line = self.fontMetrics().lineSpacing()
        margin = 2 * document.documentMargin()
        content = min(max(document.size().height(), MIN_LINES * line + margin), MAX_LINES * line + margin)
        frame = max(self.height() - self.viewport().height(), 2 * self.frameWidth())
        self.setFixedHeight(round(content + frame))
