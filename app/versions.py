"""
K22 (the sixth round): a website that renames its files. On 2026-11-20 TeleInfo's site published all its files
again under new names, a random ending instead of the old one ("semaine-4-a0d7a061.pdf" became
"semaine-4_Rb0UahkZSv.pdf"), and the app took them for 42 new files. Now a file of a course website whose name,
without its random ending, is the name of a file of the same folder that the site took away, is a new version
of that file: the old file's row takes the new file (and keeps its progress, its names, "studied before", and its
analysis when the text is nearly the same: no AI call), the new row goes, and the old copy goes to the Recycle
Bin (the user's choice, 2026-11-21). A new copy that holds something of yours (read, ticked, practised, named,
in an exam's scope) is left as it is. Runs after each search for files (main.py); no window here.
"""
import logging
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path, PurePosixPath

import pymupdf

from app import deleting, display_name, extract

logger = logging.getLogger(__name__)

SAMPLE_PAGES = 5      # a PDF is compared on its first pages (reading a big one whole takes seconds)
SAME_TEXT = 0.9       # this share of the lines alike...
SAME_LENGTH = 0.03    # ...and the whole text's length within 3 %: the same lesson, its analysis stays

# Rows that only you make: a new copy with one of them is not joined by itself.
YOURS = (
    "SELECT 1 FROM reading WHERE file_id = :id",
    "SELECT 1 FROM own_activities WHERE file_id = :id",
    "SELECT 1 FROM own_deadlines WHERE file_id = :id",
    "SELECT 1 FROM exam_scope WHERE file_id = :id",
    "SELECT 1 FROM notes WHERE file_id = :id",
    "SELECT 1 FROM goal_checks WHERE file_id = :id",
    "SELECT 1 FROM pending_products WHERE file_id = :id",
    "SELECT 1 FROM product_queue WHERE file_id = :id",
    "SELECT 1 FROM plan_hidden WHERE file_id = :id",
    "SELECT 1 FROM cards WHERE file_id = :id OR section_id IN (SELECT id FROM sections WHERE file_id = :id)",
    "SELECT 1 FROM study_log WHERE section_id IN (SELECT id FROM sections WHERE file_id = :id)",
    "SELECT 1 FROM deadlines WHERE file_id = :id AND done = 1",
    "SELECT 1 FROM activities WHERE file_id = :id AND done = 1",
    "SELECT 1 FROM files WHERE id = :id AND (manual_name IS NOT NULL OR studied_before IS NOT NULL)",
)


def renamed_pairs(conn: sqlite3.Connection) -> list[tuple[sqlite3.Row, sqlite3.Row]]:
    """(old, new): files of one website folder with the same name without random ending (and the same type);
    the site took the old one's address away, the new one's is there, and the new one came later."""
    rows = conn.execute(
        """
        SELECT files.id, files.subject_id, files.rel_path, files.first_seen, files.event, files.sha256,
               files.text_chars, files.analysis, files.analysis_hash, web_pages.status AS web_status,
               web_pages.id AS web_id
        FROM files
        JOIN subjects ON subjects.id = files.subject_id
        JOIN web_pages ON web_pages.subject_id = files.subject_id
                      AND subjects.name || '/' || web_pages.rel_path = files.rel_path
        WHERE files.deleted_at IS NULL
        """).fetchall()
    shapes = display_name.random_shapes(row["rel_path"] for row in rows)
    groups: dict[tuple, dict[str, list]] = {}
    for row in rows:
        path = PurePosixPath(row["rel_path"])
        base = display_name.without_random_ending(path.stem, shapes.get(str(path.parent), set()))
        key = (row["subject_id"], str(path.parent), base.lower(), path.suffix.lower())
        group = groups.setdefault(key, {"removed": [], "there": []})
        group["removed" if row["web_status"] == "removed" else "there"].append(row)
    pairs = []
    for group in groups.values():
        there = [row for row in group["there"] if row["event"] != "missing"]
        if not group["removed"] or not there:
            continue
        new = max(there, key=lambda row: row["first_seen"])
        older = [row for row in group["removed"] if row["first_seen"] < new["first_seen"]]
        if older:
            pairs.append((max(older, key=lambda row: row["first_seen"]), new))
    return pairs


def join_renamed(conn: sqlite3.Connection, etudes: Path, now: datetime, trash=None) -> list[tuple[str, str]]:
    """Join every renamed file to its old one (see the top). Returns (old path, new path) of each pair joined.
    `trash`: deleting.move_to_trash (the tests give their own: no test uses the real Recycle Bin)."""
    trash = trash or deleting.move_to_trash
    joined = []
    for old, new in renamed_pairs(conn):
        if any(conn.execute(query, {"id": new["id"]}).fetchone() for query in YOURS):
            logger.info("K22: %s looks like a new version of %s but holds something of yours: left apart",
                        new["rel_path"], old["rel_path"])
            continue
        old_file = etudes / old["rel_path"]
        same = new["sha256"] == old["sha256"] or nearly_same(old_file, etudes / new["rel_path"], old["text_chars"],
                                                             new["text_chars"])
        inside = None
        if old_file.exists():
            inside = trash(old_file)
            if inside is None:
                logger.warning("K22: %s could not go to the Recycle Bin (open?): joined later", old["rel_path"])
                continue
        try:
            _join(conn, old, new, same, now)
        except Exception:
            if inside is not None:
                deleting.put_back(inside, old_file)
            raise
        joined.append((old["rel_path"], new["rel_path"]))
        logger.info("K22: %s is a new version of %s (%s)", new["rel_path"], old["rel_path"],
                    "its analysis stays" if same else "to analyze again")
    return joined


def nearly_same(old_file: Path, new_file: Path, old_chars: int | None, new_chars: int | None) -> bool:
    """The same lesson: the whole texts about as long, and their first pages alike line by line."""
    if not old_file.exists() or not new_file.exists():
        return False
    if old_chars and new_chars and abs(old_chars - new_chars) > SAME_LENGTH * max(old_chars, new_chars):
        return False
    try:
        old_text, new_text = _sample(old_file), _sample(new_file)
    except Exception as error:
        logger.info("K22: %s and %s could not be compared: %s", old_file.name, new_file.name, error)
        return False
    if not old_text.strip() or not new_text.strip():
        return False
    return alike(old_text, new_text) >= SAME_TEXT


def alike(first: str, second: str) -> float:
    """How much of the two texts' lines they share (0 to 1)."""
    lines_of = lambda text: Counter(" ".join(line.split()) for line in text.splitlines() if line.strip())  # noqa: E731
    a, b = lines_of(first), lines_of(second)
    total = sum(a.values()) + sum(b.values())
    return 2 * sum((a & b).values()) / total if total else 1.0


def _sample(path: Path) -> str:
    if path.suffix.lower() == ".pdf":
        with pymupdf.open(path) as document:
            return "\n".join(document[number].get_text() for number in range(min(SAMPLE_PAGES, document.page_count)))
    return extract.extract(path).text


def _join(conn: sqlite3.Connection, old, new, same: bool, now: datetime) -> None:
    """The old row takes the new file; the new row (and what its analysis made) goes; the old address too."""
    full = conn.execute("SELECT * FROM files WHERE id = ?", (new["id"],)).fetchone()
    event = "moved" if full["sha256"] == old["sha256"] else "changed"
    with conn:
        _forget(conn, new["id"])
        conn.execute("DELETE FROM web_pages WHERE id = ?", (old["web_id"],))
        conn.execute(
            "UPDATE files SET rel_path = ?, size = ?, mtime_ns = ?, sha256 = ?, event = ?, event_at = ?,"
            " text_chars = ?, text_scanned = ?, text_hash = ?, auto_name_hash = NULL WHERE id = ?",
            (full["rel_path"], full["size"], full["mtime_ns"], full["sha256"], event,
             now.isoformat(timespec="seconds"), full["text_chars"], full["text_scanned"], full["text_hash"],
             old["id"]))
        if same and old["analysis"] is not None:
            # The kept answer counts for the new fingerprint too, like any answer.
            conn.execute("INSERT OR IGNORE INTO analyses (sha256, provider, model, result, created_at)"
                         " SELECT ?, provider, model, result, created_at FROM analyses WHERE sha256 = ?",
                         (full["sha256"], old["analysis_hash"]))
            conn.execute("UPDATE files SET analysis_hash = sha256,"
                         " analysis_note = CASE WHEN analysis = 'done' THEN 'kept' ELSE analysis_note END"
                         " WHERE id = ?", (old["id"],))


def _forget(conn: sqlite3.Connection, file_id: int) -> None:
    """A new copy's rows: only what its own analysis made (YOURS was checked), then the copy itself."""
    sections = "SELECT id FROM sections WHERE file_id = ?"
    for table in ("explanations", "section_summaries"):
        conn.execute(f"DELETE FROM {table} WHERE section_id IN ({sections})", (file_id,))
    for table in ("sections", "activities", "deadlines", "announced_dates", "grading_rules"):
        conn.execute(f"DELETE FROM {table} WHERE file_id = ?", (file_id,))
    conn.execute("DELETE FROM files WHERE id = ?", (file_id,))
