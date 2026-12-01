"""Checks for the database."""
import sqlite3

import pytest

from app import db


def test_new_database_gets_all_tables():
    conn = db.connect(":memory:")
    tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"subjects", "files"} <= tables
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)


def test_opening_again_keeps_your_data(tmp_path):
    path = tmp_path / "study.db"
    conn = db.connect(path)
    with conn:
        conn.execute("INSERT INTO subjects (name) VALUES ('Analyse')")
    conn.close()

    # The upgrade steps must not run a second time or delete anything.
    conn = db.connect(path)
    assert [row["name"] for row in db.list_subjects(conn)] == ["Analyse"]
    conn.close()


def test_a_step_cut_in_the_middle_is_not_half_done(tmp_path, monkeypatch):
    # P3: the second statement of step 2 fails; the first one must not stay, so the step can run again.
    path = tmp_path / "study.db"
    first = db.MIGRATIONS[0]
    monkeypatch.setattr(db, "MIGRATIONS", [first, "ALTER TABLE files ADD COLUMN extra TEXT;\n"
                                                  "ALTER TABLE no_such_table ADD COLUMN other TEXT"])
    with pytest.raises(sqlite3.OperationalError):
        db.connect(path)
    conn = sqlite3.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
    assert "extra" not in {row[1] for row in conn.execute("PRAGMA table_info(files)")}
    conn.close()
    # The step mended, its last statement without a ";".
    monkeypatch.setattr(db, "MIGRATIONS", [first, "ALTER TABLE files ADD COLUMN extra TEXT"])
    conn = db.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
    assert "extra" in {row["name"] for row in conn.execute("PRAGMA table_info(files)")}
    conn.close()


def test_stage_1_database_is_upgraded_without_losing_files(tmp_path, monkeypatch):
    # Make a database like Stage 1 did (only step 1), with one file in it.
    path = tmp_path / "study.db"
    monkeypatch.setattr(db, "MIGRATIONS", db.MIGRATIONS[:1])
    conn = db.connect(path)
    with conn:
        conn.execute("INSERT INTO subjects (name) VALUES ('Analyse')")
        conn.execute(
            "INSERT INTO files (subject_id, rel_path, size, mtime_ns, sha256, event, event_at, first_seen)"
            " VALUES (1, 'Analyse/C1.pdf', 10, 0, 'abc', 'new', '2026-11-07T12:00:00', '2026-11-07T12:00:00')"
        )
    conn.close()

    # Now open it with all steps: step 2 adds the display-name columns.
    monkeypatch.undo()
    conn = db.connect(path)
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(files)")}
    assert {"auto_name", "auto_name_hash", "manual_name"} <= columns
    assert [row["rel_path"] for row in db.list_files(conn)] == ["Analyse/C1.pdf"]
    conn.close()
