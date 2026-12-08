"""Checks for K22: a website that renames its files. The new file is a new version of the old one: one row, its
analysis and progress kept when the text is nearly the same, the old copy to a pretend Recycle Bin."""
import shutil
from datetime import datetime
from pathlib import Path

import pymupdf

from app import analysis_store, db, scanner, versions

FOLDER = "Web/Site web/files"
NOW = datetime(2026, 11, 21, 10, 0)
LESSON = [f"Ligne {number} du cours sur le routage, avec ses explications" for number in range(40)]


def make_pdf(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    document = pymupdf.open()
    for start in range(0, len(lines), 20):
        page = document.new_page()
        for number, line in enumerate(lines[start:start + 20]):
            page.insert_text((72, 72 + 16 * number), line, fontsize=10)
    document.save(path)


def site(tmp_path: Path, files: dict[str, tuple[list[str], str]]) -> tuple:
    """Files of one website folder: {name: (its lines, "removed" or "ok")}; the removed ones are older."""
    for name, (lines, _status) in files.items():
        make_pdf(tmp_path / FOLDER / name, lines)
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    analysis_store.measure(conn, tmp_path, analysis_store.file_rows(conn))
    subject = conn.execute("SELECT id FROM subjects WHERE name = 'Web'").fetchone()[0]
    with conn:
        for name, (_lines, status) in files.items():
            rel_path = f"{FOLDER}/{name}"
            if status == "removed":   # seen two days earlier, analyzed, studied
                conn.execute("UPDATE files SET first_seen = '2026-11-18T15:00:00', analysis = 'done',"
                             " analysis_hash = sha256, analysis_provider = 'claude', studied_before = '2026-11-18'"
                             " WHERE rel_path = ?", (rel_path,))
                conn.execute("INSERT INTO analyses (sha256, provider, model, result, created_at) SELECT sha256,"
                             " 'claude', 'sonnet', '{}', '2026-11-18' FROM files WHERE rel_path = ?", (rel_path,))
            conn.execute("INSERT INTO web_pages (subject_id, url, kind, rel_path, status, first_seen, last_checked)"
                         " VALUES (?, ?, 'document', ?, ?, '2026-11-18', '2026-11-20')",
                         (subject, f"https://site.ch/files/{name}", rel_path.split("/", 1)[1], status))
    return conn, subject


def bin_of(tmp_path: Path) -> tuple[Path, callable]:
    """A pretend Recycle Bin (no test may use the real one)."""
    recycle = tmp_path.parent / f"{tmp_path.name}-bin"
    recycle.mkdir(exist_ok=True)

    def trash(path: Path) -> str:
        target = recycle / path.name
        shutil.move(str(path), str(target))
        return str(target)
    return recycle, trash


def row_of(conn, rel_path: str):
    return conn.execute("SELECT * FROM files WHERE rel_path = ?", (rel_path,)).fetchone()


def state(conn, file_id: int) -> str:
    return analysis_store.state_of(analysis_store.file_rows(conn, [file_id])[0], "claude")


def test_a_renamed_file_is_a_new_version_of_the_old_one(tmp_path):
    changed = [f"Tout autre chose, ligne {number}" for number in range(40)]
    etudes = tmp_path / "Etudes"
    conn, _subject = site(etudes, {
        "semaine-4-a0d7a061.pdf": (LESSON, "removed"),
        "semaine-4_Rb0UahkZSv.pdf": (LESSON + ["Une ligne de plus"], "ok"),          # nearly the same
        "semaine-1-b29870a3.pdf": (LESSON[:30], "removed"),
        "semaine-1_erOJDzZTNw.pdf": (LESSON[:30], "ok"),       # no digit: its folder's shape says it is random
        "semaine-5-2ef04e3e.pdf": (LESSON, "removed"),
        "semaine-5_gBDoCh7GFV.pdf": (changed, "ok"),           # another text: a version to analyze again
        "semaine-11_s4WP6Ltk0v.pdf": (LESSON[:10], "ok"),      # really new
    })
    old = row_of(conn, f"{FOLDER}/semaine-4-a0d7a061.pdf")
    new_id = row_of(conn, f"{FOLDER}/semaine-4_Rb0UahkZSv.pdf")["id"]
    section = conn.execute("INSERT INTO sections (file_id, position, title_fr) VALUES (?, 1, 'Routage')",
                           (old["id"],)).lastrowid
    conn.execute("INSERT INTO study_log (section_id, seconds, how, logged_at) VALUES (?, 600, 'read',"
                 " '2026-11-19T20:00:00')", (section,))
    recycle, trash = bin_of(etudes)
    joined = versions.join_renamed(conn, etudes, NOW, trash)
    assert sorted(new for _old, new in joined) == [f"{FOLDER}/semaine-1_erOJDzZTNw.pdf",
                                                   f"{FOLDER}/semaine-4_Rb0UahkZSv.pdf",
                                                   f"{FOLDER}/semaine-5_gBDoCh7GFV.pdf"]
    # One row: the old one, at the new file, with its analysis, its progress and its "studied before".
    row = row_of(conn, f"{FOLDER}/semaine-4_Rb0UahkZSv.pdf")
    assert row["id"] == old["id"] and conn.execute("SELECT 1 FROM files WHERE id = ?", (new_id,)).fetchone() is None
    assert state(conn, old["id"]) == "done" and row["analysis_note"] == "kept" and row["studied_before"]
    assert conn.execute("SELECT COUNT(*) FROM study_log WHERE section_id = ?", (section,)).fetchone()[0] == 1
    assert state(conn, row_of(conn, f"{FOLDER}/semaine-1_erOJDzZTNw.pdf")["id"]) == "done"
    assert state(conn, row_of(conn, f"{FOLDER}/semaine-5_gBDoCh7GFV.pdf")["id"]) == "waiting"
    assert state(conn, row_of(conn, f"{FOLDER}/semaine-11_s4WP6Ltk0v.pdf")["id"]) == "waiting"
    # The old copies are in the (pretend) Recycle Bin; their addresses are forgotten.
    assert sorted(path.name for path in recycle.iterdir()) == ["semaine-1-b29870a3.pdf", "semaine-4-a0d7a061.pdf",
                                                               "semaine-5-2ef04e3e.pdf"]
    assert conn.execute("SELECT COUNT(*) FROM web_pages WHERE status = 'removed'").fetchone()[0] == 0
    # Done once: nothing to join again, and the next search finds nothing new or missing.
    assert versions.join_renamed(conn, etudes, NOW, trash) == []
    result = scanner.scan(conn, etudes)
    assert result.new == [] and result.missing == [] and result.changed == []


def test_a_new_copy_with_something_of_yours_is_left_apart(tmp_path):
    etudes = tmp_path / "Etudes"
    conn, _subject = site(etudes, {
        "semaine-4-a0d7a061.pdf": (LESSON, "removed"),
        "semaine-4_Rb0UahkZSv.pdf": (LESSON, "ok"),
        "semaine-2_4C4G7GIvDT.pdf": (LESSON[:5], "ok"),
    })
    new = row_of(conn, f"{FOLDER}/semaine-4_Rb0UahkZSv.pdf")
    conn.execute("INSERT INTO reading (file_id, page, read_at) VALUES (?, 3, '2026-11-20T23:00:00')", (new["id"],))
    recycle, trash = bin_of(etudes)
    assert versions.join_renamed(conn, etudes, NOW, trash) == []
    assert not list(recycle.iterdir()) and row_of(conn, f"{FOLDER}/semaine-4-a0d7a061.pdf") is not None


def test_texts_alike():
    assert versions.alike("a\nb\nc", "a\nb\nc") == 1.0
    assert versions.alike("a\nb\nc\nd", "a\nb\nc\ne") == 0.75
    assert versions.alike("a", "b") == 0.0
