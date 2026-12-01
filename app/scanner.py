"""
Finds new, changed, moved and missing course files in the Etudes folder.
This file never calls Claude: it only compares your files with what the database remembers.

How it decides:
  - same size and same modification time as last time -> unchanged (no need to read the file)
  - otherwise we compute the fingerprint (SHA-256):
        same fingerprint  -> unchanged (only the date changed)
        other fingerprint -> changed
  - a file at a new place, with the fingerprint of a file that disappeared -> moved (or renamed)
  - a file the database does not know at all -> new
  - a file that disappeared and was not moved -> missing
  - P31: a subject folder that disappeared while a new folder holds all its files -> the subject was renamed
"""
import hashlib
import logging
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from app import deleting

logger = logging.getLogger(__name__)

# File types the app can read (Stage 2 reads their text).
SUPPORTED_EXTENSIONS = {
    ".pdf", ".docx", ".pptx",           # documents
    ".html", ".htm", ".mhtml", ".mht",  # saved web pages
    ".png", ".jpg", ".jpeg",            # photos and scans
}

# Files we skip completely: Office lock files (~$...), hidden files (.xxx),
# unfinished downloads, and small files that Windows creates by itself.
IGNORED_PREFIXES = ("~$", ".")
IGNORED_EXTENSIONS = {".tmp", ".crdownload", ".part", ".partial", ".download"}
IGNORED_NAMES = {"desktop.ini", "thumbs.db"}


@dataclass
class ScanResult:
    """What one scan found."""

    scanned_at: datetime
    # field(default_factory=list) gives every scan its own new, empty list.
    new: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    moved: list[tuple[str, str]] = field(default_factory=list)  # (old path, new path)
    missing: list[str] = field(default_factory=list)
    renamed: list[tuple[str, str]] = field(default_factory=list)  # K22: by their website (app/versions.py)
    renamed_subjects: list[tuple[str, str]] = field(default_factory=list)  # P31: (old folder, new folder)
    busy: list[str] = field(default_factory=list)  # being copied or locked
    unchanged: int = 0
    unsupported: int = 0       # files of other types
    outside_subjects: int = 0  # files directly in Etudes


def is_ignored(rel_path: Path) -> bool:
    """True for temporary or system files, and for anything inside a hidden folder."""
    if any(part.startswith(IGNORED_PREFIXES) for part in rel_path.parts):
        return True
    return rel_path.name.lower() in IGNORED_NAMES or rel_path.suffix.lower() in IGNORED_EXTENSIONS


def file_hash(path: Path) -> str:
    """The file's SHA-256 "fingerprint": the same content always gives the same text."""
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def hash_if_stable(path: Path) -> tuple[str, int, int] | None:
    """Return (fingerprint, size, modification time), or None if the file is busy:
    still being copied, or locked by another program. It will be checked at the next scan."""
    try:
        before = path.stat()
        digest = file_hash(path)
        after = path.stat()
    except OSError:
        return None
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        return None  # it changed while we were reading it
    return digest, after.st_size, after.st_mtime_ns


def sync_subjects(conn: sqlite3.Connection, etudes: Path, result: ScanResult | None = None) -> dict[str, int]:
    """Each folder directly inside Etudes is one subject. Returns {subject name: id}. P31: a renamed subject folder
    keeps its subject (renamed_folders())."""
    folders = {
        path.name
        for path in etudes.iterdir()
        if path.is_dir() and not path.name.startswith(IGNORED_PREFIXES)
    }
    for old, new, subject_id in renamed_folders(conn, etudes, folders):
        rename_subject(conn, etudes, subject_id, old, new)
        if result is not None:
            result.renamed_subjects.append((old, new))
    for name in folders:
        conn.execute("INSERT OR IGNORE INTO subjects (name) VALUES (?)", (name,))

    # A subject whose folder disappeared becomes inactive (its data is kept).
    for row in conn.execute("SELECT id, name FROM subjects").fetchall():
        conn.execute("UPDATE subjects SET active = ? WHERE id = ?", (int(row["name"] in folders), row["id"]))

    return {row["name"]: row["id"] for row in conn.execute("SELECT id, name FROM subjects WHERE active = 1")}


def renamed_folders(conn: sqlite3.Connection, etudes: Path, folders: set[str]) -> list[tuple[str, str, int]]:
    """P31: (old name, new name, subject id) of each subject whose folder disappeared while a new folder holds all
    its files, each at the same place inside the folder with the same size and modification time (renaming or
    moving a folder changes neither). Not taken: a subject without files, and a pair that is not the only one of
    its old or its new folder (two subjects joined in one folder): the new folder is then a new subject, as before."""
    known = {row["name"]: row for row in conn.execute("SELECT id, name, active, deleted_at FROM subjects")}
    appeared = sorted(name for name in folders if name not in known)
    gone = [row for name, row in known.items() if row["active"] and row["deleted_at"] is None and name not in folders]
    pairs = []
    for row in gone if appeared else []:
        prefix = row["name"] + "/"
        files = conn.execute("SELECT rel_path, size, mtime_ns FROM files WHERE subject_id = ? AND event != 'missing'"
                             " AND deleted_at IS NULL", (row["id"],)).fetchall()
        inside = [(file["rel_path"][len(prefix):], file["size"], file["mtime_ns"]) for file in files
                  if file["rel_path"].startswith(prefix)]
        if not inside or len(inside) != len(files):
            continue
        pairs += [(row["name"], name, row["id"]) for name in appeared
                  if all(_same_file(etudes / name / path, size, mtime_ns) for path, size, mtime_ns in inside)]
    olds, news = Counter(old for old, _new, _id in pairs), Counter(new for _old, new, _id in pairs)
    return [(old, new, subject_id) for old, new, subject_id in pairs if olds[old] == 1 and news[new] == 1]


def _same_file(path: Path, size: int, mtime_ns: int) -> bool:
    try:
        stat = path.stat()
    except OSError:
        return False
    return (stat.st_size, stat.st_mtime_ns) == (size, mtime_ns)


def rename_subject(conn: sqlite3.Connection, etudes: Path, subject_id: int, old: str, new: str) -> None:
    """P31: the subject takes its folder's new name, and its files their new paths: everything that belongs to it (your
    dates, marks, website, school course, colour, exams' choices, progress) stays with it. The caller commits."""
    from app import fiche   # fiche.py uses this module

    conn.execute("UPDATE subjects SET name = ? WHERE id = ?", (new, subject_id))
    for table in ("files", "generated_files"):
        conn.execute(f"UPDATE {table} SET rel_path = ? || substr(rel_path, ?)"
                     f" WHERE subject_id = ? AND substr(rel_path, 1, ?) = ?",
                     (new + "/", len(old) + 2, subject_id, len(old) + 1, old + "/"))
    fiche.renamed(conn, etudes, subject_id, old, new)
    logger.info("Subject %s: its folder was renamed, the subject keeps everything", subject_id)


def find_files(etudes: Path, subject_names, result: ScanResult, generated=frozenset()) -> dict[str, tuple[str, Path]]:
    """List the course files on disk: {"Analyse/chap1.pdf": ("Analyse", full path)}.
    Also counts the files we cannot use (other types, or outside the subject folders)."""
    for path in etudes.iterdir():
        if path.is_file() and not is_ignored(Path(path.name)):
            result.outside_subjects += 1

    found = {}
    for subject in subject_names:
        # rglob("*") also looks inside subfolders, e.g. Analyse/Semaine 2/serie2.pdf.
        for path in (etudes / subject).rglob("*"):
            rel_path = path.relative_to(etudes)
            # `generated`: files the app made itself (the Fiche de cours): never course files.
            if not path.is_file() or is_ignored(rel_path) or rel_path.as_posix() in generated:
                continue
            if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
                result.unsupported += 1
                continue
            found[rel_path.as_posix()] = (subject, path)
    return found


def scan(conn: sqlite3.Connection, etudes: Path) -> ScanResult:
    """Compare the Etudes folder with the database, save the differences, and return them."""
    now = datetime.now()
    stamp = now.isoformat(timespec="seconds")
    result = ScanResult(scanned_at=now)

    # Create the folder the first time.
    etudes.mkdir(parents=True, exist_ok=True)

    # "with conn": all changes are saved together at the end (or none, if an error happens).
    with conn:
        subject_ids = sync_subjects(conn, etudes, result)
        # What you deleted with the app and put back yourself (Windows' Recycle Bin) is not "deleted" any more.
        deleting.forget_restored(conn, etudes)
        # Files the app made itself (the Fiche de cours), by place AND by fingerprint: a fiche that
        # moved with its renamed subject folder is still recognised.
        generated_rows = conn.execute("SELECT rel_path, sha256 FROM generated_files").fetchall()
        generated = {row[0] for row in generated_rows}
        generated_hashes = {row[1] for row in generated_rows if row[1]}
        on_disk = find_files(etudes, subject_ids, result, generated)
        known = {row["rel_path"]: row for row in conn.execute("SELECT * FROM files")}

        # 1. Files that are where the database expects them.
        appeared = []
        for rel_path in sorted(on_disk):
            row = known.get(rel_path)
            if row is None:
                appeared.append(rel_path)
            else:
                _check_known_file(conn, row, on_disk[rel_path][1], stamp, result)

        # 2. Files the database knows, but which are no longer at their place.
        gone = [row for rel_path, row in known.items() if rel_path not in on_disk]

        # 3. Files at a new place: moved (same fingerprint as a gone file) or really new.
        for rel_path in appeared:
            subject, path = on_disk[rel_path]
            info = hash_if_stable(path)
            if info is None:
                result.busy.append(rel_path)
                continue
            digest, size, mtime_ns = info
            if digest in generated_hashes:
                continue  # made by the app: never a course file

            old = _take_gone_file(gone, digest)
            if old is not None:
                # Same row as before, so everything linked to it (your progress, your notes) is kept. P30: also a
                # file you deleted with the app: a copy of it brings its row back at once (it leaves "Deleted"); a
                # deleted download is still not downloaded again.
                conn.execute(
                    "UPDATE files SET rel_path = ?, subject_id = ?, size = ?, mtime_ns = ?,"
                    " event = 'moved', event_at = ?, deleted_at = NULL, trash_path = NULL WHERE id = ?",
                    (rel_path, subject_ids[subject], size, mtime_ns, stamp, old["id"]),
                )
                if old["deleted_at"] is not None:
                    logger.info("File %s came back with a copy of it", old["id"])
                result.moved.append((old["rel_path"], rel_path))
            else:
                conn.execute(
                    "INSERT INTO files (subject_id, rel_path, size, mtime_ns, sha256, event, event_at, first_seen)"
                    " VALUES (?, ?, ?, ?, ?, 'new', ?, ?)",
                    (subject_ids[subject], rel_path, size, mtime_ns, digest, stamp, stamp),
                )
                result.new.append(rel_path)

        # 4. Gone files that were not moved are missing (reported only once).
        for row in gone:
            if row["event"] != "missing":
                conn.execute("UPDATE files SET event = 'missing', event_at = ? WHERE id = ?", (stamp, row["id"]))
                result.missing.append(row["rel_path"])

    logger.info(
        "Scan: %d new, %d changed, %d moved, %d missing, %d busy, %d unchanged, %d subject folder(s) renamed",
        len(result.new), len(result.changed), len(result.moved),
        len(result.missing), len(result.busy), result.unchanged, len(result.renamed_subjects),
    )
    return result


def _check_known_file(conn: sqlite3.Connection, row: sqlite3.Row, path: Path, stamp: str, result: ScanResult) -> None:
    """Check a file that is still at the place the database knows."""
    rel_path = row["rel_path"]
    try:
        stat = path.stat()
    except OSError:
        result.busy.append(rel_path)
        return

    # Fast path: same size and same time as last scan -> same file, no need to read it.
    if row["event"] != "missing" and (stat.st_size, stat.st_mtime_ns) == (row["size"], row["mtime_ns"]):
        result.unchanged += 1
        return

    info = hash_if_stable(path)
    if info is None:
        result.busy.append(rel_path)
        return
    digest, size, mtime_ns = info

    if digest != row["sha256"]:
        event = "changed"
        result.changed.append(rel_path)
    elif row["event"] == "missing":
        # It was missing and came back at the same place.
        event = "new"
        result.new.append(rel_path)
    else:
        # Only the date changed, the content is the same: nothing to report.
        conn.execute("UPDATE files SET size = ?, mtime_ns = ? WHERE id = ?", (size, mtime_ns, row["id"]))
        result.unchanged += 1
        return

    conn.execute(
        "UPDATE files SET sha256 = ?, size = ?, mtime_ns = ?, event = ?, event_at = ? WHERE id = ?",
        (digest, size, mtime_ns, event, stamp, row["id"]),
    )


def _take_gone_file(gone: list[sqlite3.Row], digest: str) -> sqlite3.Row | None:
    """Find a disappeared file with this fingerprint, remove it from `gone`, and return it."""
    # First choice: a file that disappeared just now (a normal rename or move).
    for row in gone:
        if row["sha256"] == digest and row["event"] != "missing":
            gone.remove(row)
            return row
    # Second choice: a file that was already missing before, and came back somewhere else.
    for row in gone:
        if row["sha256"] == digest:
            gone.remove(row)
            return row
    return None
