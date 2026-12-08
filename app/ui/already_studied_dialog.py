"""
"Where are you in your subjects?" (the fix round, F3; PLAN.md point 18): tick the documents you studied
before you used the app. It opens by itself once for a subject that got many documents at once, and
from "Already studied…" on a subject's page. The rules are in app/already_studied.py.
"""
from datetime import date
from functools import partial

from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from app import already_studied, i18n
from app.i18n import t
from app.ui.date_dialogs import _date_field
from app.ui.date_rows import local_date
from app.ui.theme import theme
from app.ui.two_panes import label, muted
from app.ui.widgets import dialog_header, hand, integrate_title_bar, primary_button, push_button, small_button

KIND_GROUPS = ("lectures", "exercises", "waiting")


class AlreadyStudiedDialog(QDialog):
    def __init__(self, conn, subjects: list[str], today: date, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("already_title"))
        self.resize(700, 640)
        # Each subject's documents in order, with their check box.
        self.rows: dict[str, list[tuple[already_studied.Document, QCheckBox]]] = {}
        layout = QVBoxLayout(self)
        layout.addLayout(dialog_header("check", t("already_title"), t("already_text")))   # G5
        when = QHBoxLayout()
        when.setSpacing(theme.size("space-sm"))
        self.before = _date_field(today)
        self.before.setObjectName("already_before")
        tick = small_button(t("already_tick"), "check")
        tick.setObjectName("already_tick")
        tick.clicked.connect(self.tick_before)
        when.addWidget(QLabel(t("already_before")))
        when.addWidget(self.before)
        when.addWidget(tick)
        when.addStretch()
        layout.addLayout(when)

        body = QWidget()
        lines = QVBoxLayout(body)
        lines.setSpacing(theme.size("space-xs"))
        for subject in subjects:
            lines.addWidget(label(subject, "strong", wrap=False))
            documents = already_studied.documents(conn, subject)
            if not documents:
                lines.addWidget(muted(t("already_none")))
            # Never asked: what is older than today comes ticked. Asked before: what you saved.
            fresh = not already_studied.was_asked(conn, subject)
            entries = []
            for document in documents:
                lines.addLayout(self._row(subject, document, fresh, today, entries))
            self.rows[subject] = entries
        lines.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        layout.addWidget(scroll, stretch=1)

        later = push_button(t("already_later"))
        later.setObjectName("already_later")
        later.clicked.connect(self.reject)
        save = primary_button(t("already_save"), default=False)   # P37: Enter in the date field saved the window
        save.setObjectName("already_save")
        save.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(later)
        buttons.addWidget(save)
        layout.addLayout(buttons)
        integrate_title_bar(self)

    def _row(self, subject: str, document, fresh: bool, today: date, entries: list) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-sm"))
        box = hand(QCheckBox(document.name))
        box.setObjectName(f"already:{document.id}")
        if document.in_app:
            box.setChecked(True)
            box.setEnabled(False)
            box.setToolTip(t("already_in_app"))
        else:
            box.setChecked(document.before or (fresh and document.day is not None and document.day < today))
        group = t("group_" + document.group) if document.group in KIND_GROUPS else document.group
        facts = [group] + ([local_date(document.day, "d MMM yyyy")] if document.day else [])
        up = small_button(t("already_up_to_here"))
        up.setObjectName(f"up_to:{document.id}")
        up.setToolTip(t("already_up_to_here_tip"))
        up.clicked.connect(partial(self.up_to, subject, document.id))
        row.addWidget(box, stretch=1)
        row.addWidget(muted(i18n.facts(*facts), "small"))
        row.addWidget(up)
        entries.append((document, box))
        return row

    def tick_before(self) -> None:
        """Tick what is older than the chosen date (and untick the rest)."""
        day = self.before.date().toPython()
        for entries in self.rows.values():
            for document, box in entries:
                if box.isEnabled():
                    box.setChecked(document.day is not None and document.day < day)

    def up_to(self, subject: str, file_id: int) -> None:
        """"Up to here": this document and all before it are studied, the ones after it not."""
        entries = self.rows[subject]
        index = next(number for number, (document, _box) in enumerate(entries) if document.id == file_id)
        for number, (_document, box) in enumerate(entries):
            if box.isEnabled():
                box.setChecked(number <= index)

    def ticked(self) -> set[int]:
        return {document.id for entries in self.rows.values() for document, box in entries
                if box.isEnabled() and box.isChecked()}

    def shown(self) -> list[int]:
        """The documents you could tick (not those studied in the app)."""
        return [document.id for entries in self.rows.values() for document, box in entries if box.isEnabled()]
