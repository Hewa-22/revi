"""
Your course dates and activities (Stage 8b): what the AI found, with your own changes on top.
  - The AI's dates (table deadlines) and activities (table activities) have one row per file it
    found them in. The same date found in several files is shown ONCE: one Item, several rows.
  - Your changes: "Looks right" (status confirmed), Done (done = 1), Delete (hidden = 1, so a new
    analysis does not bring it back), and Edit: the AI's rows are hidden and your corrected
    version becomes a row of your own (own_deadlines, own_activities). A new analysis never
    changes your rows, and keeps "hidden" and "done" on the AI's rows (see analysis_store).
  - An activity and its hand-ins are the same work: ticking one ticks the other (a TP and its
    "Rendu"). K5: a hand-in that names a TP or a série ("Rendu du rapport du TP 1") belongs to the
    activity with that number; one without a number, to the activity whose own sheet it was found
    in, or to the activity of the same day.
  - K5: one TP, one row: the same TP or série found in several files (the planning with its lab
    day, its own sheet with the hand-in, the course outline without a date) is one activity, by its
    number ("TP4", "Série 2"). Its hand-in leads the row (its day and time); a TP's other day is
    its lab day.
  - P16: your decision belongs to the date's meaning (its subject, day, kind and work number), not to
    one row: the rows of one item are read together, also the ones not shown, so a new copy of a
    date you deleted, corrected or ticked takes your decision. A row a new version of its file no
    longer gives keeps your decision (dropped_at: analysis_store).
  - P18: a date's key comes from its meaning ("date:<subject>:<day>:<kind>", its work's number,
    its time when two of one kind share the day), so a new copy of it keeps the key.
No window here: the pages (app/ui/date_rows.py and the pages) show what these functions give.
"""
import functools
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from app import db, study_store
from app.analysis import plain
from app.words import bare

# Dates you DO (they get the Done check and can be late); exams and tests just happen on their day.
DOABLE = {"rendu", "inscription", "presentation"}
# The kinds you can choose in the Edit and Add windows (the same as the AI's).
DEADLINE_KINDS = ("examen", "test", "rendu", "inscription", "presentation", "autre")
ACTIVITY_KINDS = ("tp", "serie", "labo", "projet", "presentation", "quiz", "autre")
# An activity of this kind and a date of that kind, same subject, same day: the same work.
LINKED_KINDS = {"tp": "rendu", "serie": "rendu", "labo": "rendu", "projet": "rendu", "presentation": "presentation"}
# Dates missed in the last 7 days stay at the top of the Deadlines page (as "Late").
RECENT_DAYS = 7
# K5: the number of a TP (or a labo) and of a série in a title, its accents taken away: "TP 4",
# "A01-TP01", "TP05.1", "Série 2", "Serie A1". Not "http" or "ftp": no letter before "tp".
WORK_NUMBERS = (
    ("tp", re.compile(r"(?<![a-z])(?:tp|labo?)\s*[-_:.]?\s*0*(\d+(?:\.\d+)?)")),
    ("serie", re.compile(r"(?<![a-z])series?\s*[-_:.]?\s*([a-z]?\d+)")),
)
# The kinds numbered like that ("tp" also for a labo).
WORK_FAMILY = {"tp": "tp", "labo": "tp", "serie": "serie"}
# K3/K4: the kinds of files that are a work's own sheet (its statement), by the activity's kind.
STATEMENT_TYPES = {"tp": ("tp", "enonce"), "labo": ("tp", "enonce"), "serie": ("serie", "enonce"),
                   "projet": ("enonce", "tp"), "presentation": ("enonce",), "quiz": ("enonce",),
                   "autre": ("enonce", "tp", "serie")}
# K6: the kinds of files whose undated, unnumbered activities are not work to do: lectures, rules.
NOT_WORK_FILES = ("cours", "reglement")
# Words that do not say WHICH work it is: titles are compared without them (K5).
COMMON_WORDS = {
    "a", "au", "aux", "avec", "d", "de", "des", "du", "en", "et", "l", "la", "le", "les", "par", "pour", "sur", "un",
    "une", "and", "of", "on", "the", "to", "tp", "serie", "exercice", "exo", "exemple", "rendu", "rapport", "travaux",
    "pratique", "labo", "laboratoire", "projet", "quiz", "qcm", "cours", "seance",
}


@dataclass
class Source:
    """A file a date or activity was found in."""

    file_id: int
    rel_path: str
    name: str
    url: str
    document_type: str = ""   # K3: "tp", "serie", "planning"... (the AI's), to find a work's own sheet


@dataclass
class Item:
    """One date or one activity, as the pages show it."""

    what: str                  # "deadline" or "activity"
    # A date: "date:4:2026-12-01:test" (P18: its meaning) or "own:2" (your row); an activity: "ai:3,7" (its rows).
    key: str
    subject_id: int
    subject: str
    color: int
    kind: str
    title: str                 # French
    translated: str
    due_date: str              # YYYY-MM-DD, or "" (an activity without a date)
    due_time: str              # HH:MM, or ""
    week: str = ""             # activities: their week on the Activities page ("A03"), or ""
    required: bool = True
    to_check: bool = False     # found by the AI, not confirmed by you
    done: bool = False
    quote: str = ""            # the sentence the AI read the date in
    sources: list = field(default_factory=list)
    ai_ids: list = field(default_factory=list)   # all its AI rows, the ones not shown too (P16)
    shown_ids: list = field(default_factory=list)  # ... the ones the pages show
    own_id: int | None = None
    calendar_id: int | None = None  # a date of the Cyberlearn calendar (part 17a)
    removed: bool = False           # ... a coming one that left the calendar
    done_at: str = ""               # I2: when you ticked it (it stays on Today, green, until the day ends)
    # Activities (K4, K5): every date found for it, its hand-ins (dates of the Deadlines page), a TP's
    # lab day, its number ("tp", "4"; a date's too, P18) and what to do (one short sentence by the AI).
    dates: list = field(default_factory=list)
    hand_ins: list = field(default_factory=list)
    lab_day: str = ""
    work: tuple | None = None
    todo: str = ""

    @property
    def statement(self) -> Source | None:
        """K3: the activity's own sheet (the TP's PDF or page), when one of its files is one; of
        several, the shortest name (the sheet, not its "_supp")."""
        types = STATEMENT_TYPES.get(self.kind, ())
        found = [source for source in self.sources if source.document_type in types]
        return min(found, key=lambda source: len(source.rel_path.rsplit("/", 1)[-1])) if found else None

    @property
    def doable(self) -> bool:
        """Can it be late? Activities and hand-ins yes; exams and tests no (they took place)."""
        return self.what == "activity" or self.kind in DOABLE

    @property
    def tickable(self) -> bool:
        """Can you tick it "done" (H4)? Work always; an exam or a test too when it has a date
        (a QCM you took this morning)."""
        return self.doable or bool(self.due_date)

    @property
    def yours(self) -> bool:
        return self.own_id is not None


def status(item: Item, today: date) -> tuple[str, int]:
    """Where the item is in time, and how many days away: ("done", 0), ("late", 5), ("today", 0),
    ("tomorrow", 1), ("soon", 12), ("past", 3) for an exam that took place, ("no_date", 0).
    Anything you ticked is "done", an exam too (H4)."""
    if item.done:
        return "done", 0
    if not item.due_date:
        return "no_date", 0
    days = (date.fromisoformat(item.due_date) - today).days
    if days < 0:
        return ("late" if item.doable else "past"), -days
    if days == 0:
        return "today", 0
    if days == 1:
        return "tomorrow", 1
    return "soon", days


def upcoming(item: Item, today: date) -> bool:
    """Shown at the top of the Deadlines page: today or later, and work you missed in the last
    7 days (the rest of the past is in the closed "Past" group)."""
    state, days = status(item, today)
    return state in ("today", "tomorrow", "soon") or (state == "late" and days <= RECENT_DAYS)


def near(item: Item, today: date) -> bool:
    """At the top of the lists (H4): where `upcoming` puts it, done or not. A date you tick stays
    where it is (green) and leaves with time: an exam after its day, work 7 days after it."""
    if not item.due_date:
        return False
    days = (date.fromisoformat(item.due_date) - today).days
    return days >= 0 or (item.doable and -days <= RECENT_DAYS)


def list_parts(items: list[Item], today: date, kept=frozenset()) -> tuple[list, list, list]:
    """R2: a list of dates in three parts: what is still to do (the late work first, then what comes, by date), the
    ones done ("Done (N)", closed) and the past ("Past (N)", closed, the newest first). A date ticked while you look
    (its key in `kept`) stays in its place, green, until you leave the page (H4: no row jumps away, and Undo)."""
    top = [item for item in items if near(item, today) and (not item.done or item.key in kept)]
    done = [item for item in items if near(item, today) and item.done and item.key not in kept]
    past = [item for item in reversed(items) if not near(item, today)]
    return top, done, past


# ----- reading -----

def deadline_items(conn: sqlite3.Connection, subject_id: int | None = None, include_removed: bool = False) -> list[Item]:
    """Every date of the active subjects (or of one subject), each shown once, by date and time.
    Dates of missing files and of pages that left the website are not shown (like on the
    subject cards); dates you deleted are hidden. The Cyberlearn calendar's dates (17a) join them:
    the AI's date of the same subject, day and kind becomes part of it. I1: a date without a time joins
    the same date with a time. `include_removed`: also the
    calendar's coming dates that left it (only the pages that list dates show them; the plan,
    the pop-ups and the marks do not count them).
    P16: every row of a date is read, the ones not shown too (a page that left the website, a
    missing file, a row its file no longer gives): a date you deleted or corrected (one row hidden)
    stays away, a date you ticked on one row is done."""
    rows = conn.execute(
        f"""
        SELECT deadlines.*, files.subject_id, files.rel_path, files.document_type, subjects.name AS subject,
               COALESCE(subjects.color, 0) AS color, {db.FILE_NAME} AS file_name, {db.FILE_URL} AS url,
               (deadlines.status = 'source_removed' OR files.event = 'missing' OR deadlines.dropped_at IS NOT NULL)
                   AS gone
        FROM deadlines JOIN files ON files.id = deadlines.file_id JOIN subjects ON subjects.id = files.subject_id
        WHERE subjects.active = 1 {_ONE_SUBJECT if subject_id else ""}
        ORDER BY deadlines.due_date, deadlines.due_time, files.rel_path COLLATE NOCASE, deadlines.id
        """,
        {"subject": subject_id},
    ).fetchall()
    items = [_ai_item("deadline", group, number) for number, group in date_groups(rows)
             if not any(row["hidden"] for row in group) and not all(row["gone"] for row in group)]
    for event in _calendar_items(conn, subject_id, include_removed):
        # P20: only the AI's dates whose work number and time agree with the event (not another TP's hand-in).
        for twin in [item for item in items if item.calendar_id is None and item.subject_id == event.subject_id
                     and item.due_date == event.due_date and item.kind == event.kind
                     and _agree(item.work, event.work) and _agree(item.due_time, event.due_time)]:
            items.remove(twin)
            event.ai_ids += twin.ai_ids
            event.shown_ids += twin.shown_ids
            event.sources += twin.sources
            event.work = event.work or twin.work
            event.done = event.done or twin.done
            event.done_at = max(event.done_at, twin.done_at)
            event.quote = event.quote or twin.quote
            event.translated = event.translated or twin.translated
        items.append(event)
    for row in conn.execute(
        f"""
        SELECT own_deadlines.*, subjects.name AS subject, COALESCE(subjects.color, 0) AS color,
               files.rel_path, files.document_type, {db.FILE_NAME} AS file_name, {db.FILE_URL} AS url
        FROM own_deadlines JOIN subjects ON subjects.id = own_deadlines.subject_id
        LEFT JOIN files ON files.id = own_deadlines.file_id
        WHERE subjects.active = 1 {_ONE_SUBJECT.replace("files.", "own_deadlines.") if subject_id else ""}
        """,
        {"subject": subject_id},
    ):
        items.append(_own_item("deadline", row))
    _date_keys(items)
    return sorted(items, key=lambda item: (item.due_date, item.due_time or "99:99", item.subject.lower(),
                                           plain(item.title)))


def date_groups(rows: list) -> list[tuple[tuple | None, list]]:
    """The AI's rows of the same date, with its work's number: same subject, day, time and kind. I1:
    a copy without a time joins the one with a time ("QCM A10" and "QCM sur le support … A10" at
    08:15), unless that day has several times for it (two real tests may share a day). K5: two dates
    that name two works ("Rendu TP01", "Rendu du rapport du TP 2") stay two; a copy without a number
    joins the only numbered one of its day, time and kind."""
    groups: dict[tuple, list] = {}
    for row in rows:
        key = (row["subject_id"], row["due_date"], row["due_time"] or "", row["kind"], work_number(row["title_fr"]))
        groups.setdefault(key, []).append(row)
    for key in [key for key in groups if key[4] is None]:
        numbered = [other for other in groups if other[4] is not None and other[:4] == key[:4]]
        if len(numbered) == 1:
            groups[numbered[0]] += groups.pop(key)
    for key in [key for key in groups if not key[2]]:
        timed = [other for other in groups if other[2] and (other[0], other[1], other[3]) == (key[0], key[1], key[3])
                 and (other[4] == key[4] or None in (other[4], key[4]))]
        if len(timed) == 1:
            groups[timed[0]] += groups.pop(key)
    return [(key[4], group) for key, group in groups.items()]


def _agree(first, second) -> bool:
    """Two dates' numbers (or times) agree when they are the same, or one of them has none."""
    return not first or not second or first == second


def _date_keys(items: list[Item]) -> None:
    """P18: a date's key from its meaning, so that a new copy of it (another file, the calendar) keeps
    it: its subject, day and kind, its work's number; its time when two of one kind share the day.
    Your own dates keep "own:<id>"."""
    dated = [item for item in items if not item.yours]
    for item in dated:
        item.key = f"date:{item.subject_id}:{item.due_date}:{item.kind}" + (
            f":{item.work[0]}{item.work[1]}" if item.work else "")
    shared = Counter(item.key for item in dated)
    for item in dated:
        if shared[item.key] > 1:
            item.key += f"@{item.due_time or '-'}"
    # Still twice (two calendar events of one kind at one time): the others are told apart by their rows.
    seen: Counter = Counter()
    for item in sorted(dated, key=lambda item: (item.calendar_id or 0, min(item.ai_ids, default=0))):
        seen[item.key] += 1
        if seen[item.key] > 1:
            item.key += f"#{seen[item.key]}"


def find(items: list[Item], key: str) -> Item | None:
    """The item of a key, also of a key saved before P18 (a message's "ai:3,7" or "cal:5"): the
    item that holds one of those rows."""
    for item in items:
        if item.key == key:
            return item
    if key.startswith("ai:"):
        ids = {int(part) for part in key[3:].split(",") if part.isdigit()}
        return next((item for item in items if ids & set(item.ai_ids)), None)
    if key.startswith("cal:") and key[4:].isdigit():
        return next((item for item in items if item.calendar_id == int(key[4:])), None)
    return None


def shown_rows(conn: sqlite3.Connection, subject_id: int) -> tuple[set[int], set[int]]:
    """The ids of the AI's date rows and activity rows of a subject that the pages show (P16: not the
    rows of a date you deleted or corrected, nor rows that are gone): for the fiche."""
    dates = {row_id for item in deadline_items(conn, subject_id) for row_id in item.shown_ids}
    activities = {row_id for item in activity_items(conn, subject_id) for row_id in item.shown_ids}
    return dates, activities


def activity_items(conn: sqlite3.Connection, subject_id: int | None = None, deadlines: list | None = None,
                   weeks: dict | None = None) -> list[Item]:
    """Every activity of the active subjects (or of one subject), each shown once (K5: the same TP
    or série by its number, see work_groups), with its hand-ins: the hand-in still open leads (its
    day and time), else the last one; a TP's earlier day is its lab day. P16: like the dates, every row
    is read, and an activity you deleted or corrected on one of its rows stays away. C2a: a caller that
    has them already gives the same subjects' `deadlines` (deadline_items()) and `weeks` ({subject id: its
    weeks}, subject_units())."""
    rows = conn.execute(
        f"""
        SELECT activities.*, files.subject_id, files.rel_path, files.document_type, subjects.name AS subject,
               COALESCE(subjects.color, 0) AS color, {db.FILE_NAME} AS file_name, {db.FILE_URL} AS url,
               (files.event = 'missing' OR activities.dropped_at IS NOT NULL) AS gone
        FROM activities JOIN files ON files.id = activities.file_id JOIN subjects ON subjects.id = files.subject_id
        WHERE subjects.active = 1 {_ONE_SUBJECT if subject_id else ""}
        ORDER BY activities.due_date IS NULL, activities.due_date, files.rel_path COLLATE NOCASE, activities.id
        """,
        {"subject": subject_id},
    ).fetchall()
    items = [_ai_activity(group) for group in work_groups(rows)
             if not any(row["hidden"] for row in group) and not all(row["gone"] for row in group)]
    for row in conn.execute(
        f"""
        SELECT own_activities.*, subjects.name AS subject, COALESCE(subjects.color, 0) AS color,
               files.rel_path, files.document_type, {db.FILE_NAME} AS file_name, {db.FILE_URL} AS url
        FROM own_activities JOIN subjects ON subjects.id = own_activities.subject_id
        LEFT JOIN files ON files.id = own_activities.file_id
        WHERE subjects.active = 1 {_ONE_SUBJECT.replace("files.", "own_activities.") if subject_id else ""}
        """,
        {"subject": subject_id},
    ):
        items.append(_own_item("activity", row))
    # Each activity's week: the week of the course its page belongs to (as on the subject page);
    # its own sheet's first.
    if weeks is None:
        weeks = {subject: set(subject_units(conn, subject)) for subject in {item.subject_id for item in items}}
    if deadlines is None:
        deadlines = deadline_items(conn, subject_id) if items else []
    for item in items:
        if not item.week:
            statement = item.statement
            item.week = _unit_of(([statement] if statement else []) + item.sources, weeks[item.subject_id])
        item.hand_ins = _hand_ins_of(item, deadlines)
        _lead(item)
    return sorted(items, key=lambda item: (item.subject.lower(), item.due_date or "9999", plain(item.title)))


def is_not_work(item: Item) -> bool:
    """K6: not work to do or to hand in: an exercise or an example worked through inside a lecture
    ("Exercice : déphasage", "Exemple : impulsions…"), or a rule ("Rapports de travaux pratiques, à
    rendre avant le TP suivant"): no date, no number, found only in lectures or rules. Yours never."""
    return (not item.yours and not item.due_date and item.work is None and bool(item.sources)
            and all(source.document_type in NOT_WORK_FILES for source in item.sources))


def done_before(item: Item, today: date) -> bool:
    """K7: ticked before today (it goes into its type's closed "Done" group); ticked today it stays
    where it is, green, until the day ends (like Today's dates, I2)."""
    return item.done and (item.done_at or "")[:10] < today.isoformat()


@functools.lru_cache(maxsize=4096)   # C2a: the plan and the dates ask it for every row, many times
def work_number(title: str, kind: str = "") -> tuple[str, str] | None:
    """K5: ("tp", "4") for "TP4 - Vérification des théorèmes", ("serie", "2") for "Série 2 : ...",
    or None. With a kind, only its own family is read (a TP's number, not a série's); without
    one (a hand-in's title), a TP's number first, then a série's."""
    text = _bare(title)
    families = [WORK_FAMILY[kind]] if kind in WORK_FAMILY else ([] if kind else ["tp", "serie"])
    for family, pattern in WORK_NUMBERS:
        if family in families:
            found = pattern.search(text)
            if found:
                return family, found.group(1)
    return None


def work_groups(rows: list) -> list[list]:
    """K5: the AI's rows of the same activity, together. With a number: the same subject, family
    and number (the planning, the TP's own sheet, the course outline); two rows of ONE file with
    other words and other days are two works (a planning that lists them both). Without a
    number: the same subject and kind, the same words (or the same title), the same day or no day."""
    numbered: dict[tuple, list] = {}
    others: dict[tuple, list] = {}
    for row in rows:
        number = work_number(row["title_fr"], row["kind"])
        if number is not None:
            numbered.setdefault((row["subject_id"], *number), []).append(row)
        else:
            others.setdefault((row["subject_id"], row["kind"]), []).append(row)
    works = {key: _clusters(same, numbered=True) for key, same in numbered.items()}
    groups = [group for clusters in works.values() for group in clusters]
    for (subject_id, kind), same in others.items():
        family = WORK_FAMILY.get(kind)
        candidates = [group for (subject, each, _number), clusters in works.items()
                      if subject == subject_id and each == family for group in clusters]
        for group in _clusters(same, numbered=False):
            work = _named_work(group, candidates)
            if work is not None:
                work += group
            else:
                groups.append(group)
    return groups


def _named_work(group: list, candidates: list[list]) -> list | None:
    """The one numbered work a group without a number clearly names (at least two of its words, and
    half of the shorter title's): "TP environnement de développement web (nginx, PHP, Xdebug)" on a
    week's page is "A02-TP02 - Environnement de développement web et manuel technique"."""
    found = []
    for candidate in candidates:
        for row in group:
            words = _words(row["title_fr"])
            if not all(_may_join(row, words, other, True) for other in candidate):
                break
            if any(len(words & _words(other["title_fr"])) >= max(2, min(len(words), len(_words(other["title_fr"]))) / 2)
                   for other in candidate):
                found.append(candidate)
                break
    return found[0] if len(found) == 1 else None


def _clusters(rows: list, numbered: bool) -> list[list]:
    """The rows of one numbered work (or of one kind) in groups of the same activity. The rows with
    a date come first; a row joins the group whose words agree with it, else the only group it
    fits, else it starts its own."""
    groups: list[list] = []
    for row in sorted(rows, key=lambda row: (not row["due_date"], row["due_date"] or "")):
        words = _words(row["title_fr"])
        fits = [group for group in groups if all(_may_join(row, words, other, numbered) for other in group)]
        if numbered:
            agreeing = [group for group in fits
                        if any(_same_words(words, _words(other["title_fr"]), True) for other in group)]
            fits = agreeing or (fits if len(fits) == 1 else [])
        if fits:
            fits[0].append(row)
        else:
            groups.append([row])
    return groups


def _may_join(row, words: set, other, numbered: bool) -> bool:
    """Can these two rows be the same activity? Not when one file gives them on other days with
    other words; without a number, only with the same title or words, on the same day or one
    without a day."""
    other_words = _words(other["title_fr"])
    other_day = (row["due_date"] or "") != (other["due_date"] or "") and row["due_date"] and other["due_date"]
    if row["file_id"] == other["file_id"] and other_day and not _same_words(words, other_words, numbered):
        return False
    if numbered:
        return True
    if plain(row["title_fr"]) == plain(other["title_fr"]):
        return not other_day
    return not other_day and _same_words(words, other_words, numbered)


@functools.lru_cache(maxsize=4096)
def _words(title: str) -> frozenset[str]:
    """The words that say which work it is: no accents, no small words, no "TP 4" (K5)."""
    text = _bare(title)
    for _family, pattern in WORK_NUMBERS:
        text = pattern.sub(" ", text)
    words = set()
    for word in re.findall(r"[a-z0-9]+", text):
        if len(word) > 3 and word.endswith("s"):
            word = word[:-1]   # "segments" and "segment"
        if word not in COMMON_WORDS:
            words.add(word)
    return frozenset(words)


def _same_words(first: set, second: set, numbered: bool) -> bool:
    """Do two titles name the same work? One's words inside the other's ("TP6 - AOP" and "TP6 - Les
    amplificateurs opérationnels (AOP)"), or most words shared. A title with no words of its own
    ("TP 4") agrees with any title of its number, never without one."""
    if not first or not second:
        return numbered
    if first <= second or second <= first:
        return True
    return len(first & second) / len(first | second) >= 0.6


# C2a: kept for the plan's titles (a cache of its own: a shared one would hold long texts too).
_bare = functools.lru_cache(maxsize=4096)(bare)


_ONE_SUBJECT = "AND files.subject_id = :subject"   # in the queries above


def _sources(rows: list) -> list[Source]:
    """The files of these rows, each once."""
    sources, seen = [], set()
    for row in rows:
        if row["file_id"] not in seen:
            seen.add(row["file_id"])
            sources.append(Source(row["file_id"], row["rel_path"], row["file_name"] or "", row["url"] or "",
                                  row["document_type"] or ""))
    return sources


def _ai_item(what: str, rows: list, number: tuple | None = None) -> Item:
    """One date from the AI's rows of the same date (at least one of them shown). Its title is the one
    most of the shown files give (on a tie, a copy's with a time: I1); it is to check until you
    confirm it; it is done when you ticked it, on any of its rows (P16)."""
    shown = [row for row in rows if not row["gone"]]
    counts = Counter(row["title_fr"] for row in shown)
    timed = {row["title_fr"] for row in shown if row["due_time"]}
    title = max(counts, key=lambda each: (counts[each], each in timed))
    first = next(row for row in shown if row["title_fr"] == title)
    return Item(
        what=what,
        key="ai:" + ",".join(str(row["id"]) for row in rows),
        subject_id=first["subject_id"], subject=first["subject"], color=first["color"], kind=first["kind"],
        title=title, translated=first["title_translated"] or "",
        due_date=first["due_date"] or "",
        due_time=next((row["due_time"] for row in rows if row["due_time"]), ""),
        to_check=not any(row["status"] == "confirmed" for row in rows),
        done=any(row["done"] for row in rows),
        quote=next((row["source_quote"] for row in shown + rows if row["source_quote"]), ""),
        sources=_sources(shown), ai_ids=[row["id"] for row in rows], shown_ids=[row["id"] for row in shown],
        done_at=max((row["done_at"] or "" for row in rows if row["done"]), default=""),
        work=number,
    )


def _ai_activity(rows: list) -> Item:
    """One activity from the AI's rows of the same work (K5; at least one of them shown). Its title: its
    own sheet's, else the one most files give; all its dates (which one leads comes with its hand-ins:
    _lead). Done when you ticked it on any of its rows (P16)."""
    shown = [row for row in rows if not row["gone"]]
    counts = Counter(row["title_fr"] for row in shown)
    on_sheet = {row["title_fr"] for row in shown if row["document_type"] in STATEMENT_TYPES.get(row["kind"], ())}
    title = max(counts, key=lambda each: (each in on_sheet, counts[each]))
    first = next(row for row in shown if row["title_fr"] == title)
    dates = sorted({row["due_date"] for row in shown if row["due_date"]})
    # What to do: the title's own row's first, then any other.
    todo = next((row["todo"] for row in sorted(shown, key=lambda row: row["title_fr"] != title) + rows
                 if row["todo"]), "")
    return Item(
        what="activity", key="ai:" + ",".join(str(row["id"]) for row in rows),
        subject_id=first["subject_id"], subject=first["subject"], color=first["color"], kind=first["kind"],
        title=title,
        translated=next((row["title_translated"] for row in shown if row["title_fr"] == title
                         and row["title_translated"]), ""),
        due_date=dates[-1] if dates else "", due_time="",
        required=any(row["required"] for row in shown),
        done=any(row["done"] for row in rows),
        sources=_sources(shown), ai_ids=[row["id"] for row in rows], shown_ids=[row["id"] for row in shown],
        done_at=max((row["done_at"] or "" for row in rows if row["done"]), default=""),
        dates=dates, work=work_number(title, first["kind"]), todo=todo,
    )


def _hand_ins_of(item: Item, deadlines: list[Item]) -> list[Item]:
    """K4/K5: the dates to hand in this activity, by day and time. A date that names a TP or a série
    ("Rendu du rapport du TP 1") belongs to the activity with that number; one without a number, to
    the activity whose own sheet it was found in, or to the activity of the same day."""
    wanted = LINKED_KINDS.get(item.kind)
    if not wanted:
        return []
    sheets = {source.file_id for source in item.sources if source.document_type in STATEMENT_TYPES.get(item.kind, ())}
    found = []
    for other in deadlines:
        if other.subject_id != item.subject_id or other.kind != wanted:
            continue
        named = work_number(other.title)
        if named is not None:
            if named == item.work:
                found.append(other)
        elif other.due_date in item.dates or any(source.file_id in sheets for source in other.sources):
            found.append(other)
    return sorted(found, key=lambda other: (other.due_date, other.due_time or "99:99"))


def _lead(item: Item) -> None:
    """K5: the hand-in leads the row: the first one still open, else the last one (its day and its
    time); without hand-ins, its last date. Your own activity keeps your date (with the time of a
    hand-in that day). An activity whose hand-ins are all done is done. A TP's earlier day that is
    not a hand-in is its lab day."""
    if item.yours:
        same_day = [other for other in item.hand_ins if other.due_date == item.due_date and other.due_time]
        item.due_time = same_day[0].due_time if same_day else ""
    else:
        open_ones = [other for other in item.hand_ins if not other.done]
        lead = open_ones[0] if open_ones else None
        if lead is None and item.hand_ins:
            # P43: all handed in: the earliest of the ones ticked last leads, the one that led before that tick, so
            # the row a tick made done stays where it was (the last hand-in moved it down the list).
            last = max(other.done_at or "" for other in item.hand_ins)
            lead = next(other for other in item.hand_ins if (other.done_at or "") == last)
        if lead is not None:
            item.due_date, item.due_time = lead.due_date, lead.due_time
    if item.hand_ins and all(other.done for other in item.hand_ins) and not item.done:
        item.done = True
        item.done_at = max(other.done_at for other in item.hand_ins)
    if item.kind in WORK_FAMILY and WORK_FAMILY[item.kind] == "tp" and item.due_date:
        hand_in_days = {other.due_date for other in item.hand_ins}
        earlier = [day for day in item.dates if day < item.due_date and day not in hand_in_days]
        item.lab_day = earlier[-1] if earlier else ""


def _calendar_items(conn: sqlite3.Connection, subject_id: int | None, include_removed: bool) -> list[Item]:
    """The dates of the Cyberlearn courses you linked to a subject (part 17a)."""
    rows = conn.execute(
        f"""
        SELECT calendar_events.*, calendar_courses.subject_id, subjects.name AS subject,
               COALESCE(subjects.color, 0) AS color
        FROM calendar_events JOIN calendar_courses ON calendar_courses.course = calendar_events.course
        JOIN subjects ON subjects.id = calendar_courses.subject_id
        WHERE calendar_courses.confirmed = 1 AND calendar_events.hidden = 0 AND subjects.active = 1
          {"" if include_removed else "AND calendar_events.removed = 0"}
          {"AND calendar_courses.subject_id = :subject" if subject_id else ""}
        """,
        {"subject": subject_id},
    ).fetchall()
    return [Item(what="deadline", key=f"cal:{row['id']}", subject_id=row["subject_id"], subject=row["subject"],
                 color=row["color"], kind=row["kind"], title=row["title"], translated="", due_date=row["due_date"],
                 due_time=row["due_time"] or "", done=bool(row["done"]), calendar_id=row["id"],
                 removed=bool(row["removed"]), done_at=(row["done_at"] or "") if row["done"] else "",
                 work=work_number(row["title"])) for row in rows]


def _own_item(what: str, row) -> Item:
    """One of your own dates or activities."""
    sources = ([Source(row["file_id"], row["rel_path"], row["file_name"] or "", row["url"] or "",
                       row["document_type"] or "")] if row["file_id"] else [])
    is_deadline = what == "deadline"
    return Item(
        what=what, key=f"own:{row['id']}", subject_id=row["subject_id"], subject=row["subject"], color=row["color"],
        kind=row["kind"], title=row["title"], translated=row["title_translated"] or "",
        due_date=row["due_date"] or "", due_time=(row["due_time"] or "") if is_deadline else "",
        week="" if is_deadline else (row["week"] or ""),
        required=True if is_deadline else bool(row["required"]),
        done=bool(row["done"]), sources=sources, own_id=row["id"],
        done_at=(row["done_at"] or "") if row["done"] else "",
        dates=[] if is_deadline or not row["due_date"] else [row["due_date"]],
        work=None if is_deadline else work_number(row["title"], row["kind"]),
        todo="" if is_deadline else (row["todo"] or ""),
    )


def _unit_of(sources: list, weeks: set) -> str:
    """The week ("A03") of the first source that is inside one of the course's weeks, or ""."""
    for source in sources:
        folder = study_store.unit_folder(source.rel_path or "")
        if folder and study_store.unit_label(folder) in weeks:
            return study_store.unit_label(folder)
    return ""


def subject_units(conn: sqlite3.Connection, subject_id: int) -> list[str]:
    """The weeks of a subject (A01, A02...), as on its subject page: for the Week field."""
    row = conn.execute("SELECT name FROM subjects WHERE id = ?", (subject_id,)).fetchone()
    if row is None:
        return []
    return [group.label for group in study_store.page_groups(study_store.documents(conn, row["name"]))
            if group.kind == "unit"]


# ----- your changes -----

def confirm(conn: sqlite3.Connection, item: Item) -> None:
    """"Looks right": the date found by the AI is confirmed."""
    with conn:
        conn.executemany("UPDATE deadlines SET status = 'confirmed' WHERE id = ? AND status = 'to_check'",
                         [(row_id,) for row_id in item.ai_ids])


def set_done(conn: sqlite3.Connection, item: Item, done: bool) -> None:
    """Tick (or untick) an item, and the items linked to it: an activity and its hand-ins. K5: a
    hand-in ticks its activity only when it is the last one still open. I2: when, too."""
    stamp = _now() if done else None
    others = linked_items(conn, item)
    if item.what == "deadline" and done:
        others = [activity for activity in others
                  if all(hand_in.done or hand_in.key == item.key for hand_in in activity.hand_ins)]
    with conn:
        for each in [item] + others:
            table = _tables(each)
            if each.yours:
                conn.execute(f"UPDATE {table[1]} SET done = ?, done_at = ? WHERE id = ?", (int(done), stamp, each.own_id))
            else:
                conn.executemany(f"UPDATE {table[0]} SET done = ?, done_at = ? WHERE id = ?",
                                 [(int(done), stamp, row_id) for row_id in each.ai_ids])
            if each.calendar_id is not None:
                conn.execute("UPDATE calendar_events SET done = ?, done_at = ? WHERE id = ?",
                             (int(done), stamp, each.calendar_id))


def linked_items(conn: sqlite3.Connection, item: Item) -> list[Item]:
    """The other side of the same work: for an activity, its hand-ins; for a hand-in, its activity
    (K5: by the number in its title, the activity's own sheet, or the same day: _hand_ins_of)."""
    activities = activity_items(conn, item.subject_id)
    if item.what == "activity":
        same = next((other for other in activities if other.key == item.key), None)
        return same.hand_ins if same is not None else []
    return [other for other in activities if any(hand_in.key == item.key for hand_in in other.hand_ins)]


def delete(conn: sqlite3.Connection, item: Item) -> None:
    """Delete an item. One the AI found is only hidden, so a new analysis does not bring it back."""
    table = _tables(item)
    with conn:
        if item.yours:
            conn.execute(f"DELETE FROM {table[1]} WHERE id = ?", (item.own_id,))
        else:
            conn.executemany(f"UPDATE {table[0]} SET hidden = 1 WHERE id = ?", [(row_id,) for row_id in item.ai_ids])
        if item.calendar_id is not None:
            conn.execute("UPDATE calendar_events SET hidden = 1 WHERE id = ?", (item.calendar_id,))


def save_deadline(conn: sqlite3.Connection, item: Item | None, subject_id: int, kind: str, title: str,
                  due_date: str, due_time: str) -> None:
    """Add a date (item None) or save your changes to one. A date the AI found becomes yours: its
    rows are hidden, and a new analysis that reads the same thing again changes nothing.
    Saving without a change only confirms it; P19: a new subject is a change."""
    title = " ".join(title.split())
    values = (subject_id, title, kind, due_date, due_time or None)
    if item is not None and (item.subject_id, item.title, item.kind, item.due_date, item.due_time or None) == values:
        confirm(conn, item)
        return
    with conn:
        if item is not None and item.yours:
            translated = item.translated if title == item.title else None
            conn.execute("UPDATE own_deadlines SET subject_id = ?, title = ?, title_translated = ?, kind = ?,"
                         " due_date = ?, due_time = ? WHERE id = ?",
                         (subject_id, title, translated, kind, due_date, due_time or None, item.own_id))
            return
        done = _done_now(conn, "deadlines", item)
        if item is not None:
            conn.executemany("UPDATE deadlines SET hidden = 1 WHERE id = ?", [(row_id,) for row_id in item.ai_ids])
            if item.calendar_id is not None:
                conn.execute("UPDATE calendar_events SET hidden = 1 WHERE id = ?", (item.calendar_id,))
        conn.execute(
            "INSERT INTO own_deadlines (subject_id, file_id, title, title_translated, kind, due_date, due_time, done,"
            " done_at, made_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (item.subject_id if item else subject_id, item.sources[0].file_id if item and item.sources else None,
             title, (item.translated or None) if item and title == item.title else None, kind, due_date,
             due_time or None, done, (item.done_at or None) if item and done else None, _now()),
        )


def save_activity(conn: sqlite3.Connection, item: Item | None, subject_id: int, kind: str, title: str,
                  due_date: str, week: str, required: bool) -> None:
    """Add an activity (item None) or save your changes to one (like save_deadline)."""
    title = " ".join(title.split())
    if item is not None and (item.subject_id, item.title, item.kind, item.due_date, item.week, item.required) == \
            (subject_id, title, kind, due_date, week, required):
        return  # nothing changed
    with conn:
        if item is not None and item.yours:
            translated = item.translated if title == item.title else None
            conn.execute("UPDATE own_activities SET subject_id = ?, title = ?, title_translated = ?, kind = ?,"
                         " due_date = ?, week = ?, required = ? WHERE id = ?",
                         (subject_id, title, translated, kind, due_date or None, week or None, int(required),
                          item.own_id))
            return
        done = _done_now(conn, "activities", item)
        if item is not None:
            conn.executemany("UPDATE activities SET hidden = 1 WHERE id = ?", [(row_id,) for row_id in item.ai_ids])
        # K3/K4: your version keeps the activity's own sheet and what to do.
        source = (item.statement or item.sources[0]) if item and item.sources else None
        conn.execute(
            "INSERT INTO own_activities (subject_id, file_id, title, title_translated, kind, due_date, week, required,"
            " done, done_at, made_at, todo) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (item.subject_id if item else subject_id, source.file_id if source else None,
             title, (item.translated or None) if item and title == item.title else None, kind, due_date or None,
             week or None, int(required), done, (item.done_at or None) if item and done else None, _now(),
             (item.todo or None) if item else None),
        )


def _done_now(conn: sqlite3.Connection, table: str, item: Item | None) -> int:
    """Is the AI's item ticked done now? Read in the database: the item may have been read before
    you ticked it. A new item is not done."""
    if item is None:
        return 0
    done = 0
    if item.calendar_id is not None:
        done = conn.execute("SELECT done FROM calendar_events WHERE id = ?", (item.calendar_id,)).fetchone()[0]
    if item.ai_ids:
        marks = ", ".join("?" for _ in item.ai_ids)
        done = max(done, conn.execute(f"SELECT MAX(done) FROM {table} WHERE id IN ({marks})", item.ai_ids).fetchone()[0] or 0)
    return int(done or 0)


def snapshot(conn: sqlite3.Connection, items: list[Item]) -> list[tuple[str, dict]]:
    """M3: the rows these items (and the items linked to them: a TP and its hand-ins) are made of, as they are
    now: what Undo puts back."""
    seen: set[tuple[str, int]] = set()
    rows = []
    for item in items + [linked for item in items for linked in linked_items(conn, item)]:
        table = _tables(item)
        places = [(table[1], item.own_id)] if item.yours else [(table[0], row_id) for row_id in item.ai_ids]
        if item.calendar_id is not None:
            places.append(("calendar_events", item.calendar_id))
        for name, row_id in places:
            if (name, row_id) in seen:
                continue
            seen.add((name, row_id))
            row = conn.execute(f"SELECT * FROM {name} WHERE id = ?", (row_id,)).fetchone()
            if row is not None:
                rows.append((name, dict(row)))
    return rows


def restore(conn: sqlite3.Connection, rows: list[tuple[str, dict]]) -> None:
    """M3, Undo: the rows as they were; a date or an activity of yours that was deleted comes back as it was."""
    with conn:
        for name, row in rows:
            columns = list(row)
            if conn.execute(f"SELECT 1 FROM {name} WHERE id = ?", (row["id"],)).fetchone():
                conn.execute(f"UPDATE {name} SET {', '.join(f'{column} = ?' for column in columns)} WHERE id = ?",
                             [*row.values(), row["id"]])
            else:
                conn.execute(f"INSERT INTO {name} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                             list(row.values()))


def _tables(item: Item) -> tuple[str, str]:
    """(the AI's table, your table) for this kind of item."""
    return ("deadlines", "own_deadlines") if item.what == "deadline" else ("activities", "own_activities")


_now = db.now_stamp   # C3f: the tests replace it
