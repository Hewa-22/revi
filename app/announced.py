"""
Announced dates (part 17d): a course says that new material comes on a date ("Le cours 7 sera
publié le 1er décembre", or Moodle's own "Available from 1 December 2026, 08:00"). That day is a
required update day for its subject:
  - a subject with Cyberlearn courses: an urgent pop-up asks you to download from Cyberlearn, and the
    tray icon keeps a badge until you log in;
  - a subject with a public website: the app checks the website by itself that day.
An announced date is done once that update was made after its moment (a download from Cyberlearn,
or a check of the website). No window here: the rules and the database only.
"""
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.words import bare

# A date found after its day (an old page that says "the slides of week 1 come on 15 September") is
# no news: only a date known before it came is a required update. And a reminder that was ignored
# for two weeks stops by itself.
DUE_DAYS = 14

MONTHS = {
    "january": 1, "janvier": 1, "januar": 1, "jan": 1, "janv": 1,
    "february": 2, "fevrier": 2, "februar": 2, "feb": 2, "fev": 2, "fevr": 2,
    "march": 3, "mars": 3, "marz": 3, "mar": 3,
    "april": 4, "avril": 4, "apr": 4, "avr": 4,
    "may": 5, "mai": 5,
    "june": 6, "juin": 6, "juni": 6, "jun": 6,
    "july": 7, "juillet": 7, "juli": 7, "jul": 7, "juil": 7,
    "august": 8, "aout": 8, "aug": 8,
    "september": 9, "septembre": 9, "sep": 9, "sept": 9,
    "october": 10, "octobre": 10, "oktober": 10, "oct": 10, "okt": 10,
    "november": 11, "novembre": 11, "nov": 11,
    "december": 12, "decembre": 12, "dezember": 12, "dec": 12, "dez": 12,
}
# "1 December 2026, 8:00 AM", "1er décembre 2026, 08:00", "1. Dezember 2026, 08:00"
DATE = re.compile(r"(\d{1,2})(?:er|st|nd|rd|th|\.)?\s+([a-z]{3,9})\.?\s+(\d{4})(?:\s*,?\s*(?:a|um|à)?\s*(\d{1,2})[:h](\d{2})\s*(am|pm)?)?")
# The words before a date that say "from then on" (a date after "until" or "before" is when it closes).
FROM_WORDS = re.compile(r"\b(after|from|des le|des|a partir|apres|posterieure|ab|nach|seit)\s*(le|du|dem|the)?\s*$")


@dataclass
class Announcement:
    """What Moodle says will come (a "not available until" note), read from a course page."""

    key: str            # the activity or the section ("resource:108", "section:9")
    what: str           # its name
    day: str            # YYYY-MM-DD
    time: str = ""      # HH:MM when known


@dataclass
class Due:
    """A required update now."""

    id: int
    subject_id: int
    subject: str
    color: int
    channel: str        # cyberlearn or site
    what: str
    day: str
    time: str


def from_dates(text: str, today: date) -> list[tuple[str, str]]:
    """The "from then on" dates of a Moodle restriction note, from today on: [(YYYY-MM-DD, HH:MM)]."""
    plain = " ".join(bare(text).split())
    found = []
    for match in DATE.finditer(plain):
        month = MONTHS.get(match.group(2))
        if month is None or not FROM_WORDS.search(plain[max(0, match.start() - 30):match.start()]):
            continue
        try:
            day = date(int(match.group(3)), month, int(match.group(1)))
        except ValueError:
            continue
        time = ""
        if match.group(4):
            hour, minute = int(match.group(4)), int(match.group(5))
            if match.group(6) == "pm" and hour < 12:
                hour += 12
            elif match.group(6) == "am" and hour == 12:
                hour = 0
            time = f"{hour:02d}:{minute:02d}" if hour < 24 and minute < 60 else ""
        if day >= today:
            found.append((day.isoformat(), time))
    return found


# ----- saving -----

def save_ai(conn: sqlite3.Connection, file_id: int, items: list) -> None:
    """The AI's announced dates of one file (analysis.Announced). A date found again keeps its row
    (and whether it was done); the ones the file does not say any more are deleted. The caller commits."""
    stamp = datetime.now().isoformat(timespec="seconds")
    row = conn.execute("SELECT subject_id FROM files WHERE id = ?", (file_id,)).fetchone()
    if row is None:
        return
    old = {(found["day"], bare(found["what"])): found["id"] for found in conn.execute(
        "SELECT id, day, what FROM announced_dates WHERE file_id = ?", (file_id,))}
    for item in items:
        key = (item.date, bare(item.what_fr))
        if key in old:
            old.pop(key)
            continue
        conn.execute("INSERT INTO announced_dates (subject_id, file_id, day, what, quote, first_seen)"
                     " VALUES (?, ?, ?, ?, ?, ?)",
                     (row["subject_id"], file_id, item.date, item.what_fr, item.source_quote or None, stamp))
    conn.executemany("DELETE FROM announced_dates WHERE id = ?", [(number,) for number in old.values()])


def save_cyberlearn(conn: sqlite3.Connection, subject_id: int, course_id: int, found: list[Announcement],
                    now: datetime) -> None:
    """The "available from" notes of one course page, read by a download (their keys start with
    "<course id>/"). A coming date whose note is gone (the teacher changed it, or the material is out
    early) is deleted; a past one stays."""
    stamp, today = now.isoformat(timespec="seconds"), now.date().isoformat()
    with conn:
        known = {row["item_key"]: row for row in conn.execute(
            "SELECT id, item_key, day, time FROM announced_dates WHERE subject_id = ? AND item_key LIKE ?",
            (subject_id, f"{course_id}/%"))}
        seen = set()
        for item in found:
            seen.add(item.key)
            row = known.get(item.key)
            if row is None:
                conn.execute("INSERT INTO announced_dates (subject_id, item_key, day, time, what, first_seen)"
                             " VALUES (?, ?, ?, ?, ?, ?)", (subject_id, item.key, item.day, item.time or None,
                                                             item.what, stamp))
            elif (row["day"], row["time"] or "") != (item.day, item.time):
                conn.execute("UPDATE announced_dates SET day = ?, time = ?, what = ?, done_at = NULL WHERE id = ?",
                             (item.day, item.time or None, item.what, row["id"]))
        conn.executemany("DELETE FROM announced_dates WHERE id = ?",
                         [(row["id"],) for key, row in known.items() if key not in seen and row["day"] > today])


# ----- what is due -----

def channel(conn: sqlite3.Connection, subject_id: int, rel_path: str | None, from_cyberlearn: bool) -> str:
    """How a subject's announced date is updated: "cyberlearn", "site", or "" (no way: a folder)."""
    if from_cyberlearn or (rel_path and "/Cyberlearn/" in rel_path):
        return "cyberlearn"
    if rel_path and "/Site web/" in rel_path:
        return "site"
    linked = conn.execute("SELECT 1 FROM calendar_courses WHERE subject_id = ? AND confirmed = 1"
                          " AND moodle_id IS NOT NULL", (subject_id,)).fetchone()
    if linked:
        return "cyberlearn"
    website = conn.execute("SELECT start_url FROM subjects WHERE id = ?", (subject_id,)).fetchone()
    return "site" if website is not None and website["start_url"] else ""


def due(conn: sqlite3.Connection, now: datetime) -> list[Due]:
    """The required updates of now: announced before their day, whose moment has come (at most
    DUE_DAYS ago), and not done yet."""
    today = now.date()
    rows = conn.execute(
        """SELECT announced_dates.*, subjects.name AS subject, subjects.color AS color, files.rel_path AS rel_path
           FROM announced_dates JOIN subjects ON subjects.id = announced_dates.subject_id
           LEFT JOIN files ON files.id = announced_dates.file_id
           WHERE announced_dates.done_at IS NULL AND subjects.active = 1 AND announced_dates.day <= ?
             AND announced_dates.day >= ? AND announced_dates.day >= substr(announced_dates.first_seen, 1, 10)
           ORDER BY announced_dates.day, announced_dates.time, announced_dates.id""",
        (today.isoformat(), (today - timedelta(days=DUE_DAYS)).isoformat())).fetchall()
    found = []
    for row in rows:
        if row["day"] == today.isoformat() and row["time"] and row["time"] > now.strftime("%H:%M"):
            continue
        way = channel(conn, row["subject_id"], row["rel_path"], row["item_key"] is not None)
        if way:
            found.append(Due(row["id"], row["subject_id"], row["subject"], row["color"] or 0, way, row["what"],
                             row["day"], row["time"] or ""))
    return found


def mark_done(conn: sqlite3.Connection, subject_id: int, way: str, now: datetime) -> None:
    """The update was made (a download from Cyberlearn, or a check of the website): the dates of
    this subject whose moment came are done."""
    ids = [item.id for item in due(conn, now) if item.subject_id == subject_id and item.channel == way]
    if ids:
        with conn:
            conn.executemany("UPDATE announced_dates SET done_at = ? WHERE id = ?",
                             [(now.isoformat(timespec="seconds"), number) for number in ids])


def site_due(conn: sqlite3.Connection, now: datetime) -> set[int]:
    """The subjects whose website must be checked now (an announced date of today, not done)."""
    return {item.subject_id for item in due(conn, now) if item.channel == "site"}
