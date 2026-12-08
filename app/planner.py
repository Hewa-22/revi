"""
The study plan (Stage 12a): which study blocks to do on which day. Local rules, no AI, no window;
the rules are in PLAN.md, point 5.
  - the days: your free time for each day of the week, with the meals left free; public holidays
    and "study" vacations are planned like a weekend day; days off and "rest" vacations get nothing
  - the blocks: 50 min of study, then a 10 min break (30 min after 2 blocks in a row), with a margin
    at the start and at the end of each free time, so a free time is never full
  - the work: the sections not studied yet of the lectures, TPs and séries of the subjects in the
    plan. Each document aims at a date: the next exam or test that covers the lecture, a TP's
    hand-in, or "keep up" (7 days after the app found the file)
  - the priority: the work left ÷ the study time left before its date; late work comes first, but
    a real date (exam, test, hand-in) is never put at risk by late "keep up" work: once the work
    of the real dates up to it needs half of the blocks left before it, that work comes first
  - O19: the short reviews before an exam take the free time of its revision days (the lectures
    with hard parts or missed questions first), and no review, practice or old exam is ever
    "behind": only what is left to study or to hand in is (`Plan.behind`)
  - O13: in the revision days, the practice and reviews of the lectures the old exams ask most come
    first (the time in all does not change)
  - R7: a document you took out of the plan ("Do not plan it", table plan_hidden) gets no work at all, and a row of
    "You are behind" you hid stays out of `Plan.behind` until its day
"""
import bisect
import functools
import logging
import math
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

import holidays
from dateutil.easter import easter

from app import dates_store, old_exams, practice, practice_store, progress_store, study_store
from app.config import DEFAULTS, number_in

logger = logging.getLogger(__name__)

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
EXAM_KINDS = ("examen", "test")
EXERCISE_TYPES = ("tp", "serie", "enonce")
HAND_IN_ACTIVITIES = ("tp", "serie", "labo", "projet")
DEFAULT_SECTION_MINUTES = 20   # a section the AI gave no estimate
MIN_LEFT_MINUTES = 10          # a section with study time but not studied yet still needs this
HORIZON_DAYS = 120             # the plan never looks further ahead
TIGHT = 0.5                    # a real date's work that needs this share of the blocks left comes first
PRACTICE_MINUTES = 2           # 12d: one practice question, before an exam
OLD_EXAM_MINUTES = 90          # 12d: an old exam whose length the AI did not estimate
REVIEW_SHARE = 0.25            # F3: a lecture studied before the app, reviewed before an exam
REVISION_KINDS = ("review", "practice", "old_exam")
RANGE_WORDS = {"à", "a", "au", "to", "-", "–", "—", "bis", "jusqu'à", "jusqu’à"}
UNIT_NAME = re.compile(r"(?<!\w)([A-Za-z]{1,3})[-_ ]?(\d+)(?!\w)")   # a week's name: "A03"
# The names of the days the "holidays" library misses (setting "extra_holidays").
EXTRA_NAMES = {"easter+60": "Fête-Dieu", "08-15": "Assomption", "11-01": "Toussaint",
               "12-08": "Immaculée Conception"}


# ----- the settings -----

@dataclass
class DayRule:
    """The free time of one kind of day, in minutes after midnight."""

    free: tuple[int, int]
    meals: list[tuple[int, int]]
    max_blocks: int


@dataclass
class Settings:
    days: dict[str, DayRule]
    free_day: DayRule
    block: int
    pause: int
    long_pause: int
    blocks_before_long_pause: int
    margin_before: int
    margin_after: int
    keep_up_days: int
    canton: str
    extra_holidays: list[str]
    revision_days: dict[str, int]  # 12d: "examen" -> 10, "test" -> 2
    old_exam_days: int


def minutes_of(text: str) -> int:
    """'19:15' -> 1155."""
    hours, minutes = str(text).split(":")
    return int(hours) * 60 + int(minutes)


def clock(minutes: int) -> str:
    """1155 -> '19:15'."""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _rule(value: dict, default: dict) -> DayRule:
    value = {**default, **(value if isinstance(value, dict) else {})}
    try:
        free = tuple(minutes_of(part) for part in value["free"])
        meals = [tuple(minutes_of(part) for part in meal) for meal in value["meals"]]
        return DayRule(free, meals, max(0, int(value["max_blocks"])))
    except (TypeError, ValueError, KeyError):
        logger.warning("config.json: a day of the plan cannot be read, using the default: %r", value)
        return _rule(default, default)


def make_settings(config: dict | None = None) -> Settings:
    """The plan's settings: config.json's "planner" group, with the defaults for what is missing."""
    defaults = DEFAULTS["planner"]
    group = {**defaults, **((config or {}).get("planner") or {})}
    days = group["days"] if isinstance(group["days"], dict) else {}

    def number(name: str, lowest: int) -> int:
        return number_in(group[name], defaults[name], lowest)

    revision = group["revision_days"] if isinstance(group["revision_days"], dict) else {}
    revision_days = {}
    for kind in EXAM_KINDS:
        try:
            revision_days[kind] = max(0, int(revision.get(kind, defaults["revision_days"][kind])))
        except (TypeError, ValueError):
            revision_days[kind] = defaults["revision_days"][kind]

    return Settings(
        days={day: _rule(days.get(day), defaults["days"][day]) for day in WEEKDAYS},
        free_day=_rule(group["free_day"], defaults["free_day"]),
        block=number("block_minutes", 10), pause=number("break_minutes", 0),
        long_pause=number("long_break_minutes", 0), blocks_before_long_pause=number("blocks_before_long_break", 1),
        margin_before=number("margin_before_minutes", 0), margin_after=number("margin_after_minutes", 0),
        keep_up_days=number("keep_up_days", 1),
        canton=str(group["canton"] or ""), extra_holidays=[str(rule) for rule in group["extra_holidays"] or []],
        revision_days=revision_days, old_exam_days=number("old_exam_days", 1),
    )


# ----- the days -----

@dataclass
class Day:
    """One date of the plan: "normal" (its day of the week), "holiday", "study" (a study
    vacation), "rest" (a rest vacation) or "off" (a day off)."""

    day: date
    kind: str
    name: str = ""                 # the holiday or the vacation
    rule: DayRule | None = None    # None: no blocks


class Calendar:
    """Which kind of day each date is: your days off and vacations, and the public holidays."""

    def __init__(self, settings: Settings, days_off: set[date] = frozenset(), vacations: list = ()):
        self.settings = settings
        self.days_off = set(days_off)
        self.vacations = list(vacations)   # (first day, last day, "rest" or "study", title)
        self._holidays: dict[int, dict[date, str]] = {}

    @classmethod
    def from_db(cls, conn: sqlite3.Connection, settings: Settings) -> "Calendar":
        days_off, vacations = set(), []
        for row in conn.execute("SELECT day FROM days_off"):
            try:
                days_off.add(date.fromisoformat(row["day"]))
            except ValueError:
                continue
        for row in conn.execute("SELECT * FROM vacations ORDER BY first_day"):
            try:
                vacations.append((date.fromisoformat(row["first_day"]), date.fromisoformat(row["last_day"]),
                                  row["kind"], row["title"] or ""))
            except ValueError:
                continue
        return cls(settings, days_off, vacations)

    def holidays_of(self, year: int) -> dict[date, str]:
        """The public holidays of the canton in this year, with the days the library misses."""
        if year not in self._holidays:
            found = {}
            if self.settings.canton:
                try:
                    found = dict(holidays.country_holidays("CH", subdiv=self.settings.canton, years=year,
                                                           categories=("public", "optional"), language="fr"))
                except (NotImplementedError, KeyError, ValueError):
                    logger.warning("config.json: unknown canton %r, no public holidays", self.settings.canton)
            for rule in self.settings.extra_holidays:
                day = _extra_day(rule, year)
                if day is not None:
                    found.setdefault(day, EXTRA_NAMES.get(rule, rule))
            self._holidays[year] = found
        return self._holidays[year]

    def day(self, day: date) -> Day:
        if day in self.days_off:
            return Day(day, "off")
        vacation = next((item for item in self.vacations if item[0] <= day <= item[1]), None)
        if vacation is not None and vacation[2] != "study":
            return Day(day, "rest", vacation[3])
        if vacation is not None:
            return Day(day, "study", vacation[3], self.settings.free_day)
        holiday = self.holidays_of(day.year).get(day)
        if holiday is not None:
            return Day(day, "holiday", holiday, self.settings.free_day)
        return Day(day, "normal", "", self.settings.days[WEEKDAYS[day.weekday()]])


def _extra_day(rule: str, year: int) -> date | None:
    """'easter+60' or '12-08' in this year; None when the rule cannot be read."""
    try:
        if rule.startswith("easter"):
            return easter(year) + timedelta(days=int(rule[len("easter"):] or 0))
        month, day = rule.split("-")
        return date(year, int(month), int(day))
    except ValueError:
        logger.warning("config.json: %r in extra_holidays cannot be read", rule)
        return None


def free_slots(rule: DayRule) -> list[tuple[int, int]]:
    """The free time of a day, cut by its meals."""
    slots = [rule.free]
    for meal_start, meal_end in sorted(rule.meals):
        cut = []
        for start, end in slots:
            if meal_end <= start or meal_start >= end:
                cut.append((start, end))
                continue
            if meal_start > start:
                cut.append((start, meal_start))
            if meal_end < end:
                cut.append((meal_end, end))
        slots = cut
    return slots


def block_times(settings: Settings, rule: DayRule | None) -> list[tuple[int, int]]:
    """When the blocks of a day can be, in time order: one in each free slot first, then a second
    one in each, and so on, at most `max_blocks`. Each slot keeps its margins: never full."""
    if rule is None:
        return []
    per_slot = []
    for slot_start, slot_end in free_slots(rule):
        times, start, in_a_row = [], slot_start + settings.margin_before, 0
        while start + settings.block <= slot_end - settings.margin_after:
            times.append((start, start + settings.block))
            in_a_row += 1
            long = in_a_row % settings.blocks_before_long_pause == 0
            start += settings.block + (settings.long_pause if long else settings.pause)
        per_slot.append(times)
    chosen = []
    while len(chosen) < rule.max_blocks and any(per_slot):
        for times in per_slot:
            if times and len(chosen) < rule.max_blocks:
                chosen.append(times.pop(0))
    return sorted(chosen)


# ----- the work -----

@dataclass
class Piece:
    """A section still to study, and the minutes it needs (its estimate × your speed). Practice
    and old exams (12d) have one piece with no section."""

    section: sqlite3.Row | None
    number: int                    # its place in its document (1 = the first); 0: no section
    minutes: float


@dataclass
class Work:
    """The sections left of one document, and the date they aim at."""

    row: sqlite3.Row               # the document (study_store.documents())
    aim: date                      # done before this day
    aim_title: str                 # the exam, test or hand-in; "" when it is "keep up"
    pieces: list
    keep_up: bool = False          # no real date: 7 days after the app found the file
    # The last day it may be planned: the day before an exam (on its day the exam is over for
    # planning), a hand-in's own day; None: "keep up" work, no limit.
    last_day: date | None = None
    # 12d: "study" (sections), "practice" (the lecture's questions before an exam) or "old_exam";
    # F3: "review" (a lecture studied before the app, before an exam).
    kind: str = "study"
    first_day: date | None = None  # practice and old exams: not before the revision days
    exam: tuple | None = None      # the exam it is for: exam_key(), None for other work
    questions: int = 0             # practice: how many questions
    order: int = 0                 # its place among all the work (course order)
    # P42: "keep up" work of a lecture whose exam is over: planned after the work of the coming dates, never as
    # late keep-up work before them.
    after_exam: bool = False
    # O19: a review of a lecture with a hard part or a missed question: it comes before the other reviews.
    hard: bool = False
    # O13: a practice or a review: its lecture's share (0 to 1) of what the old exams ask among the exam's lectures.
    asked: float = 0.0
    # R7: a TP's or série's hand-in that is not done (the date's item): "Done" on "You are behind" ticks it.
    hand_in: object = None

    @property
    def minutes(self) -> float:
        return sum(piece.minutes for piece in self.pieces)

    @property
    def revision(self) -> bool:
        """O19: a review, a practice session or an old exam before an exam: never "behind"."""
        return self.kind in REVISION_KINDS


def exam_key(item) -> tuple:
    """An exam or test as the app knows it across analyses: (subject id, day, kind)."""
    return item.subject_id, item.due_date, item.kind


def scope_overrides(conn: sqlite3.Connection, subject_id: int) -> dict[tuple, dict[int, bool]]:
    """Your changes to what the exams of a subject cover: {exam key: {file id: covered}}."""
    found: dict[tuple, dict[int, bool]] = {}
    for row in conn.execute("SELECT * FROM exam_scope WHERE subject_id = ?", (subject_id,)):
        found.setdefault((row["subject_id"], row["due_date"], row["kind"]), {})[row["file_id"]] = bool(row["covered"])
    return found


def covers(item, row, unit: str, labels: list[str], overrides: dict) -> bool:
    """Does this exam or test cover this lecture? Your change first; else the weeks its title or
    sentence names; when it names none, every lecture the app found before its date."""
    mine = overrides.get(exam_key(item), {})
    if row["id"] in mine:
        return mine[row["id"]]
    named = _covered_units(f"{item.title} {item.quote}", tuple(labels))
    return unit in named if named else row["first_seen"][:10] <= item.due_date


def exam_lectures(conn: sqlite3.Connection, item) -> tuple[list, list]:
    """For the exam page: (every lecture of the exam's subject, the ones the exam covers)."""
    subject = conn.execute("SELECT name FROM subjects WHERE id = ?", (item.subject_id,)).fetchone()
    if subject is None:
        return [], []
    rows = study_store.documents(conn, subject["name"])
    groups = study_store.page_groups(rows)
    labels = [group.label for group in groups if group.kind == "unit"]
    unit_of = {row["id"]: group.label for group in groups if group.kind == "unit" for row in group.rows}
    overrides = scope_overrides(conn, item.subject_id)
    lectures = [row for row in rows if row["document_type"] == "cours"]
    return lectures, [row for row in lectures if covers(item, row, unit_of.get(row["id"], ""), labels, overrides)]


def question_counts(conn: sqlite3.Connection, subject_id: int, provider: str = "",
                    since: date | None = None) -> dict[int, int]:
    """How many practice questions each file of a subject has. `provider`: the AI used now (the
    pretend AI's questions are left out with a real one, as on the Practice page); "": all.
    `since` (O19): leave out the questions answered right on that day or later."""
    rows = conn.execute(
        """
        SELECT cards.file_id, COUNT(*) AS count FROM cards JOIN files ON files.id = cards.file_id
        WHERE files.subject_id = ? AND cards.state = 'ok'
          AND (? = '' OR cards.provider IS NOT 'fake' OR ? = 'fake') AND """ + practice_store.FOR_STUDY + """
          AND NOT EXISTS (SELECT 1 FROM reviews WHERE reviews.card_id = cards.id AND reviews.result = ?
                          AND reviews.day >= ?)
        GROUP BY cards.file_id
        """,
        (subject_id, provider, provider, practice.KNEW, since.isoformat() if since else "9999-12-31"),
    ).fetchall()
    return {row["file_id"]: row["count"] for row in rows}


def covered_units(text: str, labels: list[str]) -> set[str]:
    """The weeks named in an exam's title or sentence: "semaines A01 à A04" -> A01, A02, A03, A04.
    A range goes by the weeks' numbers, so its end may be a week the app does not know yet
    ("A01 à A09" while A09 waits for its analysis)."""
    return set(_covered_units(text or "", tuple(labels)))


@functools.lru_cache(maxsize=1024)
def _covered_units(text: str, labels: tuple[str, ...]) -> frozenset[str]:
    """covered_units(), kept for each exam's text and weeks (C2a: the plan asks it for every lecture)."""
    named = {label for label in labels if re.search(rf"(?<!\w){re.escape(label)}(?!\w)", text, re.IGNORECASE)}
    found = [(match.start(), match.end(), match.group(1).upper(), int(match.group(2)))
             for match in UNIT_NAME.finditer(text)]
    for (_, first_end, prefix, first), (second_start, _, other, second) in zip(found, found[1:]):
        if prefix != other or text[first_end:second_start].strip().lower() not in RANGE_WORDS:
            continue
        low, high = sorted((first, second))
        for label in labels:
            match = UNIT_NAME.fullmatch(label)
            if match and match.group(1).upper() == prefix and low <= int(match.group(2)) <= high:
                named.add(label)
    return frozenset(named)


def hand_in_items(conn: sqlite3.Connection, subject_id: int, deadlines: list | None = None,
                  weeks: dict | None = None) -> list:
    """C3f: a subject's hand-ins: its dates of kind "rendu" and its activities handed in (HAND_IN_ACTIVITIES).
    `deadlines` (its dates) and `weeks`: what the caller read already (C2a), else read here."""
    dates = deadlines if deadlines is not None else dates_store.deadline_items(conn, subject_id)
    return ([item for item in dates if item.kind == "rendu"]
            + [item for item in dates_store.activity_items(conn, subject_id, deadlines=deadlines, weeks=weeks)
               if item.kind in HAND_IN_ACTIVITIES])


def subject_work(conn: sqlite3.Connection, subject: sqlite3.Row, settings: Settings, today: date,
                 provider: str = "") -> list[Work]:
    """The work of one subject: its lectures, TPs and séries with sections not studied yet, and
    in the revision days of an exam its practice questions and its old exams (12d)."""
    rows = study_store.documents(conn, subject["name"])
    groups = study_store.page_groups(rows)
    labels = [group.label for group in groups if group.kind == "unit"]
    unit_of = {row["id"]: group.label for group in groups if group.kind == "unit" for row in group.rows}
    dates = dates_store.deadline_items(conn, subject["id"])
    # An exam you ticked done (H4) needs no more revision.
    exams = [item for item in dates if item.kind in EXAM_KINDS and item.due_date > today.isoformat()
             and not item.done]
    over = [item for item in dates if item.kind in EXAM_KINDS and item.due_date
            and (item.due_date <= today.isoformat() or item.done)]
    hand_ins = hand_in_items(conn, subject["id"], dates, {subject["id"]: set(labels)})
    overrides = scope_overrides(conn, subject["id"])
    speed = progress_store.subject_progress(conn, subject["id"]).speed or 1.0
    skipped = not_planned(conn)   # R7: "Do not plan it"
    # C2a: every document's sections and their progress in two queries, not two for each document.
    sections = study_store.sections_by_file(conn, [row["id"] for row in rows])
    progress = progress_store.section_progress(conn, [section["id"] for found in sections.values()
                                                      for section in found], today)
    found = []
    for row in rows:
        if not row["section_count"] or row["id"] in skipped:
            continue
        exam, after_exam, hand_in = None, False, None
        if row["document_type"] == "cours":
            unit = unit_of.get(row["id"], "")
            exam = next((item for item in exams if covers(item, row, unit, labels, overrides)), None)
            aim = ((date.fromisoformat(exam.due_date), exam.title, False) if exam is not None
                   else _keep_up(row, settings))
            after_exam = exam is None and any(covers(item, row, unit, labels, overrides) for item in over)
        elif row["document_type"] in EXERCISE_TYPES:
            aim, hand_in = _exercise_aim(row, hand_ins, settings, today)
        else:
            continue
        pieces = _pieces_left(sections[row["id"]], progress, speed)
        if aim is not None and pieces:
            day, title, keep_up = aim
            last_day = None if keep_up else day - timedelta(days=1) if row["document_type"] == "cours" else day
            found.append(Work(row, day, title, pieces, keep_up=keep_up, last_day=last_day,
                              exam=exam_key(exam) if exam is not None else None, after_exam=after_exam,
                              hand_in=hand_in))
    exam_work, reviews, questions = _revision_work(conn, rows, exams, unit_of, labels, overrides, settings, speed,
                                                   provider, skipped, sections, progress)
    # The order breaks ties: in their last days the old exams go first, the practice after the lectures.
    return exam_work + found + reviews + questions


def _revision_work(conn, rows, exams, unit_of, labels, overrides, settings, speed, provider,
                   skipped: set[int], sections: dict, progress: dict) -> tuple[list, list, list]:
    """The revision days before each exam or test (12d): (the old exams of the subject, planned
    in the last days before a written exam; the short reviews of the lectures studied before the app
    (F3); the practice questions of the lectures it covers, O19: only those not answered right yet
    in its revision days). R7: `skipped`, the lectures you took out of the plan, get none."""
    found, reviews, questions = [], [], []
    # O13: the subject's old exams (their length when the AI read it) and what they ask of each lecture.
    exams_found = old_exams.old_exams_of(conn, rows[0]["subject"], provider, rows)[0] if rows and exams else []
    weights = old_exams.lecture_weights(conn, exams_found)[0]
    lengths = {exam.id: exam.analysis.minutes for exam in exams_found if exam.analysis is not None}
    for item in exams:
        days = settings.revision_days.get(item.kind, 0)
        if not days:
            continue
        day = date.fromisoformat(item.due_date)
        start, key = day - timedelta(days=days), exam_key(item)
        counts = question_counts(conn, rows[0]["subject_id"], provider, since=start) if rows else {}
        lectures = [row for row in rows if row["document_type"] == "cours" and row["id"] not in skipped
                    and covers(item, row, unit_of.get(row["id"], ""), labels, overrides)]
        total = sum(weights.get(row["id"], 0.0) for row in lectures)
        for row in lectures:
            asked = weights.get(row["id"], 0.0) / total if total else 0.0
            count = counts.get(row["id"], 0)
            if count:
                minutes = max(MIN_LEFT_MINUTES, count * PRACTICE_MINUTES) * speed
                questions.append(Work(row, day, item.title, [Piece(None, 0, minutes)],
                                      last_day=day - timedelta(days=1), kind="practice", first_day=start, exam=key,
                                      questions=count, asked=asked))
            review = _review_left(conn, row, sections[row["id"]], progress, speed, start)
            if review is not None:
                piece, hard = review
                reviews.append(Work(row, day, item.title, [piece], last_day=day - timedelta(days=1), kind="review",
                                    first_day=start, exam=key, hard=hard, asked=asked))
        if item.kind != "examen":
            continue
        for exam in exams_found:
            minutes = (lengths.get(exam.id) or exam.row["minutes"] or OLD_EXAM_MINUTES) * speed
            found.append(Work(exam.row, day, item.title, [Piece(None, 0, minutes)], last_day=day - timedelta(days=1),
                              kind="old_exam", exam=key,
                              first_day=max(start, day - timedelta(days=settings.old_exam_days))))
    # O13: the lectures asked most first among the revision work (the course order when nothing is asked).
    reviews.sort(key=lambda work: -work.asked)
    questions.sort(key=lambda work: -work.asked)
    return found, reviews, questions


def _review_left(conn: sqlite3.Connection, row, sections: list, progress: dict, speed: float,
                 start: date) -> tuple[Piece, bool] | None:
    """F3: a lecture you studied before the app gets a short review before an exam: REVIEW_SHARE of its
    study time, less the time you studied it since the revision days began. None: nothing left.
    O19: (the review, whether the lecture has a hard part or a question you missed). `sections`: the lecture's,
    `progress`: theirs, with the misses counted from the plan's day (C2a: read once for the subject)."""
    if not row["studied_before"] or not row["minutes"]:
        return None
    sections = study_store.to_study(sections)
    if not sections:
        return None
    done = conn.execute(
        "SELECT COALESCE(SUM(study_log.seconds), 0) FROM study_log JOIN sections ON sections.id = study_log.section_id"
        " WHERE sections.file_id = ? AND study_log.logged_at >= ?", (row["id"], start.isoformat())).fetchone()[0]
    minutes = REVIEW_SHARE * row["minutes"] * speed - done / 60
    if minutes <= 0:
        return None
    hard = any(progress_store.hard_reasons(section, progress.get(section["id"], progress_store.SectionProgress()))
               or progress.get(section["id"], progress_store.SectionProgress()).misses for section in sections)
    return Piece(sections[0], 1, max(minutes, MIN_LEFT_MINUTES)), hard


def _keep_up(row, settings: Settings) -> tuple[date, str, bool]:
    return date.fromisoformat(row["first_seen"][:10]) + timedelta(days=settings.keep_up_days), "", True


def _exercise_aim(row, hand_ins: list, settings: Settings,
                  today: date) -> tuple[tuple[date, str, bool] | None, object]:
    """A TP's or série's first hand-in that is not done, from today on (found in its own file), and that hand-in's
    item (R7). No aim: handed in, or its date is over. No hand-in found: keep up (no item)."""
    linked = [item for item in hand_ins
              if item.due_date and any(source.file_id == row["id"] for source in item.sources)]
    if not linked:
        return _keep_up(row, settings), None
    open_ones = [item for item in linked if not item.done and item.due_date >= today.isoformat()]
    if not open_ones:
        return None, None
    first = min(open_ones, key=lambda item: (item.due_date, item.due_time or "99:99"))
    return (date.fromisoformat(first.due_date), first.title, False), first


def _pieces_left(sections: list, progress: dict, speed: float) -> list[Piece]:
    """A document's sections still to study (`sections`: all of its own, in reading order; `progress`: theirs)."""
    pieces = []
    for number, section in enumerate(sections, start=1):
        done = progress.get(section["id"], progress_store.SectionProgress())
        if done.studied or not section["for_study"]:   # J6: not for studying: no time in the plan
            continue
        minutes = (section["est_minutes"] or DEFAULT_SECTION_MINUTES) * speed - done.seconds / 60
        pieces.append(Piece(section, number, max(minutes, MIN_LEFT_MINUTES)))
    return pieces


def all_work(conn: sqlite3.Connection, settings: Settings, today: date, provider: str = "") -> list[Work]:
    """The work of every subject in the plan, in course order."""
    found = []
    for subject in conn.execute(
            "SELECT id, name FROM subjects WHERE active = 1 AND in_plan = 1 ORDER BY name COLLATE NOCASE"):
        found += subject_work(conn, subject, settings, today, provider)
    for order, work in enumerate(found):
        work.order = order
    return found


# ----- the plan -----

@dataclass
class Block:
    """One study block: a time on a day, one subject, and the sections to study in it."""

    day: date
    start: int                     # minutes after midnight
    end: int
    pieces: list = field(default_factory=list)   # (Work, Piece, minutes in this block)

    @property
    def work(self) -> Work:
        return self.pieces[0][0]

    @property
    def late(self) -> bool:
        """It does not fit before its date."""
        return any(self.day >= work.aim for work, _, _ in self.pieces)


@dataclass
class Plan:
    days: list[Day]                # the days shown, from today
    blocks: list[Block]            # their blocks
    late: list[Work]               # work that does not fit before its date (the exam page: "Does not fit")
    hidden: frozenset = frozenset()   # R7: the documents whose "You are behind" row you hid for now

    @property
    def behind(self) -> list[Work]:
        """O19: "You are behind": only what is left to study or to hand in, never a review, a practice
        session or an old exam before an exam. R7: never a row you hid for now."""
        return [work for work in self.late if not work.revision and work.row["id"] not in self.hidden]


def make_plan(conn: sqlite3.Connection, config: dict | None = None, today: date | None = None,
              now: time | None = None, days: int = 7, provider: str = "") -> Plan:
    """The plan of the next `days` days. `now`: today's blocks that already began are left out.
    `provider`: the AI used now, for the practice questions (see question_counts()).
    The work is placed up to its dates, so that late work is known even after the days shown."""
    settings = make_settings(config)
    today = today or date.today()
    calendar = Calendar.from_db(conn, settings)
    todo = all_work(conn, settings, today, provider)
    shown = [calendar.day(today + timedelta(days=offset)) for offset in range(max(1, days))]
    last = max([work.aim for work in todo], default=today)
    end = min(max(today + timedelta(days=days), last + timedelta(days=1)), today + timedelta(days=HORIZON_DAYS))
    times = []
    day = today
    while day < end:
        for start, stop in block_times(settings, calendar.day(day).rule):
            if day == today and now is not None and start < now.hour * 60 + now.minute:
                continue
            times.append(Block(day, start, stop))
        day += timedelta(days=1)
    blocks, late = place(times, todo, settings, end)
    return Plan(shown, [block for block in blocks if block.day < today + timedelta(days=days)], late,
                frozenset(hidden_rows(conn, today)))


def place(times: list[Block], todo: list[Work], settings: Settings, end: date) -> tuple[list[Block], list[Work]]:
    """Fill the blocks in time order. Each one goes to the most urgent work; when that document is
    finished, the block goes on with the same subject's next most urgent work. `end`: the first
    day after the blocks; work aiming later that is still left over is not late."""
    left = {id(work): [[piece, piece.minutes] for piece in work.pieces] for work in todo}
    days = [block.day for block in times]
    late: dict[int, Work] = {}

    def blocks_before(work: Work, index: int) -> int:
        return bisect.bisect_left(days, work.aim, lo=index) - index

    def minutes_left(work: Work) -> float:
        return sum(rest for _, rest in left[id(work)])

    def tight_until(open_work: list[Work], index: int) -> date | None:
        """The last real date whose work, with the work of the real dates before it, needs at
        least TIGHT of the blocks left before it. None: no real date is in danger. A block holds
        one subject, so the blocks needed are counted per subject."""
        need: dict[int, float] = {}
        tight = None
        # O19: the reviews only take the free time: they never make a date "in danger".
        for work in sorted((item for item in open_work if not item.keep_up and item.kind != "review"),
                           key=lambda item: item.aim):
            subject = work.row["subject_id"]
            need[subject] = need.get(subject, 0.0) + minutes_left(work)
            blocks = sum(math.ceil(minutes / settings.block - 0.01) for minutes in need.values())
            before = blocks_before(work, index)
            if before <= 0 or blocks >= TIGHT * before:
                tight = work.aim
        return tight

    def practice_left(work: Work, open_work: list[Work]) -> float:
        """O13: the practice of an exam whose lectures the old exams ask is one amount of work, done in their order
        (its most urgent lecture's minutes: it starts when it did before); else the lecture's own."""
        group = [item for item in open_work if item.kind == "practice" and item.exam == work.exam]
        if not any(item.asked for item in group):
            return minutes_left(work)
        return max(minutes_left(item) for item in group)

    def urgency(work: Work, index: int, tight: date | None, open_work: list[Work]) -> tuple:
        """Smaller is more urgent. First the real dates in danger, then late "keep up" work (both
        by date, then in course order), then the rest by work left ÷ time left. O19: the reviews
        before an exam take the free time (the sooner exam first, then the lectures with hard parts or
        missed questions, then the course order). P42: a lecture whose exam is over has no date left:
        last. O13: the practice and reviews of the lectures the old exams ask most come first."""
        before = blocks_before(work, index)
        left_now = practice_left(work, open_work) if work.kind == "practice" else minutes_left(work)
        ratio = left_now / (before * settings.block) if before > 0 else float("inf")
        subject = work.row["subject"].lower()
        if work.kind == "review":
            return (3, work.aim, -work.asked, 0.0 if work.hard else 1.0, subject, work.order)
        if not work.keep_up and tight is not None and work.aim <= tight:
            return (0, work.aim, 0.0, subject, work.order)
        if work.after_exam:
            return (4, date.max, 0.0, subject, work.order)
        if work.keep_up and ratio > 1:
            return (1, work.aim, 0.0, subject, work.order)
        return (2, date.max, -ratio, subject, work.order)

    used = []
    for index, block in enumerate(times):
        if not any(left.values()):
            break
        # Work whose date is over is not planned any more: it stays "late" (behind).
        open_work = [work for work in todo
                     if left[id(work)] and (work.last_day is None or block.day <= work.last_day)
                     and (work.first_day is None or block.day >= work.first_day)]
        if not open_work:
            continue
        tight = tight_until(open_work, index)
        room = float(settings.block)
        work = min(open_work, key=lambda item: urgency(item, index, tight, open_work))
        subject = work.row["subject_id"]
        while work is not None:
            pieces = left[id(work)]
            while pieces and room > 0:
                piece, rest = pieces[0]
                taken = min(rest, room)
                block.pieces.append((work, piece, taken))
                room -= taken
                if rest - taken <= 0.5:
                    pieces.pop(0)
                else:
                    pieces[0][1] = rest - taken
            if block.day >= work.aim:
                late[id(work)] = work
            same = [item for item in open_work if left[id(item)] and item.row["subject_id"] == subject]
            work = (min(same, key=lambda item: urgency(item, index, tight, open_work))
                    if same and room >= MIN_LEFT_MINUTES else None)
        used.append(block)
    for work in todo:
        if left[id(work)] and work.aim <= end:
            late[id(work)] = work
    return used, [work for work in todo if id(work) in late]


# ----- your changes -----

def set_day_off(conn: sqlite3.Connection, day: date, off: bool) -> None:
    with conn:
        if off:
            conn.execute("INSERT OR IGNORE INTO days_off (day) VALUES (?)", (day.isoformat(),))
        else:
            conn.execute("DELETE FROM days_off WHERE day = ?", (day.isoformat(),))


def add_vacation(conn: sqlite3.Connection, first: date, last: date, kind: str, title: str = "") -> int:
    """A vacation from `first` to `last` (both included): kind "rest" or "study"."""
    first, last = sorted((first, last))
    with conn:
        cursor = conn.execute("INSERT INTO vacations (first_day, last_day, kind, title) VALUES (?, ?, ?, ?)",
                              (first.isoformat(), last.isoformat(), "study" if kind == "study" else "rest", title))
    return cursor.lastrowid


def delete_vacation(conn: sqlite3.Connection, vacation_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM vacations WHERE id = ?", (vacation_id,))


def set_in_plan(conn: sqlite3.Connection, subject_id: int, in_plan: bool) -> None:
    with conn:
        conn.execute("UPDATE subjects SET in_plan = ? WHERE id = ?", (int(in_plan), subject_id))


def set_covered(conn: sqlite3.Connection, item, file_id: int, covered: bool) -> None:
    """Your change to what an exam or test covers (12d): this lecture is in it, or not."""
    subject_id, due_date, kind = exam_key(item)
    with conn:
        conn.execute("INSERT OR REPLACE INTO exam_scope (subject_id, due_date, kind, file_id, covered) "
                     "VALUES (?, ?, ?, ?, ?)", (subject_id, due_date, kind, file_id, int(covered)))


def reset_covered(conn: sqlite3.Connection, item) -> None:
    """Forget your changes: the exam covers what its text says again."""
    with conn:
        conn.execute("DELETE FROM exam_scope WHERE subject_id = ? AND due_date = ? AND kind = ?", exam_key(item))


# ----- R7: your choices on "You are behind" -----

def hidden_rows(conn: sqlite3.Connection, today: date) -> set[int]:
    """The documents whose "You are behind" row you hid until today or later."""
    return {row[0] for row in conn.execute("SELECT file_id FROM plan_hidden WHERE until >= ?", (today.isoformat(),))}


def not_planned(conn: sqlite3.Connection) -> set[int]:
    """The documents you took out of the plan ("Do not plan it")."""
    return {row[0] for row in conn.execute("SELECT file_id FROM plan_hidden WHERE until IS NULL")}


def hide(conn: sqlite3.Connection, file_id: int, until: date | None, now: datetime) -> tuple | None:
    """"Hide": the document's row until that day (its last day hidden), or (None) "Do not plan it". Returns the
    choice it replaced, for "Undo" (restore_hidden)."""
    before = conn.execute("SELECT until, chosen_at FROM plan_hidden WHERE file_id = ?", (file_id,)).fetchone()
    with conn:
        conn.execute("DELETE FROM plan_hidden WHERE until < ?", (now.date().isoformat(),))   # over: forgotten
        conn.execute("INSERT OR REPLACE INTO plan_hidden (file_id, until, chosen_at) VALUES (?, ?, ?)",
                     (file_id, until.isoformat() if until else None, now.isoformat(timespec="seconds")))
    return tuple(before) if before is not None else None


def restore_hidden(conn: sqlite3.Connection, file_id: int, before: tuple | None) -> None:
    """"Undo": the document's choice as it was before hide()."""
    with conn:
        if before is None:
            conn.execute("DELETE FROM plan_hidden WHERE file_id = ?", (file_id,))
        else:
            conn.execute("INSERT OR REPLACE INTO plan_hidden (file_id, until, chosen_at) VALUES (?, ?, ?)",
                         (file_id, *before))


def plan_again(conn: sqlite3.Connection, file_id: int) -> None:
    """"Plan it again" on the document's page: it is planned (and its row shown) again."""
    with conn:
        conn.execute("DELETE FROM plan_hidden WHERE file_id = ?", (file_id,))
