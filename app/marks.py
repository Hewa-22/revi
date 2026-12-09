"""
Marks (Stage 15): your grades on the Swiss scale (1 to 6) and what they give. No window here: the
card is app/ui/marks_card.py and the clicks go through app/ui/marks_control.py. The rules are in
PLAN.md, point 7:
  - a subject's grade has parts with weights (Examen écrit 60 %, TP 40 %), proposed from the
    course's grading rules when one file gives weights that add up to 100 %, else typed by you
  - the grades of a part count the same, unless you give one a weight; a level (TBA, A, NA)
    counts as the middle of its range (a setting)
  - a part can take its grades from the subject's dates of one kind: its past dates wait for a
    grade, its coming ones are grades still to come; a part with nothing yet counts one
  - the average so far, rounded to the tenth (a setting); the grade needed for 4.0 (and for your
    goal) on average in everything still to come, rounded up; the conditions: a part's minimum,
    and every hand-in handed in
  - P41: a date goes to one part. When several parts take the same kind ("TE1" and "TE2", both
    tests), the date goes to the one its number or its name names; when that is unsure, you choose
    it on the card (mark_choices), and until then it counts in no part
  - P42: a part's minimum is "open" until every grade of the part is in
"""
import math
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from app import dates_store, db
from app.analysis import plain
from app.config import DEFAULTS
from app.words import bare

DATE_KINDS = ("examen", "test", "rendu")   # the kinds of dates a part can take its grades from
ROUNDINGS = (0.1, 0.5, 0.0)
LOWEST, HIGHEST = 1.0, 6.0
# The kind of dates a part's name suggests ("Examen écrit": exams, "QCM": tests, "TP": hand-ins).
# Matched on the name in small letters without accents, at the start of a word.
KIND_WORDS = (("examen", r"\bexam"), ("test", r"\b(qcm|test|quiz|te\d)"),
              ("rendu", r"\b(tp|travaux pratiques|serie|labo|rendu|rapport|projet)"))
GRADE = re.compile(r"\d(?:[.,]\d{1,2})?")
COURSE_RULES_SHOWN = 8
# P41: small words that do not name a part ("Examen de mi-semestre": examen, mi, semestre).
NAME_STOP_WORDS = {"a", "au", "aux", "d", "de", "des", "du", "en", "et", "l", "la", "le", "les", "n", "no", "nr",
                   "of", "the", "and", "un", "une"}
# A week's label in a title ("QCM A05"): its number is not a part's number.
WEEK_LABEL = re.compile(r"(?<![a-z])[a-z]\d{2}(?!\d)")


# ----- settings -----

@dataclass
class MarkSettings:
    rounding: float              # a subject's grade is rounded to this step (0: two decimals)
    pass_grade: float
    levels: dict[str, float]     # what a level counts as: {"TBA": 5.5, "A": 4.5, "NA": 3.5}


def make_settings(config: dict | None = None) -> MarkSettings:
    """config.json's "marks" group, with the defaults for what is missing or wrong."""
    defaults = DEFAULTS["marks"]
    group = {**defaults, **((config or {}).get("marks") or {})}

    def number(name: str) -> float | None:
        try:
            return float(group[name])
        except (TypeError, ValueError):
            return None

    rounding = number("rounding")
    rounding = next((step for step in ROUNDINGS if rounding is not None and abs(step - rounding) < 1e-9),
                    defaults["rounding"])
    pass_grade = number("pass_grade")
    if pass_grade is None or not LOWEST <= pass_grade <= HIGHEST:
        pass_grade = defaults["pass_grade"]
    levels = {}
    for name, value in (group["levels"] if isinstance(group["levels"], dict) else {}).items():
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        if str(name).strip() and LOWEST <= value <= HIGHEST:
            levels[str(name).strip().upper()] = value
    return MarkSettings(rounding, pass_grade, levels or dict(defaults["levels"]))


# ----- numbers -----

def round_grade(value: float, step: float) -> float:
    """Rounded to the step, a half going up (4.35 -> 4.4, 3.95 -> 4.0); step 0: two decimals.
    Decimal, not round(): round(4.35, 1) gives 4.3, because 4.35 is stored as 4.3499999..."""
    if step <= 0:
        return float(Decimal(repr(round(value, 9))).quantize(Decimal("0.01"), ROUND_HALF_UP))
    units = Decimal(repr(round(value / step, 9))).quantize(Decimal(1), ROUND_HALF_UP)
    return float(units * Decimal(repr(step)))


def round_up(value: float, step: float) -> float:
    """The smallest grade on the step that reaches `value`: a needed grade is never rounded down."""
    step = step if step > 0 else 0.01
    return float(math.ceil(round(value / step, 6)) * Decimal(repr(step)))


def grade_text(value: float) -> str:
    """5.0, 4.5, 4.25: one decimal at least, two at most."""
    text = f"{value:.2f}"
    return text[:-1] if text.endswith("0") else text


def parse_grade(text: str, settings: MarkSettings) -> tuple[float | None, str] | None:
    """A grade you typed: (the number, "") or (None, the level). None: it is not a grade."""
    words = text.strip()
    if words.upper() in settings.levels:
        return None, words.upper()
    if GRADE.fullmatch(words):
        value = float(words.replace(",", "."))
        if LOWEST <= value <= HIGHEST:
            return value, ""
    return None


def guess_kind(name: str) -> str:
    """The kind of dates a part's name suggests, or ""."""
    words = bare(name)
    return next((kind for kind, pattern in KIND_WORDS if re.search(pattern, words)), "")


# ----- what a subject's marks are -----

@dataclass
class Part:
    id: int
    name: str
    weight: float                # % of the subject's grade
    minimum: float | None        # its average must reach it (a condition)
    dates_kind: str              # its grades come from the subject's dates of this kind ("": none)


@dataclass
class Mark:
    id: int
    part_id: int
    title: str
    grade: float | None
    level: str                   # a level instead of a number; neither: "not graded"
    weight: float                # inside its part
    day: str                     # the grade of a date: the date's day and kind ("" for the others)
    date_kind: str

    @property
    def graded(self) -> bool:
        return self.grade is not None or bool(self.level)


@dataclass
class Slot:
    """One date of a part: with its grade (or "not graded"), or open: waiting for its grade when it
    is past, still to come when it is not."""

    item: dates_store.Item
    mark: Mark | None
    past: bool

    @property
    def open(self) -> bool:
        return self.mark is None


@dataclass
class Choice:
    """P41: the part you chose for a date that several parts could take (kept like a grade: by the
    date's day, kind and title)."""

    id: int
    part_id: int
    day: str
    date_kind: str
    title: str


@dataclass
class Unsure:
    """P41: a date of a kind that several parts take, whose part is not known: you choose it."""

    item: dates_store.Item
    parts: list[Part]            # the parts that take its kind
    past: bool


@dataclass
class PartState:
    part: Part
    marks: list[Mark]            # all its grades, "not graded" ones too
    slots: list[Slot]            # its dates, by date
    known: list[tuple[Mark, float]]  # the grades that count, with their value
    pending: int                 # grades still missing: its open dates, or 1 for a part with nothing
    average: float | None        # of the grades that count, not rounded

    @property
    def known_weight(self) -> float:
        return sum(mark.weight for mark, _value in self.known)

    @property
    def known_sum(self) -> float:
        return sum(mark.weight * value for mark, value in self.known)

    @property
    def waiting(self) -> list[Slot]:
        return [slot for slot in self.slots if slot.open and slot.past]

    @property
    def coming(self) -> list[Slot]:
        return [slot for slot in self.slots if slot.open and not slot.past]


@dataclass
class Needed:
    """The grade needed on average in everything still to come, for 4.0 or for your goal."""

    target: float
    grade: float                 # rounded up to the step
    state: str                   # "needed", "safe" (reached whatever comes), "out_of_reach" (more than 6)
    count: int                   # grades still to come
    slot: Slot | None = None     # the one grade still to come, when it is a date
    part: str = ""               # ... or the one part still without any grade
    minimum_of: str = ""         # the part whose minimum asks for more than the target


@dataclass
class Condition:
    kind: str                    # "minimum" or "hand_ins"
    state: str                   # "met", "failed", or "open" (nothing to judge yet)
    part: str = ""               # a minimum: its part and the minimum
    minimum: float = 0.0
    missed: list = field(default_factory=list)  # every hand-in: the past ones not handed in


@dataclass
class Proposed:
    """A part of the course's grading rules (proposed while the subject has no parts)."""

    name: str
    weight: float
    minimum: float | None
    dates_kind: str


@dataclass
class SubjectMarks:
    subject_id: int
    subject: str
    color: int
    pass_grade: float
    parts: list[PartState]
    goal: float | None
    weight: float | None         # in the average of all subjects (None: it counts 1)
    hand_ins_required: bool
    exact: float | None          # the average of the grades so far, not rounded
    average: float | None        # ... rounded: the subject's grade once nothing is still to come
    complete: bool
    needed: Needed | None        # for the pass grade; None when complete or without parts
    goal_needed: Needed | None
    conditions: list[Condition]
    proposal: list[Proposed]     # only while the subject has no parts
    course_rules: list[tuple]    # what the course's files say: (component, weight, minimum, note)
    unsure: list[Unsure] = field(default_factory=list)   # P41: the dates whose part you choose

    @property
    def grade_count(self) -> int:
        return sum(len(part.known) for part in self.parts)

    @property
    def waiting(self) -> list[tuple[PartState, Slot]]:
        """The past dates without a grade, by date."""
        found = [(part, slot) for part in self.parts for slot in part.waiting]
        return sorted(found, key=lambda pair: (pair[1].item.due_date, pair[1].item.due_time))

    @property
    def passed(self) -> bool | None:
        """Once nothing is still to come: the grade reaches the pass grade and no condition failed."""
        if not self.complete or self.average is None:
            return None
        return self.average >= self.pass_grade - 1e-9 and all(item.state != "failed" for item in self.conditions)


def value_of(mark: Mark, settings: MarkSettings) -> float | None:
    if mark.grade is not None:
        return mark.grade
    return settings.levels.get(mark.level) if mark.level else None


def subject_marks(conn: sqlite3.Connection, subject_id: int, today: date,
                  settings: MarkSettings) -> SubjectMarks | None:
    """Everything the marks card of one subject shows."""
    subject = conn.execute("SELECT id, name, COALESCE(color, 0) AS color, mark_goal, mark_weight, hand_ins_required "
                           "FROM subjects WHERE id = ?", (subject_id,)).fetchone()
    if subject is None:
        return None
    parts = [Part(row["id"], row["name"], row["weight"], row["minimum"], row["dates_kind"] or "")
             for row in conn.execute("SELECT * FROM mark_parts WHERE subject_id = ? ORDER BY position, id",
                                     (subject_id,))]
    marks = [Mark(row["id"], row["part_id"], row["title"], row["grade"], row["level"] or "", row["weight"],
                  row["day"] or "", row["date_kind"] or "")
             for row in conn.execute("SELECT * FROM marks WHERE subject_id = ? ORDER BY day IS NULL, day, id",
                                     (subject_id,))]
    hand_ins_required = bool(subject["hand_ins_required"])
    dates = dates_store.deadline_items(conn, subject_id) if parts or hand_ins_required else []
    choices = [Choice(row["id"], row["part_id"], row["day"], row["date_kind"], row["title"])
               for row in conn.execute("SELECT * FROM mark_choices WHERE subject_id = ? ORDER BY id", (subject_id,))]
    dated, unsure = _assign(parts, marks, choices, dates, today)
    states = [_part_state(part, [mark for mark in marks if mark.part_id == part.id], dated[part.id], today, settings)
              for part in parts]
    counted = [state for state in states if state.known]
    total = sum(state.part.weight for state in counted)
    exact = sum(state.part.weight * state.average for state in counted) / total if total else None
    # A date whose part you have not chosen yet is still to come somewhere.
    complete = bool(states) and all(state.pending == 0 for state in states) and not unsure
    goal = subject["mark_goal"]
    needed = _needed(states, settings.pass_grade, settings, True) if states and not complete else None
    goal_needed = _needed(states, goal, settings, False) if states and not complete and goal else None
    return SubjectMarks(
        subject_id, subject["name"], subject["color"], settings.pass_grade, states, goal, subject["mark_weight"],
        hand_ins_required, exact, round_grade(exact, settings.rounding) if exact is not None else None, complete,
        needed, goal_needed, _conditions(states, unsure, hand_ins_required, dates, today, settings),
        [] if parts else proposal(conn, subject_id), course_rules(conn, subject_id), unsure)


def _assign(parts: list[Part], marks: list[Mark], choices: list[Choice], dates: list,
            today: date) -> tuple[dict[int, list], list[Unsure]]:
    """P41: the dates of each part, as (date, its grade or None), and the dates whose part is unsure. A date
    goes to the part of its grade, else to the part you chose for it, else to the only part of its kind,
    else to the part its number or its name names."""
    dated: dict[int, list] = {part.id: [] for part in parts}
    unsure = []
    for kind in dict.fromkeys(part.dates_kind for part in parts if part.dates_kind):
        mine = [part for part in parts if part.dates_kind == kind]
        by_id = {part.id: part for part in mine}
        items = [item for item in dates if item.kind == kind and item.due_date]
        graded = _match(items, [mark for mark in marks if mark.day and mark.date_kind == kind and mark.part_id in by_id])
        rest = [index for index in range(len(items)) if index not in graded]
        picked = _match([items[index] for index in rest],
                        [choice for choice in choices if choice.date_kind == kind and choice.part_id in by_id])
        chosen = {rest[number]: choice for number, choice in picked.items()}
        for index, item in enumerate(items):
            mark = graded.get(index)
            if mark is not None:
                dated[mark.part_id].append((item, mark))
                continue
            part = by_id[chosen[index].part_id] if index in chosen else (mine[0] if len(mine) == 1
                                                                          else part_named(item.title, mine))
            if part is not None:
                dated[part.id].append((item, None))
            else:
                unsure.append(Unsure(item, mine, item.due_date < today.isoformat()))
    return dated, unsure


def part_named(title: str, parts: list[Part]) -> Part | None:
    """P41: the one part a date's title names: by its number ("TE1" for "Travail écrit 1", "TE 1"), else by
    its name's words ("Examen final" for "Examen final de janvier"). None when it is not clear."""
    numbers = {int(found) for found in re.findall(r"\d+", WEEK_LABEL.sub(" ", bare(title))) if int(found) < 100}
    by_number = [part for part in parts if (number := _part_number(part.name)) is not None and number in numbers]
    if len(by_number) == 1:
        return by_number[0]
    words = _name_words(title)
    by_name = [part for part in (by_number or parts) if (own := _name_words(part.name)) and own <= words]
    return by_name[0] if len(by_name) == 1 else None


def _part_number(name: str) -> int | None:
    """A part's number: the only number in its name ("TE1", "Test 2"), else None."""
    numbers = re.findall(r"\d+", bare(name))
    return int(numbers[0]) if len(numbers) == 1 else None


def _name_words(text: str) -> set[str]:
    """The words of a name, without accents, numbers and small words; "écrits" is "ecrit"."""
    words = set()
    for word in re.findall(r"[a-z]+", bare(text)):
        if len(word) > 3 and word.endswith("s"):
            word = word[:-1]
        if word not in NAME_STOP_WORDS:
            words.add(word)
    return words


def _part_state(part: Part, marks: list[Mark], dated: list, today: date, settings: MarkSettings) -> PartState:
    slots = [Slot(item, mark, item.due_date < today.isoformat()) for item, mark in dated]
    known = [(mark, value) for mark in marks if (value := value_of(mark, settings)) is not None]
    pending = sum(1 for slot in slots if slot.open)
    if not known and not pending:
        pending = 1  # nothing yet, and no date to wait for: one grade still to come
    average = sum(mark.weight * value for mark, value in known) / sum(mark.weight for mark, _ in known) if known else None
    return PartState(part, marks, slots, known, pending, average)


def _match(items: list, marks: list[Mark]) -> dict[int, Mark]:
    """Which grade belongs to which date: the same day (the kind is already the same), and the same
    title when it can be found; a new analysis may change a title, rarely a day."""
    found: dict[int, Mark] = {}
    used: set[int] = set()
    for same_title in (True, False):
        for index, item in enumerate(items):
            if index in found:
                continue
            for mark in marks:
                if mark.id in used or mark.day != item.due_date:
                    continue
                if same_title and plain(mark.title) != plain(item.title):
                    continue
                found[index] = mark
                used.add(mark.id)
                break
    return found


def _needed(parts: list[PartState], target: float, settings: MarkSettings, minimums: bool) -> Needed | None:
    """The final grade is a + b * x when every grade still to come is x: solve it for the target
    (minus half a step: 3.95 is rounded to 4.0), and for the minimum of each part still waiting."""
    total = sum(state.part.weight for state in parts)
    if total <= 0:
        return None
    a = b = 0.0
    for state in parts:
        size = state.known_weight + state.pending
        a += state.part.weight / total * state.known_sum / size
        b += state.part.weight / total * state.pending / size
    if b <= 0:
        return None
    half = settings.rounding / 2
    x = (target - half - a) / b
    minimum_of = ""
    if minimums:
        for state in parts:
            if state.part.minimum is not None and state.pending:
                size = state.known_weight + state.pending
                least = ((state.part.minimum - half) * size - state.known_sum) / state.pending
                if least > x + 1e-9:
                    x, minimum_of = least, state.part.name
    grade = round_up(x, settings.rounding)
    status = "safe" if grade <= LOWEST else ("out_of_reach" if grade > HIGHEST else "needed")
    slots = [slot for state in parts for slot in state.slots if slot.open]
    empty = [state.part.name for state in parts if state.pending and not any(slot.open for slot in state.slots)]
    count = len(slots) + len(empty)
    return Needed(target, grade, status, count, slots[0] if count == 1 and slots else None,
                  empty[0] if count == 1 and empty else "", minimum_of)


def _conditions(parts: list[PartState], unsure: list[Unsure], hand_ins_required: bool, dates: list, today: date,
                settings: MarkSettings) -> list[Condition]:
    found = []
    maybe = {part.id for each in unsure for part in each.parts}
    for state in parts:
        if state.part.minimum is None:
            continue
        # P42: open while grades of the part are still to come (also a date that may be its own).
        if state.average is None or state.pending or state.part.id in maybe:
            status = "open"
        else:
            status = "met" if round_grade(state.average, settings.rounding) >= state.part.minimum - 1e-9 else "failed"
        found.append(Condition("minimum", status, state.part.name, state.part.minimum))
    if hand_ins_required:
        past = [item for item in dates if item.kind == "rendu" and item.due_date and item.due_date < today.isoformat()]
        missed = [item for item in past if not item.done]
        found.append(Condition("hand_ins", "failed" if missed else ("met" if past else "open"), missed=missed))
    return found


def graded_dates(conn: sqlite3.Connection, subject_id: int, items: list) -> set[str]:
    """O15: the keys of a subject's dates that have their grade already, or "Not graded" (a grade keeps its date's day,
    kind and title: `_match()`)."""
    given = [Mark(row["id"], row["part_id"], row["title"], row["grade"], row["level"] or "", row["weight"], row["day"],
                  row["date_kind"] or "")
             for row in conn.execute("SELECT * FROM marks WHERE subject_id = ? AND day IS NOT NULL ORDER BY id",
                                     (subject_id,))]
    found = set()
    for kind in {item.kind for item in items}:
        mine = [item for item in items if item.kind == kind and item.due_date]
        found |= {mine[index].key for index in _match(mine, [mark for mark in given if mark.date_kind == kind])}
    return found


def date_part(state: SubjectMarks, item) -> tuple[int | None, list[Part]]:
    """O15: the part a date's grade goes to (the part it is a date of), or None with the parts to choose from: the parts
    of its kind when several take it (P41), else the parts that take no dates (their grades are typed by hand). No
    choice either: the subject's parts leave this date out."""
    for part in state.parts:
        if any(slot.item.key == item.key for slot in part.slots):
            return part.part.id, []
    unsure = next((each for each in state.unsure if each.item.key == item.key), None)
    if unsure is not None:
        return None, unsure.parts
    return None, [part.part for part in state.parts if not part.part.dates_kind]


def exam_needed(state: SubjectMarks | None, item) -> Needed | None:
    """The needed grade, when this exam or test is one of the grades still to come."""
    if state is None or state.needed is None:
        return None
    for part in state.parts:
        for slot in part.slots:
            if slot.open and slot.item.due_date == item.due_date and slot.item.kind == item.kind:
                return state.needed
    return None


# ----- the course's own rules -----

def _rules(conn: sqlite3.Connection, subject_id: int) -> list[sqlite3.Row]:
    """The AI's grading rules of the subject's files, the newest file first."""
    return conn.execute(
        """
        SELECT grading_rules.* FROM grading_rules JOIN files ON files.id = grading_rules.file_id
        WHERE files.subject_id = ? AND files.event != 'missing'
        ORDER BY files.first_seen DESC, files.id DESC, grading_rules.id
        """, (subject_id,)).fetchall()


def proposal(conn: sqlite3.Connection, subject_id: int) -> list[Proposed]:
    """The parts of the newest file whose weights add up to 100 %, or nothing."""
    by_file: dict[int, list] = {}
    for row in _rules(conn, subject_id):
        by_file.setdefault(row["file_id"], []).append(row)
    for rows in by_file.values():
        weighted = [row for row in rows if row["weight_percent"]]
        names = {plain(row["component"]) for row in weighted}
        if weighted and len(names) == len(weighted) and abs(sum(row["weight_percent"] for row in weighted) - 100) < 0.5:
            return [Proposed(row["component"], row["weight_percent"], row["minimum_grade"], guess_kind(row["component"]))
                    for row in weighted]
    return []


def course_rules(conn: sqlite3.Connection, subject_id: int) -> list[tuple]:
    """What the course's files say about grading, each rule once: (component, weight, minimum, note)."""
    found, seen = [], set()
    for row in _rules(conn, subject_id):
        key = (plain(row["component"]), row["weight_percent"], row["minimum_grade"], plain(row["note"] or ""))
        if key not in seen:
            seen.add(key)
            found.append((row["component"], row["weight_percent"], row["minimum_grade"], row["note"] or ""))
    return found[:COURSE_RULES_SHOWN]


# ----- all subjects -----

def all_subjects(conn: sqlite3.Connection, today: date, settings: MarkSettings) -> list[SubjectMarks]:
    return [state for row in db.list_subjects(conn)
            if (state := subject_marks(conn, row["id"], today, settings)) is not None]


def overall(states: list[SubjectMarks]) -> tuple[float | None, int]:
    """The average of the subjects that have a grade, each counted by its weight (1 when not set),
    and how many subjects it counts."""
    counted = [(state.weight or 1.0, state.average) for state in states if state.average is not None]
    total = sum(weight for weight, _ in counted)
    return (sum(weight * average for weight, average in counted) / total if total else None), len(counted)


def waiting_count(conn: sqlite3.Connection, today: date, settings: MarkSettings) -> int:
    """How many past dates wait for their grade, or first for their part (P41): the count on the sidebar's
    Marks item."""
    return sum(len(state.waiting) + sum(1 for each in state.unsure if each.past)
               for state in all_subjects(conn, today, settings))


# ----- saving -----

@dataclass
class PartInput:
    """A part as the parts window gives it (id None: a new part)."""

    id: int | None
    name: str
    weight: float
    minimum: float | None
    dates_kind: str


def save_parts(conn: sqlite3.Connection, subject_id: int, parts: list[PartInput], hand_ins_required: bool,
               goal: float | None, weight: float | None) -> None:
    """Save the parts in this order, and the subject's goal, weight and hand-in condition. A part
    left out is deleted with its grades (the window asked first)."""
    keep = {part.id for part in parts if part.id}
    with conn:
        for row in conn.execute("SELECT id FROM mark_parts WHERE subject_id = ?", (subject_id,)).fetchall():
            if row["id"] not in keep:
                conn.execute("DELETE FROM marks WHERE part_id = ?", (row["id"],))
                conn.execute("DELETE FROM mark_choices WHERE part_id = ?", (row["id"],))
                conn.execute("DELETE FROM mark_parts WHERE id = ?", (row["id"],))
        for position, part in enumerate(parts):
            values = (part.name.strip(), part.weight, part.minimum, part.dates_kind or None, position)
            if part.id:
                conn.execute("UPDATE mark_parts SET name = ?, weight = ?, minimum = ?, dates_kind = ?, position = ? "
                             "WHERE id = ? AND subject_id = ?", values + (part.id, subject_id))
            else:
                conn.execute("INSERT INTO mark_parts (subject_id, name, weight, minimum, dates_kind, position) "
                             "VALUES (?, ?, ?, ?, ?, ?)", (subject_id,) + values)
        conn.execute("UPDATE subjects SET hand_ins_required = ?, mark_goal = ?, mark_weight = ? WHERE id = ?",
                     (int(hand_ins_required), goal, weight, subject_id))


def graded_in(conn: sqlite3.Connection, part_ids: list[int]) -> int:
    """How many grades these parts hold (the question before deleting them)."""
    if not part_ids:
        return 0
    marks = ",".join("?" * len(part_ids))
    return conn.execute(f"SELECT COUNT(*) FROM marks WHERE part_id IN ({marks}) AND (grade IS NOT NULL OR level IS NOT NULL)",
                        part_ids).fetchone()[0]


def use_proposal(conn: sqlite3.Connection, subject_id: int) -> None:
    """"Use these": the course's parts become the subject's parts (only while it has none)."""
    found = proposal(conn, subject_id)
    if not found or conn.execute("SELECT 1 FROM mark_parts WHERE subject_id = ?", (subject_id,)).fetchone():
        return
    subject = conn.execute("SELECT hand_ins_required, mark_goal, mark_weight FROM subjects WHERE id = ?",
                           (subject_id,)).fetchone()
    save_parts(conn, subject_id, [PartInput(None, part.name, part.weight, part.minimum, part.dates_kind) for part in found],
               bool(subject["hand_ins_required"]), subject["mark_goal"], subject["mark_weight"])


def save_mark(conn: sqlite3.Connection, subject_id: int, mark_id: int | None, part_id: int, title: str,
              grade: float | None, level: str, weight: float = 1.0, day: str = "", date_kind: str = "",
              now: datetime | None = None) -> int:
    """Add a grade (mark_id None) or save your changes to one; returns its id. No grade and no
    level: "not graded" (a date that gives no grade)."""
    with conn:
        if mark_id:
            conn.execute("UPDATE marks SET part_id = ?, title = ?, grade = ?, level = ?, weight = ? "
                         "WHERE id = ? AND subject_id = ?",
                         (part_id, title.strip(), grade, level or None, weight, mark_id, subject_id))
            return mark_id
        cursor = conn.execute(
            "INSERT INTO marks (subject_id, part_id, title, grade, level, weight, day, date_kind, made_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (subject_id, part_id, title.strip(), grade, level or None, weight, day or None, date_kind or None,
             (now or datetime.now()).isoformat(timespec="seconds")))
        return cursor.lastrowid


def grade_date(conn: sqlite3.Connection, subject_id: int, part_id: int, item, grade: float | None, level: str,
               now: datetime | None = None) -> int:
    """The grade of one of a part's dates; no grade and no level: "Not graded"."""
    return save_mark(conn, subject_id, None, part_id, item.title, grade, level, 1.0, item.due_date, item.kind, now)


def delete_mark(conn: sqlite3.Connection, mark_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM marks WHERE id = ?", (mark_id,))


def choose_part(conn: sqlite3.Connection, subject_id: int, part_id: int, item) -> None:
    """P41: the part this date counts in; a new choice takes the place of the old one."""
    with conn:
        conn.execute("DELETE FROM mark_choices WHERE subject_id = ? AND day = ? AND date_kind = ? AND title = ?",
                     (subject_id, item.due_date, item.kind, item.title))
        conn.execute("INSERT INTO mark_choices (subject_id, part_id, day, date_kind, title, made_at) "
                     "VALUES (?, ?, ?, ?, ?, ?)", (subject_id, part_id, item.due_date, item.kind, item.title,
                                                   datetime.now().isoformat(timespec="seconds")))
