"""
Your practice clicks (Stage 9b): an answer, "I guessed", "Remove this question" and "Put back".
It saves (app/practice_store.py), then sends `changed`: the main window refreshes the pages and
the count in the sidebar. It also knows today's date and the daily limit, so the tests can
practise on a pretend day.
"""
import random
import sqlite3
from datetime import date

from PySide6.QtCore import QObject, Signal

from app import practice, practice_store
from app.practice_store import Numbers, PracticeCard


class PracticeControl(QObject):
    """Your practice: what to ask, and what your answers change."""

    changed = Signal()  # something was saved: refresh

    def __init__(self, conn: sqlite3.Connection, analysis_control, settings: dict | None = None, window=None):
        super().__init__(window)
        self.conn = conn
        # The analysis controller knows which AI is used: the pretend AI's questions are hidden
        # when a real AI is used.
        self.analysis = analysis_control
        self.limit = practice.reviews_per_day(settings)
        # Today's date, and the mixing of a daily session. The tests replace both.
        self.today = date.today
        self.rng: random.Random | None = random.Random()

    @property
    def provider_name(self) -> str:
        return self.analysis.provider.name

    # ----- what to show -----

    def sync(self) -> None:
        """New study packs get their cards."""
        practice_store.sync(self.conn)

    def numbers(self, subject_id: int | None = None) -> Numbers:
        return practice_store.numbers(self.conn, self.today(), self.provider_name, self.limit, subject_id)

    def due_days(self, first: date, last: date) -> dict[date, int]:
        """O20: the reviews of the days to come (the Today page's day or week)."""
        return practice_store.due_days(self.conn, self.provider_name, first, last, self.limit)

    def daily_cards(self, subject_id: int | None = None, more: bool = False) -> list[PracticeCard]:
        """The questions of the daily reviews: what is left of today's limit, or (`more`) the next
        ones after it."""
        left = self.limit if more else self.numbers(subject_id).today
        return practice_store.daily_cards(self.conn, self.today(), self.provider_name, left, subject_id, self.rng)

    def cards_of(self, file_id: int, section_id: int | None = None, state: str = "ok") -> list[PracticeCard]:
        """The questions of one lecture (or one of its sections), in course order."""
        return practice_store.cards(self.conn, self.provider_name, file_id=file_id, section_id=section_id, state=state)

    def files_with_cards(self, subject_id: int) -> set[int]:
        """The files of a subject that have practice questions (a subject page's rows, part D2)."""
        return practice_store.files_with_cards(self.conn, self.provider_name, subject_id)

    # ----- your clicks -----

    def answer(self, card: PracticeCard, knew: bool, mode: str) -> int:
        """Save an answer (a first try). Returns its number, for "I guessed"."""
        review_id = practice_store.record(self.conn, card.id, knew, mode, self.today())
        self.changed.emit()
        return review_id

    def guessed(self, review_id: int) -> None:
        practice_store.mark_guessed(self.conn, review_id, self.today())
        self.changed.emit()

    def remove(self, card_id: int) -> None:
        practice_store.set_removed(self.conn, card_id, True)
        self.changed.emit()

    def restore(self, card_id: int) -> None:
        practice_store.set_removed(self.conn, card_id, False)
        self.changed.emit()
