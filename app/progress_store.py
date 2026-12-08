"""
Your study progress (Stage 9), kept on this PC only:
  - a section is "studied" only when you mark it (you can undo it); it is "started" once it has
    study time, or once the reader reached its pages
  - study time: the focus timer's blocks (every minute counts) and time you add by hand
  - a "hard part": difficulty 4 or 5, or you clicked "Hard", or it took you more than twice its
    estimated time, or (Stage 9b) you missed its practice questions 3 times in the last 14 days
  - a subject's %: the estimated minutes of its lectures' studied sections ÷ all of them
    (the TPs and séries are followed by their Done check on the Activities page)
  - your speed: your time ÷ the estimated time of the sections you studied, shown once you have
    at least 1 hour of study time in the subject
"""
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from app import db, practice, study_store

HARD_DIFFICULTY = 4            # difficulty 4 or 5
SLOW_FACTOR = 2                # more than twice the estimated time
SPEED_FROM_SECONDS = 60 * 60   # the speed shows after 1 hour of study time
NEW_DAYS = 7                   # a document the app found in the last 7 days is "new"


@dataclass
class SectionProgress:
    """Your progress on one section."""

    seconds: int = 0           # study time
    studied: bool = False
    marked_hard: bool = False  # you clicked "Hard"
    # Stage 9b: its practice questions you missed in the last 14 days ("Not yet", a wrong choice,
    # "I guessed").
    misses: int = 0


@dataclass
class SubjectProgress:
    """A subject's numbers."""

    percent: int | None        # % of its lectures studied; None: no lecture sections yet
    speed: float | None        # your time ÷ the estimate; None: not enough study time yet
    seconds: int               # all your study time in it


@dataclass
class ContinuePoint:
    """Where to go on studying (part D2): a document, the section in it, and for a PDF the page."""

    row: object                # the document: a row of study_store.documents()
    section: object = None     # the section to study next; None: the document has no sections
    number: int = 0            # the section's place in its document (1 = the first)
    count: int = 0             # how many sections the document has
    page: int = 0              # the page you reached in the reader; 0: nothing to open there
    started: bool = True       # False: nothing was studied in this subject yet ("Start")


def section_progress(conn: sqlite3.Connection, section_ids: list[int],
                     today: date | None = None) -> dict[int, SectionProgress]:
    """The progress of these sections (one lecture). `today`: only the tests give another day."""
    if not section_ids:
        return {}
    marks = ", ".join("?" for _ in section_ids)
    # The misses of the last 14 days, today included (removed questions do not count).
    since = ((today or date.today()) - timedelta(days=practice.MISS_DAYS - 1)).isoformat()
    rows = conn.execute(
        f"""
        SELECT id, studied_at, hard,
               (SELECT COALESCE(SUM(seconds), 0) FROM study_log WHERE study_log.section_id = sections.id) AS seconds,
               (SELECT COUNT(*) FROM reviews JOIN cards ON cards.id = reviews.card_id
                WHERE cards.section_id = sections.id AND cards.state = 'ok'
                  AND reviews.result != 'knew' AND reviews.day >= ?) AS misses
        FROM sections WHERE id IN ({marks})
        """,
        [since, *section_ids],
    ).fetchall()
    return {row["id"]: SectionProgress(row["seconds"], row["studied_at"] is not None, bool(row["hard"]),
                                       row["misses"])
            for row in rows}


def state(section, progress: SectionProgress, reading_page: int | None) -> str:
    """"studied", "started", or "" (not started)."""
    if progress.studied:
        return "studied"
    if progress.seconds > 0:
        return "started"
    if reading_page and section["start_page"] and reading_page >= section["start_page"]:
        return "started"
    return ""


def hard_reasons(section, progress: SectionProgress) -> list[str]:
    """Why a section is a hard part: "difficulty", "marked" (you clicked "Hard"), "slow" (more than
    twice its estimated time), "missed" (its practice questions, 3 times in 14 days: Stage 9b).
    Empty: it is not one."""
    reasons = []
    if (section["difficulty"] or 0) >= HARD_DIFFICULTY:
        reasons.append("difficulty")
    if progress.marked_hard:
        reasons.append("marked")
    if section["est_minutes"] and progress.seconds > SLOW_FACTOR * section["est_minutes"] * 60:
        reasons.append("slow")
    if progress.misses >= practice.MISSES_FOR_HARD:
        reasons.append("missed")
    return reasons


# ----- your changes -----

def mark_studied(conn: sqlite3.Connection, section_id: int, studied: bool) -> None:
    with conn:
        conn.execute("UPDATE sections SET studied_at = ? WHERE id = ?",
                     (db.now_stamp() if studied else None, section_id))


def set_hard(conn: sqlite3.Connection, section_id: int, hard: bool) -> None:
    with conn:
        conn.execute("UPDATE sections SET hard = ? WHERE id = ?", (int(hard), section_id))


def add_time(conn: sqlite3.Connection, section_id: int, seconds: int, how: str) -> None:
    """Save study time on a section: how = "timer" (the focus timer) or "hand" (you added it)."""
    if seconds <= 0:
        return
    with conn:
        conn.execute("INSERT INTO study_log (section_id, seconds, how, logged_at) VALUES (?, ?, ?, ?)",
                     (section_id, int(seconds), how, db.now_stamp()))


# ----- subjects and lectures -----

def subject_progress(conn: sqlite3.Connection, subject_id: int) -> SubjectProgress:
    """A subject's % (its lectures, weighted by their estimated time) and your speed."""
    rows = conn.execute(
        """
        SELECT sections.est_minutes, sections.studied_at, files.document_type, files.studied_before,
               (SELECT COALESCE(SUM(seconds), 0) FROM study_log WHERE study_log.section_id = sections.id) AS seconds
        FROM sections JOIN files ON files.id = sections.file_id
        WHERE files.subject_id = ? AND files.event != 'missing' AND sections.status = 'ok' AND sections.for_study = 1
        """,
        (subject_id,),
    ).fetchall()
    lectures = [row for row in rows if row["document_type"] == "cours"]
    percent = None
    if lectures:
        total = sum(row["est_minutes"] or 0 for row in lectures)
        if total:
            studied = sum(row["est_minutes"] or 0 for row in lectures if row["studied_at"])
            percent = round(100 * studied / total)
        else:  # no estimates: each section counts the same
            percent = round(100 * sum(1 for row in lectures if row["studied_at"]) / len(lectures))
    seconds = sum(row["seconds"] for row in rows)
    # A document studied before the app (F3) tells nothing of your speed: its time here is a review.
    measured = [row for row in rows if row["studied_at"] and row["seconds"] and row["est_minutes"]
                and not row["studied_before"]]
    speed = None
    if seconds >= SPEED_FROM_SECONDS and measured:
        speed = sum(row["seconds"] for row in measured) / 60 / sum(row["est_minutes"] for row in measured)
    return SubjectProgress(percent, speed, seconds)


def document_progress(conn: sqlite3.Connection, file_ids: list[int]) -> dict[int, tuple[int, int]]:
    """For each file: (sections studied, all its sections)."""
    if not file_ids:
        return {}
    marks = ", ".join("?" for _ in file_ids)
    rows = conn.execute(
        f"""
        SELECT file_id, SUM(studied_at IS NOT NULL) AS studied, COUNT(*) AS total
        FROM sections WHERE status = 'ok' AND for_study = 1 AND file_id IN ({marks}) GROUP BY file_id
        """,
        list(file_ids),
    ).fetchall()
    return {row["file_id"]: (row["studied"], row["total"]) for row in rows}


def document_left(conn: sqlite3.Connection, section_id: int) -> tuple[str, int, int, int] | None:
    """For the small "done" message after a section is marked as studied (part D1). About the
    section's document: (its kind: "cours", "tp"..., its sections studied, all its sections, the
    estimated minutes of the sections not studied yet). None: the section is not there any more."""
    row = conn.execute(
        """
        SELECT files.document_type AS kind,
               SUM(others.studied_at IS NOT NULL) AS studied, COUNT(*) AS total,
               SUM(CASE WHEN others.studied_at IS NULL THEN COALESCE(others.est_minutes, 0) ELSE 0 END) AS minutes
        FROM sections
        JOIN files ON files.id = sections.file_id
        JOIN sections AS others ON others.file_id = sections.file_id AND others.status = 'ok' AND others.for_study = 1
        WHERE sections.id = ?
        """,
        (section_id,),
    ).fetchone()
    if row is None or not row["total"]:
        return None
    return row["kind"] or "", row["studied"], row["total"], row["minutes"]


def document_seconds(conn: sqlite3.Connection, file_ids: list[int]) -> dict[int, int]:
    """For each file with study time: the seconds you studied its sections."""
    if not file_ids:
        return {}
    marks = ", ".join("?" for _ in file_ids)
    rows = conn.execute(
        f"""
        SELECT sections.file_id, SUM(study_log.seconds) AS seconds
        FROM study_log JOIN sections ON sections.id = study_log.section_id
        WHERE sections.file_id IN ({marks}) GROUP BY sections.file_id
        """,
        list(file_ids),
    ).fetchall()
    return {row["file_id"]: row["seconds"] for row in rows}


def document_state(row, studied: int, total: int, seconds: int, reading_page: int | None, today: date,
                   subject_since: str = "") -> str:
    """A document's tag on its subject page (part D2): "done" (every section studied), "started"
    (a section studied, study time, or the reader went past its first page), "new" (the app found
    it in the last 7 days), or "".
    `subject_since`: the day the subject's first files were found. Files found that day are never
    "new": a subject you just added would show the tag on every row."""
    if total and studied >= total:
        return "done"
    if studied or seconds > 0 or (reading_page or 0) > 1:
        return "started"
    found = (row["first_seen"] or "")[:10]
    if found and found > subject_since[:10] and (today - date.fromisoformat(found)).days < NEW_DAYS:
        return "new"
    return ""


def next_in_document(conn: sqlite3.Connection, row, prefer: int = 0) -> ContinuePoint | None:
    """Where to go on in ONE document. `prefer`: the section you worked on last, if known: that
    section while it is not studied, then the first one after it that is not studied. Else the
    section that holds the page you reached in the reader (a PDF), else the first section that is
    not studied. None: every section is studied. A PDF with no sections yet goes on at its page."""
    is_pdf = row["rel_path"].lower().endswith(".pdf")
    reached = study_store.reading_page(conn, row["id"]) if is_pdf else None
    reached = reached if reached and reached > 1 else 0
    sections = study_store.sections_of(conn, row["id"])
    if not sections:
        return ContinuePoint(row, page=reached) if reached else None
    progress = section_progress(conn, [section["id"] for section in sections])
    numbered = list(enumerate(sections, start=1))
    left = [(number, section) for number, section in numbered   # J6: never a section not for studying
            if section["for_study"] and not progress.get(section["id"], SectionProgress()).studied]
    if not left:
        return None
    # The section that holds the page you reached: the last one that starts at or before it.
    holding = [(number, section) for number, section in numbered
               if section["start_page"] and section["start_page"] <= reached]
    position = next((number for number, section in numbered if section["id"] == prefer), 0)
    choices = [
        [item for item in left if item[1]["id"] == prefer],
        [item for item in left if position and item[0] > position],
        [item for item in left if holding and item[1]["id"] == holding[-1][1]["id"]],
        left,
    ]
    number, section = next(found[0] for found in choices if found)
    on_page = bool(holding) and holding[-1][1]["id"] == section["id"]
    return ContinuePoint(row, section, number, len(sections), reached if on_page else 0)


def continue_point(conn: sqlite3.Connection, rows: list) -> ContinuePoint | None:
    """Where to go on in a subject (part D2). `rows`: its documents, in course order.
    It follows the last thing you DID: a page read in the reader, study time (the timer, or time
    added by hand), or a section marked as studied (P37: not F3's ticks of what you studied before the app, which
    all have the moment you ticked them). After a finished document comes the next
    lecture that is not finished. Nothing done yet: the first lecture ("Start").
    None: nothing to study (no sections found yet, or everything is studied)."""
    if not rows:
        return None
    by_id = {row["id"]: row for row in rows}
    last = conn.execute(
        """
        SELECT file_id, section_id, MAX(at) AS at FROM (
            SELECT reading.file_id AS file_id, 0 AS section_id, reading.read_at AS at
            FROM reading JOIN files ON files.id = reading.file_id
            WHERE files.subject_id = :subject AND reading.page > 1
            UNION ALL
            SELECT sections.file_id, sections.id, sections.studied_at
            FROM sections JOIN files ON files.id = sections.file_id
            WHERE files.subject_id = :subject AND sections.status = 'ok' AND sections.studied_at IS NOT NULL
              AND sections.studied_at IS NOT files.studied_before
            UNION ALL
            SELECT sections.file_id, sections.id, study_log.logged_at
            FROM study_log JOIN sections ON sections.id = study_log.section_id
            JOIN files ON files.id = sections.file_id
            WHERE files.subject_id = :subject AND sections.status = 'ok'
        ) GROUP BY file_id, section_id ORDER BY at DESC
        """,
        {"subject": rows[0]["subject_id"]},
    ).fetchall()
    # The newest thing done in a document that is still there (not a missing file).
    last = next((item for item in last if item["file_id"] in by_id), None)
    if last is not None:
        point = next_in_document(conn, by_id[last["file_id"]], prefer=last["section_id"])
        if point is not None:
            return point
    # The next document to study: a lecture first; a subject without lectures: any document.
    with_sections = [row for row in rows if row["section_count"]]
    to_study = [row for row in with_sections if row["document_type"] == "cours"] or with_sections
    if last is not None and last["file_id"] in [row["id"] for row in to_study]:
        # After the document you finished, then round to the ones before it.
        index = [row["id"] for row in to_study].index(last["file_id"])
        to_study = to_study[index + 1:] + to_study[:index]
    for row in to_study:
        point = next_in_document(conn, row)
        if point is not None:
            point.started = last is not None
            return point
    return None


def last_studied(conn: sqlite3.Connection) -> tuple[int, str] | None:
    """The subject of the newest thing you did (a page read, study time, a section marked as
    studied), and when: (subject id, "YYYY-MM-DDTHH:MM:SS"). None: nothing yet (Stage 12b)."""
    found = last_studied_by_subject(conn)
    if not found:
        return None
    subject_id = max(found, key=lambda key: found[key])
    return subject_id, found[subject_id]


def last_studied_by_subject(conn: sqlite3.Connection) -> dict[int, str]:
    """For each subject you did something in: when you did it last (Stage 10's "no news")."""
    rows = conn.execute(
        """
        SELECT done.subject_id, MAX(done.at) AS at FROM (
            SELECT files.subject_id, reading.read_at AS at
            FROM reading JOIN files ON files.id = reading.file_id
            WHERE reading.page > 1 AND files.event != 'missing'
            UNION ALL
            SELECT files.subject_id, sections.studied_at
            FROM sections JOIN files ON files.id = sections.file_id
            WHERE sections.status = 'ok' AND sections.studied_at IS NOT NULL AND files.event != 'missing'
              AND sections.studied_at IS NOT files.studied_before
            UNION ALL
            SELECT files.subject_id, study_log.logged_at
            FROM study_log JOIN sections ON sections.id = study_log.section_id
            JOIN files ON files.id = sections.file_id
            WHERE sections.status = 'ok' AND files.event != 'missing'
        ) AS done JOIN subjects ON subjects.id = done.subject_id
        WHERE subjects.active = 1
        GROUP BY done.subject_id
        """
    ).fetchall()
    return {row["subject_id"]: row["at"] for row in rows}


def hard_parts(conn: sqlite3.Connection, subject: str) -> list[tuple]:
    """The hard parts of a subject's lectures, in course order: (lecture row, section, reasons)."""
    lectures = [row for row in study_store.documents(conn, subject)
                if row["document_type"] == "cours" and row["section_count"]]
    # C2a: the sections of every lecture and their progress in two queries (the pop-ups ask every minute).
    sections = study_store.sections_by_file(conn, [row["id"] for row in lectures])
    progress = section_progress(conn, [section["id"] for found in sections.values() for section in found])
    found = []
    for row in lectures:
        for section in sections[row["id"]]:
            reasons = hard_reasons(section, progress.get(section["id"], SectionProgress()))
            if reasons:
                found.append((row, section, reasons))
    return found
