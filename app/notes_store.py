"""
M5 (the eighth round): your own notes, on a whole document (section 0) or on one of its sections. Kept on this PC
only: nothing that builds a request to the AI reads this table. No window here (app/ui/note_box.py).
"""
import sqlite3
from datetime import datetime

DOCUMENT = 0   # the section id of a note on the whole document


def note(conn: sqlite3.Connection, file_id: int, section_id: int = DOCUMENT) -> str:
    row = conn.execute("SELECT text FROM notes WHERE file_id = ? AND section_id = ?", (file_id, section_id)).fetchone()
    return row["text"] if row else ""


def notes_of(conn: sqlite3.Connection, file_id: int) -> dict[int, str]:
    """A document's notes: section id (0: the whole document) -> text."""
    return {row["section_id"]: row["text"]
            for row in conn.execute("SELECT section_id, text FROM notes WHERE file_id = ?", (file_id,))}


def left_notes(conn: sqlite3.Connection, file_id: int) -> list[tuple[int, str]]:
    """P36: the notes on parts that left the document (a new version renamed or removed them): (the section id, its
    old title). They are kept, and shown under "My notes" with that title."""
    return [(row["section_id"], row["title"] or "") for row in conn.execute(
        "SELECT notes.section_id, sections.title_fr AS title FROM notes LEFT JOIN sections ON sections.id = notes.section_id"
        " WHERE notes.file_id = ? AND notes.section_id != 0 AND (sections.id IS NULL OR sections.status != 'ok')"
        " ORDER BY sections.position, notes.section_id", (file_id,))]


def save(conn: sqlite3.Connection, file_id: int, section_id: int, text: str, now: datetime | None = None) -> None:
    """Keep this text as the note; an empty one is deleted."""
    with conn:
        if text.strip():
            conn.execute("INSERT INTO notes (file_id, section_id, text, updated_at) VALUES (?, ?, ?, ?)"
                         " ON CONFLICT (file_id, section_id) DO UPDATE SET text = excluded.text,"
                         " updated_at = excluded.updated_at",
                         (file_id, section_id, text, (now or datetime.now()).isoformat(timespec="seconds")))
        else:
            conn.execute("DELETE FROM notes WHERE file_id = ? AND section_id = ?", (file_id, section_id))
