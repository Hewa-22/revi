"""
R8 (round 3, PLAN.md point 30): "Make everything again…" in Settings, "Websites and AI", under each group's AI, model
and effort: every study product, every analysis, or both, made again in place with what is chosen there. Its window
says what is lost or changed, the calls and about how many days at the daily limit; "Make again" makes a copy of the
database first, then puts everything in the AI page's queue, where it goes on by itself within each day's calls
("Stop all" stops it). The rules: app/remake.py.
"""
import logging
import sqlite3
from datetime import datetime

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel,
                               QRadioButton, QVBoxLayout)

from app import i18n, remake, study_store
from app.i18n import t
from app.paths import DATA_DIR
from app.ui.ask_analysis import ai_name, use_lines
from app.ui.theme import theme
from app.ui.two_panes import muted
from app.ui.widgets import (VerticalScroll, dialog_header, done_with, hand, integrate_title_bar, primary_button,
                            push_button, question)

logger = logging.getLogger(__name__)


class RemakeDialog(QDialog):
    """What to make again, for which subjects, and whether to leave out what the same AI and model made; what the
    choices mean is said again at each change. "Make again" is never the default: Enter and Esc send nothing."""

    def __init__(self, subjects: list[str], summary, parent=None):
        """`summary(what, subject, leave_out)` -> (what is made again, what it means, whether anything is left)."""
        super().__init__(parent)
        self.summary = summary
        self.setWindowTitle(t("remake_title"))
        self.setMinimumWidth(round(theme.size("dialog-width") * 1.5))   # many lines: fewer of them wrap
        layout = QVBoxLayout(self)
        margin = theme.size("space-xl")
        layout.setContentsMargins(margin, theme.size("space-sm"), margin, margin)
        layout.setSpacing(theme.size("space-lg"))
        layout.addLayout(dialog_header("refresh-cw", t("remake_title"), t("remake_text")))
        self.what = QButtonGroup(self)
        choices = QVBoxLayout()
        choices.setSpacing(theme.size("space-xs"))
        self.what_buttons: dict[str, QRadioButton] = {}
        for key in remake.WHAT:
            button = hand(QRadioButton(t("remake_what_" + key)))
            button.setObjectName(f"remake_what:{key}")
            button.setChecked(key == remake.WHAT[0])
            self.what.addButton(button)
            self.what_buttons[key] = button
            choices.addWidget(button)
        layout.addLayout(choices)
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-sm"))
        row.addWidget(QLabel(t("remake_subject")))
        self.subject = hand(QComboBox())
        self.subject.setObjectName("remake_subject")
        self.subject.addItem(t("ai_every_subject"), "")
        for name in subjects:
            self.subject.addItem(name, name)
        row.addWidget(self.subject)
        row.addStretch()
        layout.addLayout(row)
        self.leave_out = hand(QCheckBox(t("remake_leave_out")))
        self.leave_out.setObjectName("remake_leave_out")
        self.leave_out.setChecked(True)
        layout.addWidget(self.leave_out)
        self.head = QLabel()   # what is made again, and with which AI
        self.head.setObjectName("remake_head")
        self.head.setWordWrap(True)
        layout.addWidget(self.head)
        self.facts = muted("")   # what it means: what changes, the calls and the days, what is left out, the copy
        self.facts.setObjectName("remake_facts")
        self.facts_area = VerticalScroll(self.facts)   # on a small screen these lines scroll: the buttons stay on it
        self.facts_area.setObjectName("remake_facts_area")
        layout.addWidget(self.facts_area)
        cancel = push_button(t("cancel"))
        cancel.setObjectName("remake_cancel")
        cancel.setAutoDefault(True)
        cancel.setDefault(True)
        cancel.clicked.connect(self.reject)
        self.make_button = primary_button(t("remake_yes"), default=False, icon_name="refresh-cw")
        self.make_button.setObjectName("remake_yes")
        self.make_button.setAutoDefault(False)
        self.make_button.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(self.make_button)
        layout.addLayout(buttons)
        self.what.buttonToggled.connect(self.update_facts)
        self.subject.currentIndexChanged.connect(self.update_facts)
        self.leave_out.toggled.connect(self.update_facts)
        self.update_facts()
        integrate_title_bar(self)

    def chosen(self) -> tuple[str, str, bool]:
        """(what, the subject or "" for every one, leave out what the same AI and model made)."""
        what = next(key for key, button in self.what_buttons.items() if button.isChecked())
        return what, self.subject.currentData() or "", self.leave_out.isChecked()

    def update_facts(self, *_changed) -> None:
        head, lines, possible = self.summary(*self.chosen())
        self.head.setText(i18n.lines(*head))
        self.facts.setText(i18n.lines(*lines))
        self.make_button.setEnabled(possible)
        self.fit()

    def text(self) -> str:
        """Everything the window says under its choices."""
        return f"{self.head.text()}\n{self.facts.text()}"

    def fit(self) -> None:
        """As tall as its lines need at its width, also after a choice added lines (R5: adjustSize() does not count
        the lines of a wrapping text); never taller than the screen: then the lines under the choices scroll (in
        Arabic "Both" was taller than a 175 % screen)."""
        for widget in (self.head, self.facts):
            widget.updateGeometry()
        layout = self.layout()
        margins = layout.contentsMargins()
        width = max(self.minimumWidth(), self.width() if self.isVisible() else 0, self.minimumSizeHint().width())
        frame = 2 * self.facts_area.frameWidth()
        inner = width - margins.left() - margins.right() - frame
        needed = self.facts.heightForWidth(inner) + frame if self.facts.text() else 0
        self.facts_area.setMinimumHeight(max(0, needed))
        layout.invalidate()
        layout.activate()
        height = layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else self.sizeHint().height()
        screen = self.screen() or QApplication.primaryScreen()
        room = screen.availableGeometry().height() - 2 * theme.size("space-xxl") if screen is not None else height
        if height > room:
            self.facts_area.setMinimumHeight(max(2 * theme.size("space-xxl"), needed - (height - room)))
            layout.invalidate()
            layout.activate()
            height = room
        self.resize(width, height)


class RemakeControl(QObject):
    """R8: opens the window, then makes everything again: a copy of the database, then the queues of the AI page."""

    done = Signal(str)   # the small message

    def __init__(self, conn: sqlite3.Connection, analysis_control, study_control, window=None):
        super().__init__(window)
        self.conn = conn
        self.analysis = analysis_control
        self.study = study_control
        self.window = window
        self.folder = DATA_DIR / "backups"   # beside the daily copies
        self.now = datetime.now
        self.ask = lambda dialog: dialog.exec() == QDialog.DialogCode.Accepted   # the tests: their own

    def open(self) -> None:
        dialog = RemakeDialog(remake.subjects(self.conn), self.summary, self.window)
        try:
            if not self.ask(dialog):
                return
            what, subject, leave_out = dialog.chosen()
        finally:
            done_with(dialog)
        self.start(what, subject, leave_out)

    def _providers(self) -> tuple:
        return self.analysis.provider_for("analysis"), self.analysis.provider_for("study")

    def waiting_products(self) -> dict[str, set[str]]:
        """The products waiting already, by their lecture's fingerprint: in the queue, being made, or kept for later
        (the next days, or after their file's analysis). R8 never makes them twice."""
        found: dict[str, set[str]] = {}
        requests = self.study.product_queue + [thread.request for thread in self.study.running.values()]
        for request in requests:
            if request.key[0] == "pack":
                found.setdefault(request.key[1], set()).update(request.extra.get("parts") or [])
        for file_id, _name, parts, _analyzed in study_store.pending_list(self.conn):
            row = self.conn.execute("SELECT sha256 FROM files WHERE id = ?", (file_id,)).fetchone()
            if row is not None:
                found.setdefault(row["sha256"], set()).update(parts)
        return found

    def choose(self, what: str, subject: str, leave_out: bool) -> remake.Chosen:
        analysis, made_by = self._providers()
        chosen = remake.Chosen()
        if what in ("analyses", "both"):
            chosen.files, chosen.same_files, chosen.waiting_files = remake.files_again(
                self.conn, self.analysis.rows(), self.analysis.state, subject, analysis.name,
                analysis.model_for("analysis"), leave_out)
        if what in ("products", "both"):
            chosen.products, chosen.same_products, chosen.waiting_products = remake.products_again(
                self.conn, subject, made_by.name, made_by.name, made_by.model_for("study"), leave_out,
                self.waiting_products())
        return chosen

    def summary(self, what: str, subject: str, leave_out: bool) -> tuple[list[str], list[str], bool]:
        """What the choices mean: what is made again and with which AI (the head); what changes, the calls and about
        how many days at each AI's daily limit, what is left out, the copy. And whether anything is left to make."""
        analysis, made_by = self._providers()
        chosen = self.choose(what, subject, leave_out)
        head, lines = [], []
        if chosen.files:
            head.append(t("remake_files", count=len(chosen.files), ai=ai_name(analysis, "analysis")))
        if chosen.products:
            head.append(t("remake_products", count=len(chosen.products), ai=ai_name(made_by, "study"),
                          products=sum(len(parts) for _row, parts in chosen.products)))
        if chosen.files or chosen.products:
            lines.append(t("remake_in_place"))
        if chosen.files:
            lines += [t("remake_parts"), t("remake_dates")]
        if any("questions" in parts for _row, parts in chosen.products):
            lines.append(t("remake_questions"))
        if what == "both" and chosen.files and chosen.products:
            lines.append(t("remake_both"))
        calls: dict[str, list] = {}   # each AI's calls (R4: each its own a day)
        if chosen.files:
            calls[analysis.name] = [analysis, self.analysis.calls_for(chosen.files)]
        if chosen.products:
            calls.setdefault(made_by.name, [made_by, 0])[1] += sum(self.study.pack_calls(row, made_by)
                                                                    for row, _parts in chosen.products)
        for name, (provider, count) in calls.items():
            per_day = self.analysis.max_calls_of(name)
            lines.append(t("remake_calls", calls=count, ai=provider.label, limit=per_day,
                           days=remake.days_for(count, self.analysis.calls_left(name), per_day)))
        if calls:
            lines.append(t("remake_by_itself"))
        for key, count in (("remake_same_files", chosen.same_files), ("remake_same_products", chosen.same_products),
                           ("remake_waiting_files", chosen.waiting_files),
                           ("remake_waiting_products", chosen.waiting_products)):
            if count:
                lines.append(t(key, count=count))
        if not calls:
            return [t("remake_nothing")], lines, False
        lines.append(t("remake_copy"))
        heavy = (use_lines(analysis, "analysis") if chosen.files else []) + (
            use_lines(made_by, "study") if chosen.products else [])
        return head, lines + list(dict.fromkeys(heavy)), True

    def start(self, what: str, subject: str, leave_out: bool) -> None:
        """A copy of the database first (nothing is made without it), then the analyses into the queue, and the
        products: into the queue, or ("both") kept for after their lecture's new analysis."""
        chosen = self.choose(what, subject, leave_out)
        if not chosen.files and not chosen.products:
            return
        try:
            copy = remake.copy_database(self.conn, self.folder, self.now())
        except (OSError, sqlite3.Error) as error:
            logger.warning("R8: the copy of the database could not be made (%s): nothing is made again", error)
            question(self.window, t("remake_title"), t("remake_no_copy"), str(error)[:300],
                     [("ok", t("close"), True)], safe="ok", icon="triangle-alert")
            return
        files = self.analysis.queue_again(chosen.files) if chosen.files else 0
        languages = self.study.languages()   # the AI page's, as "All products"
        if chosen.products and what == "both":
            for row, parts in chosen.products:
                study_store.add_pending(self.conn, row["id"], parts, languages)
            self.study.go_on()
        elif chosen.products:
            self.study.make_products(chosen.products, languages)
        logger.info("R8: made again (%s): %d file(s), the products of %d lecture(s); the copy %s", what, files,
                    len(chosen.products), copy.name)
        if files and chosen.products:
            text = t("remake_started_both", files=files, count=len(chosen.products), copy=copy.name)
        elif files:
            text = t("remake_started_files", count=files, copy=copy.name)
        else:
            text = t("remake_started_products", count=len(chosen.products), copy=copy.name)
        self.done.emit(text)
