"""
The delete buttons (asked on 2026-11-18): a subject (its whole folder) or one file goes to Windows'
Recycle Bin, after "are you sure?". What the app knows about it (your progress, the analysis, the
dates, the marks) is only hidden: when it comes back, everything is as it was. A file downloaded from a
website or from Cyberlearn is not downloaded again while it is deleted. "Deleted (N)" on the Files page
lists what you deleted with the app, to restore it. No window here.
"""
import logging
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)


def move_to_trash(path: Path) -> str | None:
    """Move a file or a folder to the Recycle Bin. Returns where it is there ("" when Windows did not
    say), or None when it could not be moved (open in another program). The tests replace this
    function: no test may use the real Recycle Bin."""
    from PySide6.QtCore import QFile

    handle = QFile(str(path))
    if not handle.moveToTrash():
        return None
    return trash_place(handle.fileName(), path)


def trash_place(name: str, path: Path) -> str:
    """P6: what Qt says about the place in the Recycle Bin: "" when it gives none, because `Path("")` is "." (the
    working folder: the project), which a restore would then move."""
    return name if name and Path(name) != path else ""


def from_the_bin(source: Path) -> bool:
    """P6: only an item of the Recycle Bin is ever moved back: a full path with the name Windows gives it ("$R…")."""
    return source.is_absolute() and source.name.startswith("$R")


def put_back(inside: str, target: Path) -> bool:
    """Move an item back from the Recycle Bin to its place, and remove Windows' note about it
    (the "$I…" file beside the "$R…" item), as Windows' own "Restore" does."""
    source = Path(inside) if inside else None
    if source is None or not from_the_bin(source) or not source.exists() or target.exists():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(target))
    if source.name.startswith("$R"):
        try:
            source.with_name("$I" + source.name[2:]).unlink(missing_ok=True)
        except OSError:
            logger.info("The Recycle Bin's note of %s stays", source.name)
    return True


def _inner(rel_path: str) -> str:
    """'Analyse/Site web/a.pdf' -> 'Site web/a.pdf': the path inside the subject folder."""
    return rel_path.split("/", 1)[1] if "/" in rel_path else rel_path


def delete_file(conn: sqlite3.Connection, etudes: Path, file_id: int, now: datetime) -> bool:
    """One file to the Recycle Bin. Its rows stay (hidden); a downloaded one is not downloaded again."""
    row = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    if row is None:
        return False
    path = etudes / row["rel_path"]
    inside = ""
    if path.exists():
        inside = move_to_trash(path)
        if inside is None:
            return False
    stamp, inner = now.isoformat(timespec="seconds"), _inner(row["rel_path"])
    with conn:
        conn.execute("UPDATE files SET deleted_at = ?, trash_path = ?, event = 'missing', event_at = ? WHERE id = ?",
                     (stamp, inside or None, stamp, file_id))
        conn.execute("UPDATE web_pages SET status = 'deleted' WHERE subject_id = ? AND rel_path = ? AND status = 'ok'",
                     (row["subject_id"], inner))
        conn.execute("UPDATE cyberlearn_files SET status = 'deleted' WHERE subject_id = ? AND rel_path = ?",
                     (row["subject_id"], inner))
    logger.info("File %s deleted (to the Recycle Bin)", file_id)
    return True


def delete_subject(conn: sqlite3.Connection, etudes: Path, subject_id: int, now: datetime) -> bool:
    """A subject's whole folder to the Recycle Bin. The subject is hidden at once; its data stays."""
    row = conn.execute("SELECT * FROM subjects WHERE id = ?", (subject_id,)).fetchone()
    if row is None:
        return False
    folder = etudes / row["name"]
    inside = ""
    if folder.exists():
        inside = move_to_trash(folder)
        if inside is None:
            return False
    with conn:
        conn.execute("UPDATE subjects SET deleted_at = ?, trash_path = ?, active = 0 WHERE id = ?",
                     (now.isoformat(timespec="seconds"), inside or None, subject_id))
    logger.info("Subject %s deleted (to the Recycle Bin)", subject_id)
    return True


@dataclass
class Deleted:
    """Something you deleted with the app."""

    kind: str          # "subject" or "file"
    id: int
    name: str          # the subject's name, or the file's path inside its subject
    subject: str
    deleted_at: str


def _downloadable_file(conn: sqlite3.Connection, subject_id: int, inner: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM web_pages WHERE subject_id = ? AND rel_path = ? AND status = 'deleted'"
        " UNION SELECT 1 FROM cyberlearn_files WHERE subject_id = ? AND rel_path = ? AND status = 'deleted'"
        " UNION SELECT 1 FROM external_files WHERE subject_id = ? AND rel_path = ?",
        (subject_id, inner, subject_id, inner, subject_id, inner)).fetchone())


def _downloadable_subject(conn: sqlite3.Connection, row) -> bool:
    linked = conn.execute("SELECT 1 FROM calendar_courses WHERE subject_id = ? AND confirmed = 1"
                          " AND moodle_id IS NOT NULL", (row["id"],)).fetchone()
    return bool(row["start_url"] or linked)


def deleted(conn: sqlite3.Connection) -> list[Deleted]:
    """What you deleted with the app and did not restore, the newest first."""
    found = [Deleted("subject", row["id"], row["name"], row["name"], row["deleted_at"])
             for row in conn.execute("SELECT * FROM subjects WHERE deleted_at IS NOT NULL")]
    for row in conn.execute("SELECT files.*, subjects.name AS subject FROM files"
                            " JOIN subjects ON subjects.id = files.subject_id WHERE files.deleted_at IS NOT NULL"):
        found.append(Deleted("file", row["id"], _inner(row["rel_path"]), row["subject"], row["deleted_at"]))
    return sorted(found, key=lambda item: item.deleted_at, reverse=True)


def count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT (SELECT COUNT(*) FROM subjects WHERE deleted_at IS NOT NULL)"
                        " + (SELECT COUNT(*) FROM files WHERE deleted_at IS NOT NULL)").fetchone()[0]


def _undelete_file(conn: sqlite3.Connection, row) -> None:
    inner = _inner(row["rel_path"])
    conn.execute("UPDATE files SET deleted_at = NULL, trash_path = NULL WHERE id = ?", (row["id"],))
    conn.execute("UPDATE web_pages SET status = 'ok' WHERE subject_id = ? AND rel_path = ? AND status = 'deleted'",
                 (row["subject_id"], inner))
    conn.execute("UPDATE cyberlearn_files SET status = 'ok' WHERE subject_id = ? AND rel_path = ? AND status = 'deleted'",
                 (row["subject_id"], inner))


def restore_file(conn: sqlite3.Connection, etudes: Path, file_id: int) -> str:
    """"restored" (back from the Recycle Bin), "download" (no copy left there, but the next update
    downloads it again), or "gone" (it cannot come back: it leaves the list)."""
    row = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    if row is None:
        return "gone"
    target = etudes / row["rel_path"]
    inner = _inner(row["rel_path"])
    if put_back(row["trash_path"] or "", target) or target.exists():
        outcome = "restored"
    elif _downloadable_file(conn, row["subject_id"], inner):
        outcome = "download"
    else:
        outcome = "gone"
    with conn:
        _undelete_file(conn, row)
        if outcome == "download":
            # A file of another site: its Download button comes back (Files on other sites).
            conn.execute("UPDATE external_files SET status = 'listed', rel_path = NULL, update_available = 0"
                         " WHERE subject_id = ? AND rel_path = ?", (row["subject_id"], inner))
    return outcome


def restore_subject(conn: sqlite3.Connection, etudes: Path, subject_id: int) -> str:
    """"restored" (its folder back from the Recycle Bin), "download" (no copy left there, but it has a
    website or a Cyberlearn course: an empty folder brings it back and the next update fills it), or
    "gone"."""
    row = conn.execute("SELECT * FROM subjects WHERE id = ?", (subject_id,)).fetchone()
    if row is None:
        return "gone"
    folder = etudes / row["name"]
    if put_back(row["trash_path"] or "", folder) or folder.exists():
        outcome = "restored"
    elif _downloadable_subject(conn, row):
        folder.mkdir(parents=True, exist_ok=True)
        outcome = "download"
    else:
        outcome = "gone"
    with conn:
        conn.execute("UPDATE subjects SET deleted_at = NULL, trash_path = NULL, active = ? WHERE id = ?",
                     (int(outcome != "gone"), subject_id))
    return outcome


def forget_restored(conn: sqlite3.Connection, etudes: Path) -> None:
    """You put something back yourself (Windows' Recycle Bin → Restore): it is not "deleted" any more.
    Called by each search for files (the caller commits)."""
    for row in conn.execute("SELECT * FROM subjects WHERE deleted_at IS NOT NULL").fetchall():
        if (etudes / row["name"]).is_dir():
            conn.execute("UPDATE subjects SET deleted_at = NULL, trash_path = NULL WHERE id = ?", (row["id"],))
    for row in conn.execute("SELECT * FROM files WHERE deleted_at IS NOT NULL").fetchall():
        if (etudes / row["rel_path"]).is_file():
            _undelete_file(conn, row)
