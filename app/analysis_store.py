"""
Remembers the AI analysis in the database:
  - the state of each file: waiting, queued, done, skipped ("not analyzed") or failed
  - every answer, kept by fingerprint, so the same content is never sent twice
  - what the AI found: sections, deadlines, grading rules, activities
  - the log of AI calls (to count the calls of the day)
Only the window's thread uses this file (the database stays in one place).

A file's state (column "analysis") only counts for the fingerprint saved with it (analysis_hash).
When the file changes, its fingerprint changes, so it is "waiting" again: that is how
only new or changed files are ever offered for analysis.
"""
import json
import logging
import sqlite3
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from app import announced, dates_store, db, extract, ocr_store, old_exams
from app.ai.provider import Provider
from app.analysis import MAX_IMAGES, Answer, CallRecord, FileToAnalyze, plain

logger = logging.getLogger(__name__)


def file_rows(conn: sqlite3.Connection, file_ids: list[int] | None = None) -> list[sqlite3.Row]:
    """The files that exist (not missing), with what the analysis needs. Web pages also get their
    address, scans the number of pages OCR saw."""
    query = f"""
        SELECT files.id, files.rel_path, files.sha256, files.event, files.analysis, files.analysis_hash,
               files.analysis_provider, files.analysis_note, files.text_chars, files.text_scanned,
               files.text_hash, {db.FILE_NAME} AS display_name,
               files.analysis_at, subjects.id AS subject_id, subjects.name AS subject,
               COALESCE(subjects.color, 0) AS subject_color,
               {db.FILE_URL} AS url,
               (SELECT ocr_texts.pages FROM ocr_texts WHERE ocr_texts.sha256 = files.sha256) AS ocr_pages
        FROM files JOIN subjects ON subjects.id = files.subject_id
        WHERE files.event != 'missing'
    """
    parameters: list = []
    if file_ids is not None:
        query += f" AND files.id IN ({', '.join('?' for _ in file_ids)})"
        parameters = list(file_ids)
    query += " ORDER BY subjects.name COLLATE NOCASE, files.rel_path COLLATE NOCASE"
    return conn.execute(query, parameters).fetchall()


def state_of(row, provider_name: str) -> str:
    """The state of one file: waiting, queued, done, skipped, failed, no_text, needs_images or missing.
    no_text = a scan or a photo that Windows OCR has not read yet (or an unreadable file).
    needs_images = OCR found almost no text: the page images can be sent to the AI (after asking)."""
    if row["event"] == "missing":
        return "missing"
    state = row["analysis"] if row["analysis_hash"] == row["sha256"] else None
    if state == "done" and row["analysis_provider"] == "fake" and provider_name != "fake":
        # The pretend AI's results are only placeholders: with a real AI, the file waits again.
        state = None
    if state is None:
        if needs_images(row):
            return "needs_images"
        if row["text_hash"] == row["sha256"] and (row["text_scanned"] or not row["text_chars"]):
            return "no_text"
        return "waiting"
    return state


def queued_count(conn: sqlite3.Connection, leave_out=()) -> int:
    """C2b: how many files state_of() calls "queued" (their content's analysis is queued: not a missing file, not one
    that changed since), but `leave_out` (the ones being sent now), in one count. A new rule of state_of() about
    "queued" comes here too."""
    leave_out = list(leave_out)
    query = ("SELECT COUNT(*) FROM files JOIN subjects ON subjects.id = files.subject_id"
             " WHERE files.event != 'missing' AND files.analysis = 'queued' AND files.analysis_hash IS files.sha256")
    if leave_out:
        query += f" AND files.id NOT IN ({', '.join('?' for _ in leave_out)})"
    return conn.execute(query, leave_out).fetchone()[0]


def needs_images(row) -> bool:
    """True for a scan in which OCR found almost no text: the AI can read its page images instead."""
    return row["text_hash"] == row["sha256"] and row["text_scanned"] == ocr_store.NEEDS_IMAGES


def measure(conn: sqlite3.Connection, etudes: Path, rows) -> int:
    """Measure the text of the files not measured yet (once per fingerprint, no AI). For a scan,
    the text Windows OCR read counts. Returns how many files were measured."""
    count = 0
    with conn:
        for row in rows:
            if row["text_hash"] == row["sha256"]:
                continue
            try:
                text = extract.extract(etudes / row["rel_path"])
                chars, scanned = text.chars, ocr_store.NEEDS_OCR if text.scanned else ocr_store.HAS_TEXT
                read = ocr_store.result_for(conn, row["sha256"]) if text.scanned else None
                if read is not None and read["status"] == "ok":
                    chars, scanned = len(read["text"]), ocr_store.HAS_TEXT
                elif read is not None and read["status"] == "too_little":
                    chars, scanned = len(read["text"]), ocr_store.NEEDS_IMAGES
                elif read is not None:
                    # OCR could not open the file (damaged...): it stays unreadable, no images either.
                    chars, scanned = 0, ocr_store.HAS_TEXT
            except extract.ExtractError:
                chars, scanned = 0, ocr_store.HAS_TEXT  # unreadable: nothing to send
            conn.execute(
                "UPDATE files SET text_chars = ?, text_scanned = ?, text_hash = ? WHERE id = ?",
                (chars, scanned, row["sha256"], row["id"]),
            )
            count += 1
    return count


def to_analyze(row) -> FileToAnalyze:
    """What a job needs to know about one file. A scan that needs images sends at most MAX_IMAGES pages. P34: a page
    queued again "alone" (it got no answer of its own in a call with others) is sent alone."""
    images = min(row["ocr_pages"] or 1, MAX_IMAGES) if needs_images(row) else 0
    alone = row["analysis"] == "queued" and row["analysis_hash"] == row["sha256"] and row["analysis_note"] == ALONE
    return FileToAnalyze(row["id"], row["rel_path"], row["sha256"], row["subject"], row["text_chars"] or 0,
                         row["url"] or "", images, alone)


ALONE = "alone"   # P34: the note of a page queued again to be sent alone
AGAIN = "again"   # R8: the note of an analyzed file queued to be analyzed again (it keeps its analysis until then)


def set_state(conn: sqlite3.Connection, file_ids, state: str | None, provider: str = "", note: str = "") -> None:
    """Give these files a state, for their CURRENT fingerprint. None = waiting again."""
    stamp = db.now_stamp()
    with conn:
        conn.executemany(
            "UPDATE files SET analysis = ?, analysis_hash = sha256, analysis_provider = ?, analysis_note = ?,"
            " analysis_at = ? WHERE id = ?",
            [(state, provider or None, note or None, stamp, file_id) for file_id in file_ids],
        )


def queue_again(conn: sqlite3.Connection, file_ids) -> list[int]:
    """R8: these analyzed files go into the queue to be analyzed again; their analysis stays (its AI and time too)
    until the new one takes its place. Only a file analyzed for its content now; returns the ones queued."""
    queued = []
    with conn:
        for file_id in file_ids:
            changed = conn.execute("UPDATE files SET analysis = 'queued', analysis_note = ? WHERE id = ?"
                                   " AND analysis = 'done' AND analysis_hash = sha256", (AGAIN, file_id)).rowcount
            if changed:
                queued.append(file_id)
    return queued


def _again(conn: sqlite3.Connection, file_ids) -> list[int]:
    """R8: which of these files wait in the queue to be analyzed again."""
    return [file_id for file_id in file_ids if conn.execute(
        "SELECT 1 FROM files WHERE id = ? AND analysis = 'queued' AND analysis_note = ?", (file_id, AGAIN)).fetchone()]


def leave_queue(conn: sqlite3.Connection, file_ids) -> None:
    """These files leave the queue ("Stop", "Remove", "Stop all"): they wait again; R8: a file queued to be analyzed
    again keeps its analysis."""
    again = _again(conn, file_ids)
    with conn:
        conn.executemany("UPDATE files SET analysis = 'done', analysis_note = NULL WHERE id = ?",
                         [(file_id,) for file_id in again])
    set_state(conn, [file_id for file_id in file_ids if file_id not in again], None)


def set_failed(conn: sqlite3.Connection, file_ids, provider: str, reason: str) -> None:
    """These files could not be analyzed: "failed"; R8: a file analyzed again keeps the analysis it had."""
    again = _again(conn, file_ids)
    if again:
        logger.warning("R8: %d file(s) not analyzed again (%s): they keep their analysis", len(again), reason[:200])
        with conn:
            conn.executemany("UPDATE files SET analysis = 'done', analysis_note = NULL WHERE id = ?",
                             [(file_id,) for file_id in again])
    set_state(conn, [file_id for file_id in file_ids if file_id not in again], "failed", provider, reason)


def save_answer(conn: sqlite3.Connection, file: FileToAnalyze, answer: Answer, provider: Provider, model: str) -> None:
    """Save the AI's answer for one file: keep it by fingerprint, store what it found, mark the file done. R8: a copy
    of the same content analyzed before (or waiting to be analyzed again) takes the new answer too."""
    stamp = db.now_stamp()
    with conn:
        if provider.is_real:
            # The pretend AI's answers are not kept: they must never replace a real analysis.
            conn.execute(
                "INSERT OR REPLACE INTO analyses (sha256, provider, model, result, created_at) VALUES (?, ?, ?, ?, ?)",
                (file.sha256, provider.name, model, answer.model_dump_json(), stamp),
            )
        apply_answer(conn, file.file_id, answer)
        # The fingerprint of the content that was really analyzed: if the file changed meanwhile,
        # it is waiting again.
        conn.execute(
            "UPDATE files SET analysis = 'done', analysis_hash = ?, analysis_provider = ?, analysis_note = NULL,"
            " analysis_at = ? WHERE id = ?",
            (file.sha256, provider.name, stamp, file.file_id),
        )
        copies = [row["id"] for row in conn.execute(
            "SELECT id FROM files WHERE sha256 = ? AND id != ? AND event != 'missing' AND analysis_hash = sha256"
            " AND (analysis = 'done' OR (analysis = 'queued' AND analysis_note = ?))", (file.sha256, file.file_id, AGAIN))]
        for copy_id in copies:
            apply_answer(conn, copy_id, answer)
            conn.execute("UPDATE files SET analysis = 'done', analysis_provider = ?, analysis_note = 'reused',"
                         " analysis_at = ? WHERE id = ?", (provider.name, stamp, copy_id))


# ----- O1: the finished parts of a long file -----

def saved_parts(conn: sqlite3.Connection, sha256: str, provider: str, max_chars: int,
                translation: str) -> tuple[int, dict[int, Answer]]:
    """The parts of this content finished in an earlier try: (how many parts it was cut into, {part: its answer})."""
    rows = conn.execute(
        "SELECT parts, part, answer FROM analysis_parts WHERE sha256 = ? AND provider = ? AND max_chars = ?"
        " AND translation = ?", (sha256, provider, max_chars, translation)).fetchall()
    total = rows[0]["parts"] if rows else 0
    return total, {row["part"]: Answer.model_validate_json(row["answer"]) for row in rows if row["parts"] == total}


def save_parts(conn: sqlite3.Connection, sha256: str, provider: str, max_chars: int, translation: str, total: int,
               parts: dict[int, Answer]) -> None:
    """Keep the parts finished in a try that stopped in the middle (they join the ones kept before)."""
    stamp = db.now_stamp()
    with conn:
        conn.execute("DELETE FROM analysis_parts WHERE sha256 = ? AND provider = ? AND max_chars = ? AND translation = ?"
                     " AND parts != ?", (sha256, provider, max_chars, translation, total))
        conn.executemany(
            "INSERT OR REPLACE INTO analysis_parts (sha256, provider, max_chars, translation, parts, part, answer,"
            " made_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(sha256, provider, max_chars, translation, total, number, answer.model_dump_json(), stamp)
             for number, answer in parts.items()])


def forget_parts(conn: sqlite3.Connection, sha256: str) -> None:
    """The file's analysis is saved: its parts are not needed any more (nor the ones of contents that are gone)."""
    with conn:
        conn.execute("DELETE FROM analysis_parts WHERE sha256 = ?"
                     " OR sha256 NOT IN (SELECT sha256 FROM files WHERE sha256 IS NOT NULL)", (sha256,))


def reuse_known_results(conn: sqlite3.Connection, rows) -> int:
    """Waiting files whose content was already analyzed (a copy, or a file that changed back):
    use the kept answer, with no AI call. Returns how many were reused."""
    count = 0
    for row in rows:
        known = conn.execute("SELECT provider, result FROM analyses WHERE sha256 = ?", (row["sha256"],)).fetchone()
        if known is None:
            continue
        with conn:
            apply_answer(conn, row["id"], Answer.model_validate_json(known["result"]))
            conn.execute(
                "UPDATE files SET analysis = 'done', analysis_hash = sha256, analysis_provider = ?,"
                " analysis_note = 'reused', analysis_at = ? WHERE id = ?",
                (known["provider"], db.now_stamp(), row["id"]),
            )
        count += 1
    return count


def apply_answer(conn: sqlite3.Connection, file_id: int, answer: Answer) -> None:
    """Store what the AI found for one file. Call inside "with conn".
    Sections keep their row when their title is the same (so your progress stays linked to them);
    deadlines you already confirmed keep their state; new deadlines are "to check"."""
    document = answer.documents[0] if answer.documents else None
    found = conn.execute("SELECT rel_path FROM files WHERE id = ?", (file_id,)).fetchone()
    # O13: in "Anciens examens" the folder says what a file is; an old exam's dates, work and grading are a past
    # year's, never this year's (a date without its year would even become one of this year).
    kind = (old_exams.folder_type(found["rel_path"]) if found else None) or (document.document_type if document
                                                                             else None)
    if kind == "ancien_examen" or (found and old_exams.folder_type(found["rel_path"])):
        answer = answer.model_copy(update={"deadlines": [], "activities": [], "announced": [], "grading_rules": []})
    conn.execute(
        "UPDATE files SET ai_name = ?, ai_name_translated = ?, document_type = ? WHERE id = ?",
        (
            (document.display_title_fr or None) if document else None,
            (document.display_title_translated or None) if document else None,
            kind,
            file_id,
        ),
    )
    _merge_sections(conn, file_id, answer)
    _merge_deadlines(conn, file_id, answer)
    _merge_activities(conn, file_id, answer)
    announced.save_ai(conn, file_id, answer.announced)

    # Grading rules are simply replaced.
    conn.execute("DELETE FROM grading_rules WHERE file_id = ?", (file_id,))
    conn.executemany(
        "INSERT INTO grading_rules (file_id, component, weight_percent, minimum_grade, note) VALUES (?, ?, ?, ?, ?)",
        [(file_id, r.component, r.weight_percent, r.minimum_grade, r.note or None) for r in answer.grading_rules],
    )


def _merge_sections(conn: sqlite3.Connection, file_id: int, answer: Answer) -> None:
    """A section found again keeps its row, and so your progress on it: the same title; R8: else the same first and
    last page, when no other section has them on either side (only among the sections of the version before)."""
    rows = conn.execute("SELECT id, title_fr, start_page, end_page, status FROM sections WHERE file_id = ?"
                        " ORDER BY id", (file_id,)).fetchall()
    old: dict[str, list[int]] = {}
    for row in rows:
        old.setdefault(plain(row["title_fr"]), []).append(row["id"])
    found: dict[int, int] = {}   # the new section's index -> the row it keeps
    for index, section in enumerate(answer.sections):
        same_title = old.get(plain(section.title_fr))
        if same_title:
            found[index] = same_title.pop(0)
    current = [row for row in rows if row["status"] == "ok" and row["id"] not in found.values()
               and row["start_page"] and row["end_page"]]
    waiting = [index for index, section in enumerate(answer.sections)
               if index not in found and section.start_page and section.end_page]
    before = Counter((row["start_page"], row["end_page"]) for row in current)
    now = Counter((answer.sections[index].start_page, answer.sections[index].end_page) for index in waiting)
    for index in waiting:
        pages = (answer.sections[index].start_page, answer.sections[index].end_page)
        if before[pages] == 1 and now[pages] == 1:
            row = next(row for row in current if (row["start_page"], row["end_page"]) == pages)
            found[index] = row["id"]
            old[plain(row["title_fr"])].remove(row["id"])

    added = []   # the sections this version adds
    for index, section in enumerate(answer.sections):
        values = (
            index + 1, section.title_fr, section.title_translated or None, section.start_page, section.end_page,
            section.est_minutes, section.difficulty,
            json.dumps(section.keywords_en, ensure_ascii=False), json.dumps(section.keywords_fr, ensure_ascii=False),
        )
        # J6: the AI's word on "for studying" (an older answer has none: the free word rule decides); yours stays.
        by = "ai" if "for_study" in section.model_fields_set else None
        if index in found:
            conn.execute(
                "UPDATE sections SET position = ?, title_fr = ?, title_translated = ?, start_page = ?, end_page = ?,"
                " est_minutes = ?, difficulty = ?, keywords_en = ?, keywords_fr = ?, status = 'ok',"
                " for_study = CASE WHEN for_study_by = 'you' OR ? IS NULL THEN for_study ELSE ? END,"
                " for_study_by = CASE WHEN for_study_by = 'you' OR ? IS NULL THEN for_study_by ELSE ? END"
                " WHERE id = ?",
                (*values, by, int(section.for_study), by, by, found[index]),
            )
        else:
            added.append(conn.execute(
                "INSERT INTO sections (position, title_fr, title_translated, start_page, end_page, est_minutes,"
                " difficulty, keywords_en, keywords_fr, file_id, for_study, for_study_by)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (*values, file_id, int(section.for_study), by),
            ).lastrowid)
    # Sections that are not in the new version: kept, but marked "removed".
    for ids in old.values():
        for section_id in ids:
            conn.execute("UPDATE sections SET status = 'removed' WHERE id = ?", (section_id,))
    # A document you had studied before the app (F3): its NEW sections are studied too (P37: never one you unticked).
    conn.executemany("UPDATE sections SET studied_at = (SELECT studied_before FROM files WHERE files.id = ?)"
                     " WHERE id = ? AND studied_at IS NULL", [(file_id, section_id) for section_id in added])


def _pair(new: list, old: list, rules: list) -> dict[int, sqlite3.Row]:
    """Which old row each new date (or activity) found again is: each rule in turn, a row taken once.
    A rule is (key of a new one, key of a row, only_one): with only_one, a key must be the only one of
    its kind on both sides (a date whose time changed)."""
    found: dict[int, sqlite3.Row] = {}
    left = list(old)
    for new_key, old_key, only_one in rules:
        waiting = [index for index in range(len(new)) if index not in found]
        counts = Counter(new_key(new[index]) for index in waiting)
        for index in waiting:
            key = new_key(new[index])
            rows = [row for row in left if old_key(row) == key]
            if rows and (not only_one or (counts[key] == 1 and len(rows) == 1)):
                found[index] = rows[0]
                left.remove(rows[0])
    return found


def _drop_or_delete(conn: sqlite3.Connection, table: str, rows: list) -> None:
    """Rows the new version no longer gives: the course no longer says them, so they are deleted, except
    the ones you decided something on (done, deleted, corrected), kept but never shown (P16: a new copy
    of the same date takes your decision)."""
    for row in rows:
        if row["done"] or row["hidden"]:
            conn.execute(f"UPDATE {table} SET dropped_at = COALESCE(dropped_at, ?) WHERE id = ?",
                         (db.now_stamp(), row["id"]))
        else:
            conn.execute(f"DELETE FROM {table} WHERE id = ?", (row["id"],))


def _merge_deadlines(conn: sqlite3.Connection, file_id: int, answer: Answer) -> None:
    """A date found again keeps its row, and so its state (confirmed, done, deleted or corrected by you): the same
    title, day and time; P16: else the same day, kind and work number ("TP 4") at the same time, or at another
    time when it is the only one of its kind that day. A new date must be checked by you."""
    old = conn.execute("SELECT id, title_fr, kind, due_date, due_time, status, done, hidden FROM deadlines"
                       " WHERE file_id = ?", (file_id,)).fetchall()
    new = list(answer.deadlines)

    def meaning(title: str, kind: str, day: str) -> tuple:
        return day, kind, dates_store.work_number(title)

    found = _pair(new, old, [
        (lambda each: (plain(each.title_fr), each.date, each.time or ""),
         lambda row: (plain(row["title_fr"]), row["due_date"], row["due_time"] or ""), False),
        (lambda each: (*meaning(each.title_fr, each.kind, each.date), each.time or ""),
         lambda row: (*meaning(row["title_fr"], row["kind"], row["due_date"]), row["due_time"] or ""), False),
        (lambda each: meaning(each.title_fr, each.kind, each.date),
         lambda row: meaning(row["title_fr"], row["kind"], row["due_date"]), True),
    ])
    for index, deadline in enumerate(new):
        values = (deadline.title_fr, deadline.title_translated or None, deadline.kind, deadline.date,
                  deadline.time or None, deadline.source_quote, deadline.confidence)
        row = found.get(index)
        if row is not None:
            status = "to_check" if row["status"] == "source_removed" else row["status"]
            conn.execute(
                "UPDATE deadlines SET title_fr = ?, title_translated = ?, kind = ?, due_date = ?, due_time = ?,"
                " source_quote = ?, confidence = ?, status = ?, dropped_at = NULL WHERE id = ?",
                (*values, status, row["id"]),
            )
        else:
            conn.execute(
                "INSERT INTO deadlines (title_fr, title_translated, kind, due_date, due_time, source_quote,"
                " confidence, status, file_id) VALUES (?, ?, ?, ?, ?, ?, ?, 'to_check', ?)",
                (*values, file_id),
            )
    taken = {row["id"] for row in found.values()}
    _drop_or_delete(conn, "deadlines", [row for row in old if row["id"] not in taken])


def _merge_activities(conn: sqlite3.Connection, file_id: int, answer: Answer) -> None:
    """Like the dates: an activity found again keeps its row, so "done" and "hidden" (you ticked it, or deleted or
    corrected it: Stage 8b) stay: the same title, kind, day and week; P16: else the same work number ("TP 4") and
    day, when it is the only one on both sides."""
    old = conn.execute("SELECT id, title_fr, kind, due_date, week, done, hidden FROM activities WHERE file_id = ?",
                       (file_id,)).fetchall()
    new = list(answer.activities)

    def work(title: str, kind: str, day: str | None) -> tuple:
        # An activity without a number has no meaning to be found by: an id of its own that nothing matches.
        number = dates_store.work_number(title, kind)
        return (number, day or "") if number else (object(),)

    found = _pair(new, old, [
        (lambda each: (plain(each.title_fr), each.kind, each.date or "", each.week or 0),
         lambda row: (plain(row["title_fr"]), row["kind"], row["due_date"] or "", row["week"] or 0), False),
        (lambda each: work(each.title_fr, each.kind, each.date),
         lambda row: work(row["title_fr"], row["kind"], row["due_date"]), True),
    ])
    for index, activity in enumerate(new):
        values = (activity.title_fr, activity.title_translated or None, activity.kind, activity.date or None,
                  activity.week, int(activity.required), activity.todo or None)
        row = found.get(index)
        if row is not None:
            # K4: an answer without what to do keeps the line there is.
            conn.execute("UPDATE activities SET title_fr = ?, title_translated = ?, kind = ?, due_date = ?, week = ?,"
                         " required = ?, todo = COALESCE(?, todo), dropped_at = NULL WHERE id = ?", (*values, row["id"]))
        else:
            conn.execute("INSERT INTO activities (title_fr, title_translated, kind, due_date, week, required, todo,"
                         " file_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (*values, file_id))
    taken = {row["id"] for row in found.values()}
    _drop_or_delete(conn, "activities", [row for row in old if row["id"] not in taken])


def file_results(conn: sqlite3.Connection, file_id: int) -> dict:
    """Everything the AI found for one file (for the "Show analysis" window)."""
    return {
        "file": conn.execute(
            "SELECT document_type, analysis_provider, analysis_at, analysis_note FROM files WHERE id = ?", (file_id,)
        ).fetchone(),
        "sections": conn.execute(
            "SELECT * FROM sections WHERE file_id = ? AND status = 'ok' ORDER BY position", (file_id,)
        ).fetchall(),
        "deadlines": conn.execute(
            "SELECT * FROM deadlines WHERE file_id = ? ORDER BY due_date, due_time", (file_id,)
        ).fetchall(),
        "grading_rules": conn.execute("SELECT * FROM grading_rules WHERE file_id = ? ORDER BY id", (file_id,)).fetchall(),
        "activities": conn.execute(
            "SELECT * FROM activities WHERE file_id = ? ORDER BY due_date IS NULL, due_date, week, id", (file_id,)
        ).fetchall(),
    }


def log_call(conn: sqlite3.Connection, record: CallRecord) -> None:
    """Write one AI call in the log (ai_calls)."""
    with conn:
        conn.execute(
            "INSERT INTO ai_calls (started_at, provider, model, files, chars, tokens_in, tokens_out, seconds, outcome, detail)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (record.started_at, record.provider, record.model or None, record.files, record.chars, record.tokens_in,
             record.tokens_out, record.seconds, record.outcome, record.detail or None),
        )


def calls_today(conn: sqlite3.Connection, today: date, provider_name: str) -> int:
    """How many calls this provider made today. Calls that could not run (not available) do not count."""
    return conn.execute(
        "SELECT COUNT(*) FROM ai_calls WHERE substr(started_at, 1, 10) = ? AND provider = ? AND outcome != 'not_available'",
        (today.isoformat(), provider_name),
    ).fetchone()[0]


def week_start(today: date) -> date:
    """The Monday of this week."""
    return today - timedelta(days=today.weekday())


def calls_this_week(conn: sqlite3.Connection, today: date, provider_name: str) -> int:
    """How many calls this provider made since Monday (the sidebar's AI card)."""
    return conn.execute(
        "SELECT COUNT(*) FROM ai_calls WHERE substr(started_at, 1, 10) BETWEEN ? AND ? AND provider = ?"
        " AND outcome != 'not_available'",
        (week_start(today).isoformat(), today.isoformat(), provider_name),
    ).fetchone()[0]


def files_analyzed_this_week(conn: sqlite3.Connection, today: date, provider_name: str) -> int:
    """How many of your files got their analysis since Monday (and still have it: a file that
    changed since then waits again, so it does not count)."""
    rows = conn.execute(
        "SELECT event, sha256, analysis, analysis_hash, analysis_provider, text_hash, text_scanned, text_chars"
        " FROM files WHERE analysis = 'done' AND substr(analysis_at, 1, 10) BETWEEN ? AND ?",
        (week_start(today).isoformat(), today.isoformat()),
    ).fetchall()
    return sum(1 for row in rows if state_of(row, provider_name) == "done")


def next_dates(conn: sqlite3.Connection, today: date) -> dict[int, dict]:
    """The next date (today or later) for each subject: subject id -> its title_fr, title_translated, kind,
    due_date, due_time. The dates the Deadlines page shows (P16: not one you deleted, corrected or ticked done,
    whichever copy of it), yours and the Cyberlearn calendar's among them."""
    found: dict[int, dict] = {}
    for item in dates_store.deadline_items(conn):   # by date and time: the first one is the soonest
        if item.due_date >= today.isoformat() and not item.done:
            found.setdefault(item.subject_id, {"title_fr": item.title, "title_translated": item.translated,
                                               "kind": item.kind, "due_date": item.due_date,
                                               "due_time": item.due_time or None})
    return found
