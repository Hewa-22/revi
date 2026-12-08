"""
Remembers what Windows text recognition (OCR) read, in the database (table ocr_texts), by the
file's fingerprint: a scan is read only once, and a copy of it is never read again.
Only the window's thread uses this file (the OCR itself runs in a separate small program).
"""
import sqlite3
from datetime import datetime

from app import db
from app.ocr import OcrResult

# What files.text_scanned says (measured by analysis_store.measure).
HAS_TEXT = 0
NEEDS_OCR = 1      # a scan or a photo, not read yet
NEEDS_IMAGES = 2   # OCR found almost no text: the page images can be sent to the AI


def result_for(conn: sqlite3.Connection, sha256: str) -> sqlite3.Row | None:
    """What OCR read in the file with this fingerprint, or None if it was never read."""
    return conn.execute("SELECT * FROM ocr_texts WHERE sha256 = ?", (sha256,)).fetchone()


def texts_for(conn: sqlite3.Connection, hashes: list[str]) -> dict[str, str]:
    """The texts OCR read well, by fingerprint (for the files of an analysis job)."""
    if not hashes:
        return {}
    marks = ",".join("?" for _ in hashes)
    rows = conn.execute(f"SELECT sha256, text FROM ocr_texts WHERE status = 'ok' AND sha256 IN ({marks})", hashes)
    return {row["sha256"]: row["text"] for row in rows}


def save(conn: sqlite3.Connection, sha256: str, result: OcrResult) -> None:
    """Keep what OCR read. Its files are then measured again, this time with the text."""
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO ocr_texts (sha256, status, text, pages, language, note, read_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (sha256, result.status, result.text, result.pages, result.language or None, result.note or None,
             datetime.now().isoformat(timespec="seconds")),
        )
        conn.execute("UPDATE files SET text_hash = NULL WHERE sha256 = ?", (sha256,))


def waiting(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """The scans and photos waiting for OCR: measured as "needs OCR", never read for this content."""
    return conn.execute(
        f"""
        SELECT files.id, files.rel_path, files.sha256,
               {db.FILE_NAME} AS display_name
        FROM files LEFT JOIN ocr_texts ON ocr_texts.sha256 = files.sha256
        WHERE files.event != 'missing' AND files.text_hash = files.sha256 AND files.text_scanned = ?
          AND ocr_texts.sha256 IS NULL
        ORDER BY files.id
        """,
        (NEEDS_OCR,),
    ).fetchall()
