"""
Practice (Stage 9b): the rules of the spaced reviews, and a practice session.
Like study.py, this file has no database and no windows: the tests check it with pretend dates.

The rules (chosen on 2026-11-10):
  - a question comes back after 1, 3, 7, 14, 30, 60, then 120 days: each "I knew it" climbs one step
  - "Not yet" (also a wrong choice, or "I guessed"): back to 1 day
  - "I knew it" on a question that is not due yet changes nothing: practising by hand never pushes
    a review too far away
  - at most 20 questions a day in the daily reviews ("practice" -> "reviews_per_day" in config.json)
  - a session asks each question once; the ones you missed come back once more at its end (this
    second try changes nothing and is not saved)
"""
from datetime import date, timedelta

# After each "I knew it", the question comes back after this many days (the last one repeats).
INTERVALS = (1, 3, 7, 14, 30, 60, 120)
# The daily reviews ask at most this many questions (the default of "reviews_per_day").
REVIEWS_PER_DAY = 20
# "Known well": the question climbed 3 steps, so its next review is 7 days away or more.
KNOWN_STEP = 3
# A section becomes a hard part when its questions were missed 3 times in the last 14 days.
MISSES_FOR_HARD = 3
MISS_DAYS = 14
# About how long one question takes, for "about 4 min".
SECONDS_PER_QUESTION = 30

# Where an answer was given: the daily reviews (they count in the 20 a day), "Review more", or by
# hand (a lecture's or a section's "Practise" button).
DAILY, MORE, HAND = "daily", "more", "hand"
# What you answered.
KNEW, NOT_YET, GUESSED = "knew", "not_yet", "guessed"


def after_answer(step: int, due: date | None, knew: bool, today: date) -> tuple[int, date, bool]:
    """What an answer does to a question: (its new step, its next review, did anything change?).
    `step`: how many steps it climbed so far; `due`: its next review, or None (never answered)."""
    if not knew:
        # Back to 1 day; the next "I knew it" then gives 3 days.
        return 1, today + timedelta(days=1), True
    if due is not None and due > today:
        return step, due, False  # not due yet: extra practice changes nothing
    return step + 1, today + timedelta(days=days_after_knew(step)), True


def days_after_knew(step: int) -> int:
    """After "I knew it" on a question that climbed `step` steps: the days until its next review."""
    return INTERVALS[min(max(step, 0), len(INTERVALS) - 1)]


def reviews_per_day(settings: dict | None) -> int:
    """"reviews_per_day" from config.json; a wrong value gives the default (20)."""
    try:
        return max(1, int((settings or {}).get("reviews_per_day", REVIEWS_PER_DAY)))
    except (TypeError, ValueError):
        return REVIEWS_PER_DAY


def minutes_for(questions: int) -> int:
    """About how many minutes a session takes (at least 1)."""
    return max(1, round(questions * SECONDS_PER_QUESTION / 60))


class Session:
    """One practice session, without a window: the questions in order (the first tries), then,
    once, the ones you missed (the second tries). The window shows `current()`, tells the session
    your answer with `answer()`, and moves on with `next()`."""

    def __init__(self, cards: list, mode: str, file_id: int = 0, title: str = ""):
        self.mode = mode          # DAILY, MORE or HAND
        self.file_id = file_id    # by hand: the lecture it was started from
        self.title = title        # by hand: that lecture's name
        self.first = list(cards)  # the first tries
        self.again: list = []     # missed: asked once more at the end
        self.position = 0         # where we are in first + again
        self.answered = False     # the current question has your answer
        self.known = 0            # first tries you knew
        self.missed = 0           # first tries you missed

    def current(self):
        """The question to show now, or None when the session is finished."""
        queue = self.first + self.again
        return queue[self.position] if self.position < len(queue) else None

    @property
    def second_try(self) -> bool:
        """Are we in the second tries (the end of the session)?"""
        return self.position >= len(self.first)

    @property
    def finished(self) -> bool:
        return self.current() is None

    def progress(self) -> tuple[int, int]:
        """(the number of the current question, how many there are) in its round."""
        if self.second_try:
            return self.position - len(self.first) + 1, len(self.again)
        return self.position + 1, len(self.first)

    def answer(self, knew: bool) -> None:
        """Your answer to the current question. A first try you missed comes back at the end."""
        card = self.current()
        if card is None or self.answered:
            return
        self.answered = True
        if self.second_try:
            return  # a second try counts for nothing
        if knew:
            self.known += 1
        else:
            self.missed += 1
            self.again.append(card)

    def guessed(self) -> None:
        """"I guessed", after a right choice: it counts as missed, and comes back at the end."""
        card = self.current()
        if card is None or not self.answered or self.second_try or self._comes_again(card):
            return
        self.known -= 1
        self.missed += 1
        self.again.append(card)

    def next(self) -> None:
        """Go to the next question."""
        if self.current() is not None:
            self.position += 1
            self.answered = False

    def remove_current(self) -> None:
        """You removed the current question: it leaves the session (and does not come back)."""
        card = self.current()
        if card is None:
            return
        if self.second_try:
            del self.again[self.position - len(self.first)]
        else:
            self.again = [other for other in self.again if other.id != card.id]
            if self.answered:
                self.position += 1  # it stays counted
            else:
                del self.first[self.position]
        self.answered = False

    def _comes_again(self, card) -> bool:
        return any(other.id == card.id for other in self.again)
