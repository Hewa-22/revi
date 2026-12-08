"""
The in-app reader for PDF lectures (Stage 8): one page at a time (like slides), the whole page or
as wide as the window, drawn by PyMuPDF (nothing to install). It opens at a section's page, and
remembers the page you reached ("where did I stop?"). Its own window, so you can keep the lecture
page open beside it. PyMuPDF is only used in the window's thread here.
"""
import sqlite3
from functools import partial
from pathlib import Path

import pymupdf
from PySide6.QtCore import QRegularExpression, Qt, QTimer
from PySide6.QtGui import QImage, QKeySequence, QPixmap, QRegularExpressionValidator, QShortcut
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QVBoxLayout

from app import study_store
from app.i18n import t
from app.ui.theme import theme
from app.ui.widgets import integrate_title_bar, push_button

# P37: a page the reader was opened at (a click on a section) becomes "where did I stop" only after this long on it,
# or once you turn a page.
STAY_MS = 20_000


class CannotOpen(Exception):
    """P37: the PDF is not there any more ("missing"), has a password ("password"), or cannot be read ("damaged")."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def open_pdf(path: Path) -> pymupdf.Document:
    """The PDF, or CannotOpen (an "unexpected error" before P37)."""
    if not path.is_file():
        raise CannotOpen("missing")
    try:
        document = pymupdf.open(path)
    except (RuntimeError, OSError, ValueError) as error:
        raise CannotOpen("missing" if not path.is_file() else "damaged") from error
    if document.needs_pass:
        document.close()
        raise CannotOpen("password")
    return document


class ReaderWindow(QDialog):
    """Shows one PDF, one page at a time."""

    def __init__(self, conn: sqlite3.Connection, file_id: int, path: Path, name: str, page: int = 1, parent=None):
        # Opened first: a PDF that cannot be read makes no window.
        document = open_pdf(path)
        super().__init__(parent)
        self.conn = conn
        self.file_id = file_id
        self.setWindowTitle(name)
        self.setModal(False)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)  # closed = gone
        self.resize(900, 760)
        # The file stays open while the window is open.
        self.document = document
        self.page_number = 1
        # P37: the page shown, saved as "where did I stop" once you stayed on it a while.
        self.stay_timer = QTimer(self)
        self.stay_timer.setSingleShot(True)
        self.stay_timer.setInterval(STAY_MS)
        self.stay_timer.timeout.connect(self._stayed)

        self.previous_button = push_button(t("reader_previous"))
        self.previous_button.clicked.connect(partial(self.turn, -1))
        self.next_button = push_button(t("reader_next"))
        self.next_button.clicked.connect(partial(self.turn, 1))
        for button in (self.previous_button, self.next_button):
            button.setAutoDefault(False)  # no "default button" frame
        # A text field for the page number: type a number and press Enter. A plain text field: the
        # styled number box we had left its own inner field 1 pixel wide, so the number was
        # invisible (bug of 2026-11-09). Only digits can be typed (at most 4).
        self.page_box = QLineEdit()
        self.page_box.setValidator(QRegularExpressionValidator(QRegularExpression("[0-9]{1,4}"), self.page_box))
        self.page_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_box.setFixedWidth(self.page_box.fontMetrics().horizontalAdvance("9999") + 3 * theme.size("space-lg"))
        self.page_box.returnPressed.connect(self._typed_page)
        of_label = QLabel(t("reader_of", count=self.document.page_count))
        of_label.setProperty("role", "muted")
        # The whole page (like slides), or as wide as the window (long text pages).
        self.fit_width = False
        self.fit_button = push_button(t("reader_fit_width"))
        self.fit_button.setAutoDefault(False)
        self.fit_button.clicked.connect(self.toggle_fit)
        bar = QHBoxLayout()
        bar.addWidget(self.previous_button)
        bar.addWidget(self.page_box)
        bar.addWidget(of_label)
        bar.addWidget(self.next_button)
        bar.addStretch()
        bar.addWidget(self.fit_button)

        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.picture)
        layout = QVBoxLayout(self)
        layout.addLayout(bar)
        layout.addWidget(self.scroll, stretch=1)
        # After a resize the page is drawn again, once (not for every pixel of the drag).
        self.redraw_timer = QTimer(self)
        self.redraw_timer.setSingleShot(True)
        self.redraw_timer.setInterval(120)
        self.redraw_timer.timeout.connect(self.draw)
        # The arrows and Page Up / Page Down turn the pages wherever the focus is (except Left and
        # Right inside the page field, where they move the cursor). Shortcuts, because the buttons
        # and the scrolling area used these keys themselves, so they never turned a page.
        for key, step in ((Qt.Key.Key_Right, 1), (Qt.Key.Key_PageDown, 1), (Qt.Key.Key_Left, -1), (Qt.Key.Key_PageUp, -1)):
            QShortcut(QKeySequence(key), self).activated.connect(partial(self.turn, step))
        integrate_title_bar(self)
        self.go_to(page)
        # The page has the focus at first, not the page field.
        self.scroll.setFocus()

    def turn(self, step: int) -> None:
        """The next page (+1) or the previous one (-1)."""
        self.go_to(self.page_number + step, by_you=True)

    def _typed_page(self) -> None:
        """Enter in the page field: go there, then the arrows turn pages again."""
        self.go_to(int(self.page_box.text()), by_you=True)
        self.scroll.setFocus()

    def go_to(self, page: int, by_you: bool = False) -> None:
        """Show this page (kept between the first and the last). P37: a page you turned to is remembered at once;
        one the reader was opened at (a section's page) once you stayed on it STAY_MS."""
        page = min(max(int(page), 1), max(1, self.document.page_count))
        self.page_number = page
        self.page_box.setText(str(page))
        self.previous_button.setEnabled(page > 1)
        self.next_button.setEnabled(page < self.document.page_count)
        self.draw()
        if by_you:
            self.stay_timer.stop()
            study_store.save_reading_page(self.conn, self.file_id, page)
        else:
            self.stay_timer.start()
        self.scroll.verticalScrollBar().setValue(0)

    def _stayed(self) -> None:
        study_store.save_reading_page(self.conn, self.file_id, self.page_number)

    def toggle_fit(self) -> None:
        """Switch between the whole page and the window's width."""
        self.fit_width = not self.fit_width
        self.fit_button.setText(t("reader_fit_page") if self.fit_width else t("reader_fit_width"))
        self.draw()

    def draw(self) -> None:
        """Draw the page, sharp on this screen: the WHOLE page by default (a slide drawn as wide as
        a maximized window was taller than the screen, so its bottom was hidden: 2026-11-09),
        or as wide as the window."""
        if self.document.page_count == 0:
            return
        page = self.document[self.page_number - 1]
        scale = self.devicePixelRatioF()
        room = 2 * theme.size("space-md")
        width = max(200, self.scroll.viewport().width() - room)
        height = max(200, self.scroll.viewport().height() - room)
        zoom = width / page.rect.width
        if not self.fit_width:
            zoom = min(zoom, height / page.rect.height)
        zoom *= scale
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        # .copy(): the picture keeps its own pixels after PyMuPDF frees its own.
        image = QImage(pixmap.samples, pixmap.width, pixmap.height, pixmap.stride, QImage.Format.Format_RGB888).copy()
        picture = QPixmap.fromImage(image)
        picture.setDevicePixelRatio(scale)
        self.picture.setPixmap(picture)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.redraw_timer.start()

    def closeEvent(self, event) -> None:
        self.stay_timer.stop()
        self.document.close()
        super().closeEvent(event)
