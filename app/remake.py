"""
R8 (round 3, PLAN.md point 30): every study product, or every analysis, made again in place with the AI, model and
effort chosen in Settings ("Websites and AI"): each new result takes the old one's place when it is ready. This file
decides what is made again, how long it takes at the daily limit, and makes the copy of the database first; no
window and no AI (the window: app/ui/remake_dialog.py).
"""
import math
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from app import study, study_store

WHAT = ("products", "analyses", "both")   # both: the analyses first, then each lecture's products after its analysis


@dataclass
class Chosen:
    """What is made again, and what is left out (made by the same AI and model, or waiting in the queue already)."""

    files: list = field(default_factory=list)      # analysis_store.file_rows() rows: one file of each content
    products: list = field(default_factory=list)   # (study_store.documents() row, its products)
    same_files: int = 0
    same_products: int = 0
    waiting_files: int = 0
    waiting_products: int = 0


def same_maker(saved_ai: str, saved_model: str, ai: str, model: str) -> bool:
    """Whether a result was made by this AI and this model (the setting "opus" is Claude's "claude-opus-5-5"; with
    no model chosen, its tool's choice: by the AI alone). The effort is not saved with a result."""
    return saved_ai == ai and (not model or model.lower() in (saved_model or "").lower())


def subjects(conn: sqlite3.Connection) -> list[str]:
    return [row["name"] for row in conn.execute("SELECT name FROM subjects WHERE active = 1 AND deleted_at IS NULL"
                                                " ORDER BY name COLLATE NOCASE")]


def _present(conn: sqlite3.Connection) -> set[int]:
    """The files of the active subjects that are on this PC (not missing, not deleted with the app)."""
    return {row[0] for row in conn.execute(
        "SELECT files.id FROM files JOIN subjects ON subjects.id = files.subject_id WHERE files.event != 'missing'"
        " AND files.deleted_at IS NULL AND subjects.active = 1 AND subjects.deleted_at IS NULL")}


def files_again(conn: sqlite3.Connection, rows: list, state, subject: str, ai: str, model: str,
                leave_out: bool) -> tuple[list, int, int]:
    """The analyzed files to analyze again, one of each content (its copies take its answer); how many are left out
    (analyzed by the same AI and model) and how many wait in the queue already. `rows`: analysis_store.file_rows();
    `state(row)`: the analysis controller's (a file being sent now is "running")."""
    present = _present(conn)
    models = {row["sha256"]: row["model"] or "" for row in conn.execute("SELECT sha256, model FROM analyses")}
    chosen, seen, same, waiting = [], set(), 0, 0
    for row in rows:
        if row["id"] not in present or (subject and row["subject"] != subject):
            continue
        now = state(row)
        if now in ("queued", "running"):
            waiting += 1
        elif now == "done" and leave_out and same_maker(row["analysis_provider"] or "", models.get(row["sha256"], ""),
                                                         ai, model):
            same += 1
        elif now == "done" and row["sha256"] not in seen:
            seen.add(row["sha256"])
            chosen.append(row)
    return chosen, same, waiting


def products_again(conn: sqlite3.Connection, subject: str, provider_name: str, ai: str, model: str, leave_out: bool,
                   waiting: dict[str, set[str]]) -> tuple[list, int, int]:
    """Each lecture's products to make again (the ones it has: a missing one is "All products"' work); how many
    products are left out (made by the same AI and model) and how many wait already (`waiting`: {the lecture's
    fingerprint: its products in the queue, being made, or kept for later})."""
    present = _present(conn)
    chosen, same, waiting_count = [], 0, 0
    for name in subjects(conn):
        if subject and name != subject:
            continue
        for row in study_store.documents(conn, name):
            if row["id"] not in present or row["document_type"] != "cours" or not row["section_count"]:
                continue
            pack = study_store.pack_for(conn, row["sha256"], provider_name)
            parts = [part for part in study.PARTS if study.has(pack, part)]
            if not parts:
                continue
            makers, left = study_store.pack_makers(conn, row["sha256"]), []
            for part in parts:
                if part in waiting.get(row["sha256"], set()):
                    waiting_count += 1
                elif leave_out and same_maker(*makers.get(part, ("", "")), ai, model):
                    same += 1
                else:
                    left.append(part)
            if left:
                chosen.append((row, left))
    return chosen, same, waiting_count


def days_for(calls: int, left_today: int, per_day: int) -> int:
    """About how many days `calls` take at `per_day` calls a day, with `left_today` of them still free today."""
    if calls <= 0:
        return 0
    if calls <= left_today:
        return 1
    return (1 if left_today > 0 else 0) + math.ceil((calls - left_today) / max(1, per_day))


def copy_database(conn: sqlite3.Connection, folder: Path, now: datetime) -> Path:
    """The user's answer: a copy of the database before anything is made again, beside the daily copies, kept until
    you delete it (their cleaning takes only "study-<day>.db"). First a ".part" file, renamed when it is whole."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"study.before-again-{now:%Y-%m-%d-%H%M%S}.db"
    part = target.with_name(target.name + ".part")
    part.unlink(missing_ok=True)
    if conn.in_transaction:
        conn.commit()   # what the next "with conn:" would save anyway: a copy cannot be made during a change
    try:
        # SQLite's own copy of the database as it is (it waits for another program at most the connection's
        # timeout, where Connection.backup() would wait for ever).
        conn.execute("VACUUM INTO ?", (str(part),))
        part.replace(target)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return target
