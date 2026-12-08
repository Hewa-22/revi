"""
A window that shows the text the app can read from one file (no AI is used).
"""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPlainTextEdit, QVBoxLayout

from app import extract
from app.i18n import t
from app.ui.widgets import Card, close_row, integrate_title_bar


class TextDialog(QDialog):
    """Shows the extracted text of one file, with facts about it (pages, size, tokens...)."""

    def __init__(self, path: Path, name: str, parent=None, ocr_read=None):
        """`ocr_read`: what Windows OCR read in this scan (a row of ocr_texts), or None."""
        super().__init__(parent)
        self.setWindowTitle(t("text_title", file=name))
        self.resize(780, 620)

        self.info_label = QLabel()
        self.info_label.setWordWrap(True)
        self.info_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        info_card = Card()
        info_card.layout().addWidget(self.info_label)

        self.text_box = QPlainTextEdit()
        self.text_box.setReadOnly(True)
        # Course texts are French (left-to-right), even when the interface is Arabic.
        self.text_box.setLayoutDirection(Qt.LayoutDirection.LeftToRight)

        layout = QVBoxLayout(self)
        layout.addWidget(info_card)
        layout.addWidget(self.text_box, stretch=1)
        layout.addLayout(close_row(self))

        self.load(path, ocr_read)
        # No separate title bar, like the main window.
        integrate_title_bar(self)

    def load(self, path: Path, ocr_read=None) -> None:
        """Read the file and show its text (or why it cannot be read). A scan shows the text
        Windows OCR read in it."""
        # Show the "busy" mouse pointer while reading a big file.
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = extract.extract(path)
        except extract.ExtractError as error:
            self.info_label.setText(t("extract_error", error=t("error_" + error.reason)))
            self.text_box.hide()
            return
        finally:
            QApplication.restoreOverrideCursor()

        ocr_status = ""
        if result.scanned and ocr_read is not None and ocr_read["status"] in ("ok", "too_little"):
            ocr_status = ocr_read["status"]
            result = extract.with_ocr(result, ocr_read["text"])
        self.info_label.setText(describe(result, path, ocr_status))
        self.text_box.setPlainText(result.text)
        self.text_box.setVisible(bool(result.text))


def describe(result: extract.ExtractedText, path: Path, ocr_status: str = "") -> str:
    """The facts shown above the text, one per line."""
    lines = [t("tooltip_real_file", path=path.name), t("info_kind", kind=t("kind_" + result.kind))]
    if result.kind == "pptx":
        lines.append(t("info_slides", count=result.pages))
    elif result.pages:
        lines.append(t("info_pages", count=result.pages))
    if result.text:
        lines.append(t("info_size", chars=format_number(result.chars), tokens=format_number(result.tokens)))
    if result.page_chars > result.chars:
        # A web page: its text is the lesson, without the site's menus, header and footer.
        lines.append(t("info_frame_out", chars=format_number(result.page_chars - result.chars)))
    if result.title:
        lines.append(t("info_title", title=result.title))
    if result.headings:
        lines.append(t("info_toc", count=len(result.headings)))
    if result.ocr:
        lines.append(t("ocr_too_little_note" if ocr_status == "too_little" else "ocr_note"))
    elif result.kind == "image":
        lines.append(t("image_note"))
    elif result.scanned:
        lines.append(t("scanned_note"))
    return "\n".join(lines)


def format_number(number: int) -> str:
    """12345 -> '12 345' (a small space between thousands)."""
    return f"{number:,}".replace(",", " ")
