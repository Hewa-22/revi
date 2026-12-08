"""
M4 (the eighth round): the quick search. One or more words ("thevenin", "rendu tp 4") find subjects, lectures,
their sections (titles and keywords), dates and activities, in French or in their translation, and your notes (M5),
without accents and without the case mattering. On this PC only: no internet, no AI. No window here (app/ui/search_box.py).
"""
import json
import sqlite3
import unicodedata
from dataclasses import dataclass

from app import dates_store, db, study_store

LIMIT = 40
KIND_ORDER = ("subject", "lecture", "section", "date", "activity", "note")
NOTE_TITLE = 80   # a note is shown by the beginning of its first line


@dataclass
class Hit:
    kind: str            # one of KIND_ORDER
    title: str
    where: str           # its place: "TeleInfo · Cours 7"
    subject_id: int = 0
    file_id: int = 0     # a lecture, a section's lecture, an activity's sheet
    section_id: int = 0
    subject: str = ""


def plain(text: str) -> str:
    """Lower case, without accents: "Thévenin" -> "thevenin"."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(char for char in decomposed if not unicodedata.combining(char)).lower()


def _keywords(value) -> str:
    try:
        words = json.loads(value) if value else []
    except ValueError:
        return str(value)
    return " ".join(str(word) for word in words) if isinstance(words, list) else str(words)


def candidates(conn: sqlite3.Connection) -> list[tuple[str, Hit]]:
    """Everything that can be found, with the plain text it is found by."""
    found: list[tuple[str, Hit]] = []
    for subject in conn.execute("SELECT id, name FROM subjects WHERE active = 1 AND deleted_at IS NULL"):
        found.append((plain(subject["name"]), Hit("subject", subject["name"], "", subject["id"],
                                                  subject=subject["name"])))
    names = {}
    for row in conn.execute(
            "SELECT files.id, files.rel_path, files.ai_name_translated, files.subject_id, subjects.name AS subject,"
            f" {db.FILE_NAME} AS display_name"
            " FROM files JOIN subjects ON subjects.id = files.subject_id"
            " WHERE files.event != 'missing' AND files.deleted_at IS NULL"):
        name = row["display_name"] or row["rel_path"].rsplit("/", 1)[-1]
        names[row["id"]] = (name, row["subject"], row["subject_id"])
        found.append((plain(f"{name} {row['ai_name_translated'] or ''}"),
                      Hit("lecture", name, row["subject"], row["subject_id"], row["id"], subject=row["subject"])))
    for row in conn.execute("SELECT id, file_id, title_fr, title_translated, keywords_en, keywords_fr FROM sections"
                            " WHERE status = 'ok'"):
        if row["file_id"] not in names:
            continue
        name, subject, subject_id = names[row["file_id"]]
        text = " ".join([row["title_fr"] or "", row["title_translated"] or "", _keywords(row["keywords_fr"]),
                         _keywords(row["keywords_en"])])
        found.append((plain(text), Hit("section", row["title_fr"] or "", f"{subject} · {name}", subject_id,
                                       row["file_id"], row["id"], subject)))
    for row in conn.execute("SELECT notes.file_id, notes.section_id, notes.text, sections.title_fr FROM notes"
                            " LEFT JOIN sections ON sections.id = notes.section_id"):
        if row["file_id"] not in names:
            continue
        name, subject, subject_id = names[row["file_id"]]
        first = row["text"].strip().splitlines()[0] if row["text"].strip() else ""
        title = first if len(first) <= NOTE_TITLE else first[:NOTE_TITLE - 1] + "…"
        where = " · ".join(part for part in (subject, name, row["title_fr"]) if part)
        found.append((plain(row["text"]), Hit("note", title, where, subject_id, row["file_id"], row["section_id"],
                                              subject)))
    for item in dates_store.deadline_items(conn):
        found.append((plain(f"{item.title} {item.translated}"),
                      Hit("date", item.title, f"{item.subject} · {item.due_date}", item.subject_id,
                          subject=item.subject)))
    for item in dates_store.activity_items(conn):
        sheet = item.statement or (item.sources[0] if item.sources else None)
        found.append((plain(f"{item.title} {item.translated} {item.todo}"),
                      Hit("activity", item.title, f"{item.subject} · {item.due_date}" if item.due_date else item.subject,
                          item.subject_id, sheet.file_id if sheet is not None else 0, subject=item.subject)))
    return found


def find(conn: sqlite3.Connection, text: str) -> list[Hit]:
    """What `text` finds: every word in it must be there. A title that starts with it comes first, then by kind
    (subjects, lectures, sections, dates, activities)."""
    words = plain(text).split()
    if not words or len("".join(words)) < 2:
        return []
    hits = [(hit, haystack) for haystack, hit in candidates(conn) if all(word in haystack for word in words)]
    first = plain(text).strip()
    hits.sort(key=lambda pair: (not plain(pair[0].title).startswith(first), KIND_ORDER.index(pair[0].kind),
                                study_store.natural_key(pair[0].title)))
    return [hit for hit, _haystack in hits[:LIMIT]]
