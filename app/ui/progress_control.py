"""
Your progress clicks (Stage 9): "Mark as studied", "Hard", "Add time", and starting the focus
timer. It saves (app/progress_store.py), then sends `changed`: the main window refreshes the
pages and the subject cards.
"""
import sqlite3
from datetime import datetime
from functools import partial

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QInputDialog

from app import already_studied, progress_store, study_store
from app.i18n import t
from app.ui.focus_timer import FocusTimer, TimerWindow, lengths_of


def reason_text(reason: str, section) -> str:
    """Why a section is a hard part, in words."""
    if reason == "difficulty":
        return t("results_difficulty", level=section["difficulty"])
    return t("hard_" + reason)  # hard_marked, hard_slow


def ask_minutes(parent) -> int:
    """"Add time" → "Other…": how many minutes. 0 = cancelled. (The tests replace this function.)"""
    minutes, ok = QInputDialog.getInt(parent, t("add_time_title"), t("add_time_prompt"), 30, 1, 600, 5)
    return minutes if ok else 0


class ProgressControl(QObject):
    """Your progress clicks, and the focus timer."""

    changed = Signal()  # something was saved: refresh
    # What you just did, for the small "done" message (part D1): "studied", "time" or "hard", then
    # the section's id, then the minutes added (0 for the others).
    done = Signal(str, int, int)

    def __init__(self, conn: sqlite3.Connection, window=None):
        super().__init__(window)
        self.conn = conn
        self.window = window
        # P35: the lengths of the plan's blocks in Settings, read when a block starts.
        self.timer = FocusTimer(conn, parent=self, settings=partial(lengths_of, getattr(window, "config", None)))
        self.timer.logged.connect(self.changed)
        self.timer.studied.connect(self._studied_in_timer)
        self.timer_window: TimerWindow | None = None
        # Closing the app saves the time of a running block.
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.timer.stop)

    def start_timer(self, row, section) -> None:
        """The focus timer on a section, in its small window."""
        self.timer.start(section["id"], section["title_fr"], row["subject"], row["subject_color"])
        if self.timer_window is None:
            # No parent: it stays when the main window is hidden in the tray.
            self.timer_window = TimerWindow(self.timer)
        self.timer_window.open()

    def mark_studied(self, section_id: int, studied: bool) -> None:
        progress_store.mark_studied(self.conn, section_id, studied)
        self.changed.emit()  # first the pages, then the message
        if studied:
            self.done.emit("studied", section_id, 0)

    def _studied_in_timer(self, section_id: int) -> None:
        self.done.emit("studied", section_id, 0)

    def studied_before(self, file_id: int, studied: bool) -> None:
        """R7, "Done" on Today's "You are behind" row: the document counts as studied before the app (F3: every part
        studied, a short review before its exam); `studied` False is its "Undo"."""
        already_studied.save(self.conn, {file_id} if studied else set(), [file_id], datetime.now())
        self.changed.emit()

    def set_for_study(self, section_id: int, for_study: bool) -> None:
        """J6, your button "Not for studying" / "For studying": out of (or back in) the plan and the progress."""
        study_store.set_for_study(self.conn, section_id, for_study)
        self.changed.emit()

    def set_hard(self, section_id: int, hard: bool) -> None:
        progress_store.set_hard(self.conn, section_id, hard)
        self.changed.emit()
        if hard:
            self.done.emit("hard", section_id, 0)

    def set_hard_many(self, section_ids: list[int]) -> int:
        """O13: parts marked "Hard" at once (a similar exam's exercises under half their points); returns how many were
        not hard yet. One refresh, no message (the caller says it)."""
        known = progress_store.section_progress(self.conn, list(section_ids))
        new = [section_id for section_id in dict.fromkeys(section_ids)
               if section_id in known and not known[section_id].marked_hard]
        for section_id in new:
            progress_store.set_hard(self.conn, section_id, True)
        if new:
            self.changed.emit()
        return len(new)

    def add_time(self, section_id: int, minutes: int) -> None:
        """"Add time": minutes you studied without the timer (0 = ask how many)."""
        if not minutes:
            minutes = ask_minutes(self.window)
        if minutes:
            progress_store.add_time(self.conn, section_id, minutes * 60, "hand")
            self.changed.emit()
            self.done.emit("time", section_id, minutes)
