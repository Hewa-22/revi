"""
Cyberlearn's calendar (part 17a): HES-SO's Moodle exports your calendar at an iCal address with its
own key (you paste it on the Settings page). The app reads it every 6 hours, with no login and no AI.
No window here: the reading runs in app/ui/calendar_control.py.
  - due dates and closings become dates (an assignment's due date, a quiz's closing, course events
    like an exam); openings are left out
  - each Cyberlearn course is linked to a subject once: the app proposes the closest name, you
    confirm it in Settings; a course linked to no subject is left out
  - a coming date that disappears from the calendar stays, marked "removed from Cyberlearn"
The address holds a key: it is never written into the log or the database.
Part 17b: the moment of each login (never the session) and when to remind you to log in again.
"""
import difflib
import logging
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from app import db
from app.web import moodle, sites
from app.web.crawler import CrawlReport
from app.words import bare

logger = logging.getLogger(__name__)

# Moodle writes an event's name in the site's language: English, French or German words are known.
OPENS = re.compile(r"\b(opens?|ouvre|ouverture|öffnet)\b", re.IGNORECASE)
CLOSES = re.compile(r"(\bdue\b|à remettre|à rendre|remise|\bcloses?\b|\bferme\b|fermeture|fällig|schließt)",
                    re.IGNORECASE)
EXAM = re.compile(r"\b(exam|examen|examens|prüfung|travail écrit|te\s?\d)", re.IGNORECASE)
QUIZ = re.compile(r"\b(quiz|qcm|test|questionnaire)", re.IGNORECASE)
DUE = re.compile(r"(\bis due\b|à remettre|à rendre|remise|rendu|devoir|assignment|fällig|abgabe)", re.IGNORECASE)
# The words Moodle adds around a name: "TP 3 is due" -> "TP 3".
NOISE = re.compile(r"\s*\b(is due|est à remettre|est à rendre|doit être rendu|closes|se ferme|ferme)\s*$"
                   r"|^\s*(à remettre|fermeture|remise)\s*:\s*", re.IGNORECASE)
MATCH = 0.8          # the least likeness between a word of a course's name and a word of a subject's
# Words that do not tell one course from another (the school, a kind of course).
COMMON_WORDS = {"heia", "hefr", "cours", "course", "introduction", "initiation", "projet", "project", "base", "bases",
                "atelier", "module", "travaux", "pratiques", "generale", "general"}
CHECKS_KEPT = 50     # the readings kept in the table calendar_checks


@dataclass
class Event:
    uid: str
    course: str           # "" for an event of no course (yours, or the whole site's): left out
    title: str
    kind: str             # rendu, test, examen, autre
    due_date: str         # YYYY-MM-DD on this PC's clock
    due_time: str         # HH:MM, or "" for a whole day


# ----- reading iCal -----

def unfold(text: str) -> list[str]:
    """iCal cuts long lines: a line that starts with a space or a tab goes on the line before."""
    lines: list[str] = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line[:1] in (" ", "\t") and lines:
            lines[-1] += line[1:]
        else:
            lines.append(line)
    return lines


def unescape(value: str) -> str:
    return re.sub(r"\\([nN,;\\])", lambda found: "\n" if found.group(1) in "nN" else found.group(1), value)


def moment(value: str) -> tuple[str, str] | None:
    """A DTSTART: (day, time) on this PC's clock. A UTC time ("…Z") is turned into it; a time with
    no zone is taken as it is (the PC is in Switzerland, like Cyberlearn); a whole day has no time."""
    value = value.strip()
    if re.fullmatch(r"\d{8}", value):
        return datetime.strptime(value, "%Y%m%d").date().isoformat(), ""
    found = re.fullmatch(r"(\d{8}T\d{4})\d{0,2}(Z?)", value)
    if not found:
        return None
    stamp = datetime.strptime(found.group(1), "%Y%m%dT%H%M")
    if found.group(2):
        stamp = stamp.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
    return stamp.date().isoformat(), stamp.strftime("%H:%M")


def classify(summary: str) -> str | None:
    """The kind of date an event is, or None for an opening (left out)."""
    if OPENS.search(summary) and not CLOSES.search(summary):
        return None
    if EXAM.search(summary):
        return "examen"
    if QUIZ.search(summary):
        return "test"
    if DUE.search(summary):
        return "rendu"
    return "autre"


def clean_title(summary: str) -> str:
    title = NOISE.sub("", summary).strip(" «»\"'")
    return title or summary


def parse(text: str) -> list[Event]:
    """The events of an iCal text that become dates (openings are left out). P20: an event with a date that
    does not exist, or a UID given twice (its second copy), is left out and counted in the log; the rest of
    the reading is kept."""
    events, fields, seen, skipped = [], None, set(), 0
    for line in unfold(text):
        upper = line.strip().upper()
        if upper == "BEGIN:VEVENT":
            fields = {}
        elif upper == "END:VEVENT":
            try:
                event = _event(fields) if fields is not None else None
            except ValueError:   # a day like 20261332: no such date
                event, skipped = None, skipped + 1
            if event is not None and event.uid in seen:
                event, skipped = None, skipped + 1
            if event is not None:
                seen.add(event.uid)
                events.append(event)
            fields = None
        elif fields is not None and ":" in line:
            name, value = line.split(":", 1)
            fields.setdefault(name.split(";", 1)[0].strip().upper(), (name, value))
    if skipped:
        logger.warning("The Cyberlearn calendar: %d event(s) left out (a date that does not exist, or a UID twice)",
                       skipped)
    return events


def _event(fields: dict) -> Event | None:
    if not all(key in fields for key in ("UID", "SUMMARY", "DTSTART")):
        return None
    summary = " ".join(unescape(fields["SUMMARY"][1]).split())
    kind = classify(summary)
    when = moment(fields["DTSTART"][1])
    if kind is None or when is None:
        return None
    course = unescape(fields["CATEGORIES"][1]).split(",")[0].strip() if "CATEGORIES" in fields else ""
    return Event(fields["UID"][1].strip(), " ".join(course.split()), clean_title(summary), kind, *when)


# ----- the courses -----

def _words(text: str) -> str:
    """A name for comparing: small letters, no accents, no years or brackets."""
    text = re.sub(r"\(.*?\)|\[.*?\]|\d{4}(-\d{2,4})?", " ", bare(text))
    return " ".join(re.findall(r"[a-z]+", text))


def propose(conn: sqlite3.Connection, course: str) -> int | None:
    """The subject with a word like a word of the course's name, compared word by word (the whole
    names made "Téléinformatique" look like "Electronique"). A shortening counts: "TeleInfo"."""
    best, best_id = 0.0, None
    words = _long_words(course)
    for row in db.list_subjects(conn):
        for subject_word in _long_words(row["name"]):
            for word in words:
                likeness = _likeness(word, subject_word)
                if likeness > best:
                    best, best_id = likeness, row["id"]
    return best_id if best >= MATCH else None


def _long_words(text: str) -> list[str]:
    return [word for word in _words(text).split() if len(word) >= 4 and word not in COMMON_WORDS]


def _likeness(word: str, other: str) -> float:
    if word.startswith(other) or other.startswith(word):
        return 1.0
    return difflib.SequenceMatcher(None, word, other).ratio()


@dataclass
class Course:
    course: str
    subject_id: int | None        # confirmed: the subject (None: left out)
    proposed: int | None
    confirmed: bool
    events: int                   # its dates in the calendar (not deleted)
    moodle_id: int | None = None  # its number on Cyberlearn (17c: from your course list)
    fullname: str = ""
    files: int = 0                # its files downloaded (17c)

    @property
    def title(self) -> str:
        return self.fullname or self.course


def courses(conn: sqlite3.Connection) -> list[Course]:
    return [Course(row["course"], row["subject_id"], row["proposed"], bool(row["confirmed"]), row["events"],
                   row["moodle_id"], row["fullname"] or "", row["files"])
            for row in conn.execute(
                """SELECT calendar_courses.*, (SELECT COUNT(*) FROM calendar_events
                       WHERE calendar_events.course = calendar_courses.course AND hidden = 0) AS events,
                          (SELECT COUNT(*) FROM cyberlearn_files WHERE cyberlearn_files.status = 'ok'
                       AND cyberlearn_files.course_id = calendar_courses.moodle_id) AS files
                   FROM calendar_courses ORDER BY COALESCE(fullname, course) COLLATE NOCASE""")]


def link(conn: sqlite3.Connection, course: str, subject_id: int | None) -> None:
    """You confirmed a course's subject (None: the course is left out)."""
    with conn:
        conn.execute("UPDATE calendar_courses SET subject_id = ?, confirmed = 1 WHERE course = ?", (subject_id, course))


# ----- saving a reading -----

@dataclass
class Result:
    events: int = 0                  # the dates of linked courses now in the calendar
    new: int = 0                     # ... new since the last reading
    removed: int = 0                 # ... coming ones that left the calendar
    new_courses: list[str] = field(default_factory=list)


def sync(conn: sqlite3.Connection, events: list[Event], now: datetime) -> Result:
    """Save a reading: new and changed dates, new courses (with a proposal), and the coming dates
    that left the calendar (a past date that is gone only left the export's window: it stays)."""
    stamp, today = now.isoformat(timespec="seconds"), now.date().isoformat()
    known = {row["uid"]: row for row in conn.execute("SELECT * FROM calendar_events")}
    result = Result()
    with conn:
        for course in sorted({event.course for event in events if event.course}):
            row = conn.execute("SELECT confirmed FROM calendar_courses WHERE course = ?", (course,)).fetchone()
            if row is None:
                # Known from your course list (17c) by its full name: the calendar's name becomes its own.
                alias = conn.execute("SELECT course FROM calendar_courses WHERE lower(fullname) = lower(?)",
                                     (course,)).fetchone()
                if alias is not None:
                    conn.execute("UPDATE calendar_courses SET course = ? WHERE course = ?", (course, alias["course"]))
                    row = conn.execute("SELECT confirmed FROM calendar_courses WHERE course = ?", (course,)).fetchone()
            if row is None:
                conn.execute("INSERT INTO calendar_courses (course, proposed, seen_at) VALUES (?, ?, ?)",
                             (course, propose(conn, course), stamp))
                result.new_courses.append(course)
            elif not row["confirmed"]:
                conn.execute("UPDATE calendar_courses SET proposed = ?, seen_at = ? WHERE course = ?",
                             (propose(conn, course), stamp, course))
            else:
                conn.execute("UPDATE calendar_courses SET seen_at = ? WHERE course = ?", (stamp, course))
        linked = {row["course"] for row in conn.execute(
            "SELECT course FROM calendar_courses WHERE confirmed = 1 AND subject_id IS NOT NULL")}
        seen = set()
        for event in events:
            if not event.course:
                continue
            seen.add(event.uid)
            values = (event.course, event.title, event.kind, event.due_date, event.due_time or None, stamp)
            if event.uid in known:
                conn.execute("UPDATE calendar_events SET course = ?, title = ?, kind = ?, due_date = ?, due_time = ?,"
                             " last_seen = ?, removed = 0 WHERE uid = ?", values + (event.uid,))
            else:
                conn.execute("INSERT INTO calendar_events (course, title, kind, due_date, due_time, last_seen, uid,"
                             " first_seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", values + (event.uid, stamp))
                result.new += event.course in linked
            result.events += event.course in linked
        gone = [row for uid, row in known.items()
                if uid not in seen and row["due_date"] >= today and not row["removed"]]
        conn.executemany("UPDATE calendar_events SET removed = 1 WHERE id = ?", [(row["id"],) for row in gone])
        result.removed = sum(1 for row in gone if row["course"] in linked)
    return result


def log_check(conn: sqlite3.Connection, now: datetime, outcome: str, events: int = 0, detail: str = "") -> None:
    with conn:
        conn.execute("INSERT INTO calendar_checks (checked_at, outcome, events, detail) VALUES (?, ?, ?, ?)",
                     (now.isoformat(timespec="seconds"), outcome, events, detail[:300] or None))
        conn.execute("DELETE FROM calendar_checks WHERE id NOT IN (SELECT id FROM calendar_checks ORDER BY id DESC"
                     " LIMIT ?)", (CHECKS_KEPT,))


def last_check(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM calendar_checks ORDER BY id DESC LIMIT 1").fetchone()


def log_login(conn: sqlite3.Connection, now: datetime) -> None:
    """You logged in (17b): only the moment is kept, never the session."""
    with conn:
        conn.execute("INSERT INTO cyberlearn_logins (logged_in_at) VALUES (?)", (now.isoformat(timespec="seconds"),))
        conn.execute("DELETE FROM cyberlearn_logins WHERE id NOT IN (SELECT id FROM cyberlearn_logins ORDER BY id DESC"
                     " LIMIT ?)", (CHECKS_KEPT,))


def last_login(conn: sqlite3.Connection) -> datetime | None:
    row = conn.execute("SELECT logged_in_at FROM cyberlearn_logins ORDER BY id DESC LIMIT 1").fetchone()
    return datetime.fromisoformat(row["logged_in_at"]) if row else None


def login_reason(conn: sqlite3.Connection, now: datetime, days: int) -> str:
    """Why you should log in now (17b), or "": "never" (not yet), "days" (the last login is `days` old),
    "new" (a Cyberlearn date of a linked course appeared since). Only when a course is linked."""
    if not conn.execute("SELECT 1 FROM calendar_courses JOIN subjects ON subjects.id = calendar_courses.subject_id"
                        " WHERE calendar_courses.confirmed = 1 AND subjects.active = 1").fetchone():
        return ""
    last = last_login(conn)
    if last is None:
        return "never"
    if now - last >= timedelta(days=days):
        return "days"
    newer = conn.execute(
        """SELECT 1 FROM calendar_events JOIN calendar_courses ON calendar_courses.course = calendar_events.course
           WHERE calendar_courses.confirmed = 1 AND calendar_courses.subject_id IS NOT NULL
             AND calendar_events.hidden = 0 AND calendar_events.first_seen > ?""",
        (last.isoformat(timespec="seconds"),)).fetchone()
    return "new" if newer else ""


def due(conn: sqlite3.Connection, hours: float, now: datetime) -> bool:
    """Is the calendar due for a reading?"""
    last = last_check(conn)
    return last is None or now - datetime.fromisoformat(last["checked_at"]) >= timedelta(hours=hours)


# ----- your courses' files (17c) -----

def save_courses(conn: sqlite3.Connection, found: list, now: datetime) -> list[str]:
    """Your course list from Cyberlearn: a course takes the calendar's row of the same short or full
    name, else gets a row of its own with a proposed subject. Returns the new courses' names."""
    stamp = now.isoformat(timespec="seconds")
    new = []
    with conn:
        for course in found:
            row = conn.execute("SELECT course, confirmed FROM calendar_courses WHERE moodle_id = ?",
                               (course.id,)).fetchone()
            if row is None:
                row = conn.execute(
                    "SELECT course, confirmed FROM calendar_courses WHERE moodle_id IS NULL"
                    " AND (lower(course) = lower(?) OR lower(course) = lower(?))",
                    (course.shortname, course.fullname)).fetchone()
            if row is None:
                name = course.shortname or course.fullname
                if conn.execute("SELECT 1 FROM calendar_courses WHERE course = ?", (name,)).fetchone():
                    name = f"{name} ({course.id})"
                conn.execute("INSERT INTO calendar_courses (course, proposed, seen_at, moodle_id, fullname)"
                             " VALUES (?, ?, ?, ?, ?)",
                             (name, propose(conn, course.fullname or name), stamp, course.id, course.fullname))
                new.append(course.fullname or name)
                continue
            conn.execute("UPDATE calendar_courses SET moodle_id = ?, fullname = ?, seen_at = ? WHERE course = ?",
                         (course.id, course.fullname, stamp, row["course"]))
            if not row["confirmed"]:
                conn.execute("UPDATE calendar_courses SET proposed = ? WHERE course = ?",
                             (propose(conn, course.fullname or row["course"]), row["course"]))
    return new


def to_download(conn: sqlite3.Connection, subject_ids=None) -> list[sqlite3.Row]:
    """The courses linked to a subject whose Cyberlearn number is known, by subject."""
    rows = conn.execute(
        """SELECT calendar_courses.course, calendar_courses.moodle_id,
                  COALESCE(calendar_courses.fullname, calendar_courses.course) AS title,
                  subjects.id AS subject_id, subjects.name AS subject
           FROM calendar_courses JOIN subjects ON subjects.id = calendar_courses.subject_id
           WHERE calendar_courses.confirmed = 1 AND calendar_courses.moodle_id IS NOT NULL AND subjects.active = 1
           ORDER BY subjects.name COLLATE NOCASE, title COLLATE NOCASE""").fetchall()
    return [row for row in rows if subject_ids is None or row["subject_id"] in subject_ids]


def free_courses(conn: sqlite3.Connection) -> list[Course]:
    """Your Cyberlearn courses that are linked to no subject yet (the Add subject window offers them)."""
    return [course for course in courses(conn) if course.moodle_id and not (course.confirmed and course.subject_id)]


def known_files(conn: sqlite3.Connection, subject_id: int, course_id: int) -> dict[str, moodle.KnownFile]:
    """What was downloaded last time from this course into this subject (also what left the course:
    if it comes back, it keeps its place)."""
    rows = conn.execute("SELECT * FROM cyberlearn_files WHERE subject_id = ? AND course_id = ?",
                        (subject_id, course_id))
    return {row["item_key"]: moodle.KnownFile(row["item_key"], row["kind"], row["url"], row["rel_path"],
                                               row["etag"] or "", row["last_modified"] or "",
                                               row["fingerprint"] or "", row["status"] == "removed",
                                               row["status"] == "deleted")
            for row in rows}


def used_paths(conn: sqlite3.Connection, subject_id: int) -> set[str]:
    return {row[0] for row in conn.execute("SELECT rel_path FROM cyberlearn_files WHERE subject_id = ?",
                                           (subject_id,))}


def save_files(conn: sqlite3.Connection, subject_id: int, course_id: int, report: CrawlReport, now: datetime) -> None:
    """Save what a course's download did (like a website's: sites.save_report)."""
    stamp = now.isoformat(timespec="seconds")
    with conn:
        for result in report.results:
            if result.status in ("new", "changed", "unchanged"):
                conn.execute(
                    """INSERT INTO cyberlearn_files (subject_id, course_id, item_key, kind, url, rel_path, etag,
                                                     last_modified, fingerprint, status, first_seen, last_checked)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ok', ?, ?)
                       ON CONFLICT (subject_id, item_key) DO UPDATE SET
                           course_id = excluded.course_id, kind = excluded.kind, url = excluded.url,
                           rel_path = excluded.rel_path, etag = excluded.etag,
                           last_modified = excluded.last_modified, fingerprint = excluded.fingerprint,
                           status = 'ok', last_checked = excluded.last_checked""",
                    (subject_id, course_id, result.key, result.kind, result.url, result.rel_path, result.etag,
                     result.last_modified, result.fingerprint, stamp, stamp))
                sites.mark_source(conn, subject_id, result.rel_path, gone=False)
            elif result.status == "removed":
                conn.execute("UPDATE cyberlearn_files SET status = 'removed', last_checked = ?"
                             " WHERE subject_id = ? AND item_key = ? AND status != 'deleted'",
                             (stamp, subject_id, result.key))
                sites.mark_source(conn, subject_id, result.rel_path, gone=True)
        sites.save_external(conn, subject_id, report, stamp, moodle.FOLDER)
