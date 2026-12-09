"""
Q6 (the user's answer, stage 5): "Your lines for the AI" (Settings, "Websites and AI"). For each kind of request: the
app's message as it is sent now (to read only), the lines you add after it, and tips beside them on what to add or
leave out. "Back to the default" empties your lines of that kind. The rules are in app/own_lines.py.
"""
from functools import partial

from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QPlainTextEdit, QVBoxLayout

from app import own_lines
from app.i18n import t
from app.ui.theme import theme
from app.ui.two_panes import label, muted
from app.ui.widgets import dialog_header, hand, integrate_title_bar, primary_button, push_button, small_button


class OwnLinesDialog(QDialog):
    """`messages`: the app's message of each kind (own_lines.KINDS); `lines`: yours, as config.json keeps them."""

    def __init__(self, messages: dict[str, str], lines: dict[str, str], parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("own_lines_title"))
        self.resize(theme.size("dialog-width") * 2, theme.size("dialog-width") + theme.size("dialog-width") // 2)
        self.messages = messages
        self.lines = {kind: str((lines or {}).get(kind) or "") for kind in own_lines.KINDS}
        self.kind = own_lines.KINDS[0]
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.size("space-md"))
        layout.addLayout(dialog_header("sparkles", t("own_lines_title"), t("own_lines_text")))
        self.kind_box = hand(QComboBox())
        self.kind_box.setObjectName("own_kind")
        for kind in own_lines.KINDS:
            self.kind_box.addItem(t("own_kind_" + kind), kind)
        self.kind_box.currentIndexChanged.connect(self._kind_changed)
        layout.addWidget(self.kind_box)

        columns = QHBoxLayout()
        columns.setSpacing(theme.size("space-lg"))
        left = QVBoxLayout()
        left.setSpacing(theme.size("space-xs"))
        left.addWidget(label(t("own_app_message"), "strong", wrap=False))
        self.message_box = QPlainTextEdit()
        self.message_box.setObjectName("own_message")
        self.message_box.setReadOnly(True)
        left.addWidget(self.message_box, stretch=3)
        left.addWidget(label(t("own_your_lines"), "strong", wrap=False))
        self.lines_box = QPlainTextEdit()
        self.lines_box.setObjectName("own_lines")
        self.lines_box.setPlaceholderText(t("own_lines_placeholder"))
        left.addWidget(self.lines_box, stretch=2)
        self.limit_note = muted(t("own_lines_limit", count=own_lines.MAX_CHARS), "small")
        left.addWidget(self.limit_note)
        columns.addLayout(left, stretch=3)
        right = QVBoxLayout()
        right.setSpacing(theme.size("space-xs"))
        right.addWidget(label(t("own_tips_title"), "strong", wrap=False))
        self.tips = muted("")
        self.tips.setObjectName("own_tips")
        right.addWidget(self.tips)
        right.addWidget(muted(t("own_tips_all"), "small"))
        right.addStretch()
        columns.addLayout(right, stretch=2)
        layout.addLayout(columns, stretch=1)

        default = small_button(t("own_lines_default"), "refresh-cw")
        default.setObjectName("own_default")
        default.setAutoDefault(False)   # Enter never empties your lines (the batch of stage 5)
        default.clicked.connect(partial(self.lines_box.setPlainText, ""))
        cancel = push_button(t("cancel"))
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        save = primary_button(t("save"), default=False)   # Enter in your lines is a new line, never "Save"
        save.setObjectName("own_save")
        save.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        buttons.addWidget(default)
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addLayout(buttons)
        self._show_kind()
        integrate_title_bar(self)
        self.lines_box.setFocus()   # where you type

    def _kind_changed(self, _index: int) -> None:
        self.lines[self.kind] = self.lines_box.toPlainText()
        self.kind = self.kind_box.currentData()
        self._show_kind()

    def _show_kind(self) -> None:
        self.message_box.setPlainText(self.messages.get(self.kind, ""))
        self.lines_box.setPlainText(self.lines.get(self.kind, ""))
        self.tips.setText(t("own_tips_" + self.kind))

    def result_lines(self) -> dict[str, str]:
        """Your lines of every kind, as they are now in the window (each at most own_lines.MAX_CHARS)."""
        self.lines[self.kind] = self.lines_box.toPlainText()
        return {kind: text.strip()[:own_lines.MAX_CHARS] for kind, text in self.lines.items()}
