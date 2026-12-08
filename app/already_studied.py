"""
Starting in the middle of the year (the fix round, F3; PLAN.md point 18): the documents of a subject
you had studied before the app. You tick them in "Where are you in your subjects?"
(app/ui/already_studied_dialog.py). A ticked document counts as studied: its sections are studied (also
the ones an analysis finds later, analysis_store), so it leaves the "keep up" plan and its practice
questions join the reviews; before an exam that covers it, the plan gives it a short review
(planner._revision_work). No window here.
"""
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime

from app import study_store

# The window shows by itself once for a subject that got this many documents in the last days.
ARRIVED_AT_ONCE = 5
ARRIVED_DAYS = 3
LISTED_GROUPS = ("lectures", "exercises", "waiting")   # not the old exams, not the information pages


@dataclass
class Document:
    id: int
    name: str
    group: str            # its week ("A03"), else its kind of group ("lectures", "exercises", "waiting")
    day: date | None      # its date: the website's or Cyberlearn's when known, else the file's on this PC
    in_app: bool          # all its sections were studied in the app
    before: bool          # ticked: studied before the app


def documents(conn: sqlite3.Connection, subject: str) -> list[Document]:
    """The subject's lectures, exercises and not yet analyzed files, in the subject page's order."""
    rows = study_store.documents(conn, subject)
    days = _server_days(conn, subject)
    found = []
    for group in study_store.page_groups(rows):
        for row in group.rows:
            if study_store.group_of(row) not in LISTED_GROUPS:
                continue
            studied, total = conn.execute(
                "SELECT COALESCE(SUM(studied_at IS NOT NULL), 0), COUNT(*) FROM sections WHERE file_id = ?"
                " AND status = 'ok'", (row["id"],)).fetchone()
            day = days.get(row["rel_path"]) or datetime.fromtimestamp(row["mtime_ns"] / 1e9).date()
            found.append(Document(row["id"], study_store.name_of(row), group.label or group.kind, day,
                                  bool(total) and studied == total and not row["studied_before"],
                                  bool(row["studied_before"])))
    return found


def _server_days(conn: sqlite3.Connection, subject: str) -> dict[str, date]:
    """The date a website or Cyberlearn gave each of its files ("Last-Modified"), by path in Etudes."""
    found = {}
    for table in ("web_pages", "cyberlearn_files"):
        for row in conn.execute(
                f"SELECT subjects.name || '/' || {table}.rel_path AS path, {table}.last_modified FROM {table}"
                f" JOIN subjects ON subjects.id = {table}.subject_id"
                f" WHERE subjects.name = ? AND {table}.last_modified IS NOT NULL AND {table}.rel_path IS NOT NULL",
                (subject,)):
            try:
                found[row["path"]] = parsedate_to_datetime(row["last_modified"]).date()
            except (TypeError, ValueError):
                continue
    return found


def save(conn: sqlite3.Connection, ticked: set[int], shown: list[int], now: datetime) -> None:
    """What you ticked among the documents shown. Unticking only takes back what was ticked here:
    the sections you studied in the app stay studied."""
    stamp = now.isoformat(timespec="seconds")
    with conn:
        for file_id in shown:
            before = conn.execute("SELECT studied_before FROM files WHERE id = ?", (file_id,)).fetchone()[0]
            if file_id in ticked and before is None:
                conn.execute("UPDATE files SET studied_before = ? WHERE id = ?", (stamp, file_id))
                conn.execute("UPDATE sections SET studied_at = ? WHERE file_id = ? AND studied_at IS NULL",
                             (stamp, file_id))
            elif file_id not in ticked and before is not None:
                conn.execute("UPDATE sections SET studied_at = NULL WHERE file_id = ? AND studied_at = ?",
                             (file_id, before))
                conn.execute("UPDATE files SET studied_before = NULL WHERE id = ?", (file_id,))


def mark_asked(conn: sqlite3.Connection, subjects: list[str], now: datetime) -> None:
    """The window was answered for these subjects: it does not show by itself for them again."""
    with conn:
        conn.executemany("UPDATE subjects SET placed_at = ? WHERE name = ? AND placed_at IS NULL",
                         [(now.isoformat(timespec="seconds"), name) for name in subjects])


def was_asked(conn: sqlite3.Connection, subject: str) -> bool:
    row = conn.execute("SELECT placed_at FROM subjects WHERE name = ?", (subject,)).fetchone()
    return row is not None and row["placed_at"] is not None


def subjects_to_ask(conn: sqlite3.Connection, today: date) -> list[str]:
    """The subjects never asked that got ARRIVED_AT_ONCE documents or more in the last ARRIVED_DAYS days:
    the first start, a new subject, a big download."""
    since = (today - timedelta(days=ARRIVED_DAYS - 1)).isoformat()
    return [row["name"] for row in conn.execute(
        """SELECT subjects.name FROM files JOIN subjects ON subjects.id = files.subject_id
           WHERE subjects.active = 1 AND subjects.deleted_at IS NULL AND subjects.placed_at IS NULL
             AND files.event != 'missing' AND files.deleted_at IS NULL AND files.first_seen >= ?
           GROUP BY subjects.id HAVING COUNT(*) >= ? ORDER BY subjects.name COLLATE NOCASE""",
        (since, ARRIVED_AT_ONCE))]
