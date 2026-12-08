"""
Remembers course websites in the database: the start address of each subject,
what was downloaded last time, and the files found on other sites.
Only the main window uses this file (the database stays in one place).
"""
import json
import sqlite3
from dataclasses import asdict, fields
from datetime import datetime, timedelta

from app import announced
from app.web.crawler import SITE_FOLDER, CrawlReport, KnownPage, SiteMap

# O22: a check that could not reach the site (or got only server errors) is tried again after this many hours;
# when that one fails too, the next check comes at the usual time.
RETRY_HOURS = 1
# The checks that went well: the others are tried again (O22, P22).
WENT_WELL = ("", "limit")
# Q8a: an automatic check is light while the last full check that went well is younger than this many days; a
# light check asks an address found new or changed in the last RECENT_DAYS days (and the pages that may change).
FULL_CHECK_DAYS = 7
RECENT_DAYS = 30


def set_start_url(conn: sqlite3.Connection, subject_name: str, url: str | None) -> None:
    """Remember the website of a subject (None = no website). Creates the subject if needed."""
    with conn:
        conn.execute("INSERT OR IGNORE INTO subjects (name) VALUES (?)", (subject_name,))
        conn.execute("UPDATE subjects SET start_url = ? WHERE name = ?", (url or None, subject_name))


def subject_by_name(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    return conn.execute("SELECT id, name, start_url FROM subjects WHERE name = ?", (name,)).fetchone()


def subjects_with_sites(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Subjects whose folder exists and that have a website."""
    return conn.execute(
        "SELECT id, name, start_url FROM subjects WHERE active = 1 AND start_url IS NOT NULL"
        " ORDER BY name COLLATE NOCASE"
    ).fetchall()


def known_pages(conn: sqlite3.Connection, subject_id: int, now: datetime | None = None) -> dict[str, KnownPage]:
    """What was downloaded last time for this subject (to ask "changed since?"), and what a light check asks (Q8a):
    a page whose lesson lists other pages or files (or not known yet), and what changed in the last RECENT_DAYS."""
    recent = ((now or datetime.now()) - timedelta(days=RECENT_DAYS)).isoformat(timespec="seconds")
    rows = conn.execute(
        "SELECT url, kind, rel_path, etag, last_modified, fingerprint, links, lists, changed_at FROM web_pages"
        " WHERE subject_id = ? AND status = 'ok'",
        (subject_id,),
    )
    known = {}
    for row in rows:
        links = _links(row["links"])
        lists = None if row["lists"] is None else bool(row["lists"])
        changed = row["changed_at"] is not None and row["changed_at"] >= recent
        often = changed or (row["kind"] == "page" and (lists is not False or links is None))
        known[row["url"]] = KnownPage(row["kind"], row["rel_path"], row["etag"] or "", row["last_modified"] or "",
                                      row["fingerprint"] or "", links, lists, often)
    return known


def _links(value: str | None) -> list[str] | None:
    """The links remembered with a page (O17), or None when they are not known (or unreadable)."""
    if value is None:
        return None
    try:
        links = json.loads(value)
    except ValueError:
        return None
    return [link for link in links if isinstance(link, str)] if isinstance(links, list) else None


def taken_paths(conn: sqlite3.Connection, subject_id: int) -> dict[str, str]:
    """Every path of this subject's site files and its address, also of pages that left the site (their files
    stay on your PC): a new address never takes one (P23)."""
    return {row["rel_path"]: row["url"] for row in conn.execute(
        "SELECT rel_path, url FROM web_pages WHERE subject_id = ?", (subject_id,))}


def external_paths(conn: sqlite3.Connection, external_id: int) -> tuple[str, frozenset[str]]:
    """A file on another site: its own path last time ("" before its first download), and the paths of the
    subject's other files on other sites, without case (P23: "a/slides.pdf" and "b/slides.pdf" are two files)."""
    row = conn.execute("SELECT subject_id, rel_path FROM external_files WHERE id = ?", (external_id,)).fetchone()
    if row is None:
        return "", frozenset()
    others = conn.execute("SELECT rel_path FROM external_files WHERE subject_id = ? AND id != ?"
                          " AND rel_path IS NOT NULL", (row["subject_id"], external_id))
    return row["rel_path"] or "", frozenset(other[0].casefold() for other in others)


def deleted_urls(conn: sqlite3.Connection, subject_id: int) -> set[str]:
    """The addresses whose file you deleted with the app: not downloaded again (while deleted)."""
    return {row[0] for row in conn.execute(
        "SELECT url FROM web_pages WHERE subject_id = ? AND status = 'deleted'", (subject_id,))}


# The file of the app saved at a path of a subject's folder (a download's `rel_path`).
_SAVED_FILE = ("SELECT files.id FROM files JOIN subjects ON subjects.id = files.subject_id"
               " WHERE files.subject_id = ? AND files.rel_path = subjects.name || '/' || ?")


def mark_source(conn: sqlite3.Connection, subject_id: int, rel_path: str, gone: bool) -> None:
    """P17: a page or file `gone` from its source stays on disk, but its dates can no longer be trusted: "source
    removed"; one that is back brings its dates back, to check (unchanged, it is not analyzed again)."""
    if gone:
        conn.execute(f"UPDATE deadlines SET status = 'source_removed' WHERE file_id IN ({_SAVED_FILE})",
                     (subject_id, rel_path))
    else:
        conn.execute("UPDATE deadlines SET status = 'to_check' WHERE status = 'source_removed'"
                     f" AND file_id IN ({_SAVED_FILE})", (subject_id, rel_path))


def save_external(conn: sqlite3.Connection, subject_id: int, report: CrawlReport, stamp: str, folder: str) -> None:
    """The links to files on other sites that a download found (in `folder`, the source's own folder), and those
    with a new version: they offer "Download new version"."""
    for link in report.external:
        conn.execute(
            """
            INSERT INTO external_files (subject_id, url, found_on, status, first_seen, last_seen, folder)
            VALUES (?, ?, ?, 'listed', ?, ?, ?)
            ON CONFLICT (subject_id, url) DO UPDATE SET found_on = excluded.found_on, last_seen = excluded.last_seen
            """,
            (subject_id, link.url, link.found_on, stamp, stamp, folder),
        )
    conn.executemany("UPDATE external_files SET update_available = 1 WHERE id = ?",
                     [(file_id,) for file_id in report.external_updates])


def save_report(conn: sqlite3.Connection, subject_id: int, report: CrawlReport, now: datetime | None = None,
                partial: bool = False) -> None:
    """Save what a download did: pages and documents, removed pages, files on other sites, and when the site
    is checked next (O22: `report.retry` says it). `partial`: only some addresses were read (O18's "Download it
    anyway"): the check's moment and the announced days do not change."""
    now = now or datetime.now()
    stamp = now.isoformat(timespec="seconds")
    # Q8a: in the site's first download nothing is "new on the site": nothing counts as changed lately.
    first = conn.execute("SELECT 1 FROM web_pages WHERE subject_id = ? LIMIT 1", (subject_id,)).fetchone() is None
    with conn:
        for result in report.results:
            if result.status in ("new", "changed", "unchanged"):
                # "ON CONFLICT ... DO UPDATE": add the row, or update it if this address is already known.
                # A page read now brings its links (O17) and whether its lesson lists others (Q8a); a page the
                # site said "not changed" for keeps them. Q8a: the moment it was found new or changed.
                changed = stamp if result.status in ("new", "changed") and not first else None
                conn.execute(
                    """
                    INSERT INTO web_pages (subject_id, url, kind, rel_path, etag, last_modified, fingerprint,
                                           status, note, first_seen, last_checked, links, lists, changed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'ok', ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (subject_id, url) DO UPDATE SET
                        kind = excluded.kind, rel_path = excluded.rel_path, etag = excluded.etag,
                        last_modified = excluded.last_modified, fingerprint = excluded.fingerprint,
                        status = 'ok', note = excluded.note, last_checked = excluded.last_checked,
                        links = COALESCE(excluded.links, web_pages.links),
                        lists = COALESCE(excluded.lists, web_pages.lists),
                        changed_at = COALESCE(excluded.changed_at, web_pages.changed_at)
                    """,
                    (subject_id, result.url, result.kind, result.rel_path, result.etag, result.last_modified,
                     result.fingerprint, result.problem, stamp, stamp,
                     None if result.links is None else json.dumps(result.links),
                     None if result.lists is None else int(result.lists), changed),
                )
                mark_source(conn, subject_id, result.rel_path, gone=False)
            elif result.status == "removed":
                conn.execute(
                    "UPDATE web_pages SET status = 'removed', last_checked = ? WHERE subject_id = ? AND url = ?",
                    (stamp, subject_id, result.url),
                )
                mark_source(conn, subject_id, result.rel_path, gone=True)
        save_external(conn, subject_id, report, stamp, SITE_FOLDER)
        if not partial:
            _plan_next_check(conn, subject_id, report, now)
            if report.mode == "full" and report.stopped in WENT_WELL:
                conn.execute("UPDATE subjects SET full_site_check = ? WHERE id = ?", (stamp, subject_id))
            # Q8b: the map moves on only with a check that went well (else the next one finds it new again).
            if report.site_map is not None and report.stopped in WENT_WELL:
                conn.execute("UPDATE subjects SET site_map = ? WHERE id = ?",
                             (json.dumps(asdict(report.site_map)), subject_id))
    # An announced day of this subject (17d): its website was checked after the moment.
    if report.stopped in WENT_WELL and not partial:
        announced.mark_done(conn, subject_id, "site", now)


def site_map(conn: sqlite3.Connection, subject_id: int) -> SiteMap | None:
    """Q8b: the subject's website map as the last check that went well left it (None: never looked for; its url "":
    the site has none). Q9: a map saved before Q9 has no kind: only maps with dates were used then."""
    row = conn.execute("SELECT site_map FROM subjects WHERE id = ?", (subject_id,)).fetchone()
    try:
        saved = json.loads(row[0]) if row is not None and row[0] else None
    except ValueError:
        return None
    if not isinstance(saved, dict):
        return None
    found = SiteMap(**{field.name: str(saved.get(field.name) or "") for field in fields(SiteMap)})
    if found.url and not found.kind:
        found.kind = "dates"
    return found


def light_check(conn: sqlite3.Connection, subject_id: int, now: datetime | None = None) -> bool:
    """Q8a: may an automatic check of this website be light? Not when its last full check that went well is
    FULL_CHECK_DAYS old (or there was none), nor on an announced day (17d: the user's choice, a full check). A check
    you start yourself is always full."""
    now = now or datetime.now()
    row = conn.execute("SELECT full_site_check FROM subjects WHERE id = ?", (subject_id,)).fetchone()
    if row is None or not row[0] or datetime.fromisoformat(row[0]) <= now - timedelta(days=FULL_CHECK_DAYS):
        return False
    return subject_id not in announced.site_due(conn, now)


def _plan_next_check(conn: sqlite3.Connection, subject_id: int, report: CrawlReport, now: datetime) -> None:
    """O22 and P22: a check that went well, or that you cancelled, counts as done. One that could not read the
    site (no internet for a moment, a server error) is tried again in an hour; when that fails too, at the
    usual time. Inside the caller's transaction."""
    stamp = now.isoformat(timespec="seconds")
    waiting = conn.execute("SELECT site_retry_at FROM subjects WHERE id = ?", (subject_id,)).fetchone()
    if report.stopped in WENT_WELL or report.stopped == "cancelled" or (waiting and waiting[0]):
        conn.execute("UPDATE subjects SET last_site_check = ?, site_retry_at = NULL WHERE id = ?",
                     (stamp, subject_id))
        report.retry = "" if report.stopped in WENT_WELL or report.stopped == "cancelled" else "next"
    else:
        retry_at = (now + timedelta(hours=RETRY_HOURS)).isoformat(timespec="seconds")
        conn.execute("UPDATE subjects SET site_retry_at = ? WHERE id = ?", (retry_at, subject_id))
        report.retry = "hour"


def list_external(conn: sqlite3.Connection, subject_ids: list[int] | None = None) -> list[sqlite3.Row]:
    """Files on other sites (for some subjects, or all)."""
    query = """
        SELECT external_files.id, external_files.url, external_files.found_on, external_files.status,
               external_files.rel_path, external_files.update_available, external_files.folder,
               subjects.name AS subject, COALESCE(subjects.color, 0) AS color
        FROM external_files JOIN subjects ON subjects.id = external_files.subject_id
    """
    parameters: list = []
    if subject_ids is not None:
        query += f" WHERE external_files.subject_id IN ({', '.join('?' for _ in subject_ids)})"
        parameters = list(subject_ids)
    query += " ORDER BY subjects.name COLLATE NOCASE, external_files.url"
    return conn.execute(query, parameters).fetchall()


def count_waiting_external(conn: sqlite3.Connection) -> int:
    """How many files on other sites were not downloaded yet."""
    return conn.execute(
        "SELECT COUNT(*) FROM external_files WHERE status = 'listed' OR update_available = 1"
    ).fetchone()[0]


def mark_external_downloaded(conn, external_id: int, rel_path: str, etag: str, last_modified: str) -> None:
    with conn:
        conn.execute(
            "UPDATE external_files SET status = 'downloaded', rel_path = ?, etag = ?, last_modified = ?,"
            " update_available = 0 WHERE id = ?",
            (rel_path, etag, last_modified, external_id),
        )


def downloaded_external(conn: sqlite3.Connection, subject_id: int,
                        folder: str | None = None) -> list[tuple[int, str, str, str]]:
    """Files already downloaded from other sites (with a `folder`, only those its source's pages link): (id, address,
    ETag, Last-Modified), to ask whether they changed."""
    query = "SELECT id, url, etag, last_modified FROM external_files WHERE subject_id = ? AND status = 'downloaded'"
    rows = (conn.execute(query + " AND folder = ?", (subject_id, folder)) if folder
            else conn.execute(query, (subject_id,)))
    return [(row["id"], row["url"], row["etag"] or "", row["last_modified"] or "") for row in rows]


def due_for_check(conn: sqlite3.Connection, every_hours: float | None, now: datetime | None = None) -> list[sqlite3.Row]:
    """Subjects whose website was not checked for `every_hours` hours (None = never automatically),
    and those with an announced day now (17d: "the slides of week 9 come today")."""
    if every_hours is None:
        return []
    now = now or datetime.now()
    limit = now - timedelta(hours=every_hours)
    announced_today = announced.site_due(conn, now)
    due = []
    for row in subjects_with_sites(conn):
        checked, retry_at = conn.execute("SELECT last_site_check, site_retry_at FROM subjects WHERE id = ?",
                                         (row["id"],)).fetchone()
        if retry_at:
            # O22: a check that could not reach the site is tried again at its moment, not before.
            if datetime.fromisoformat(retry_at) <= now:
                due.append(row)
            continue
        # Never checked, or checked before the limit, or an announced day (not again in the hour after a check
        # that was cancelled or failed twice: the timer would start it every 10 minutes).
        recent = checked is not None and datetime.fromisoformat(checked) > now - timedelta(hours=RETRY_HOURS)
        if (checked is None or datetime.fromisoformat(checked) <= limit
                or (row["id"] in announced_today and not recent)):
            due.append(row)
    return due
