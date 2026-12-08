"""Checks for the scanner: it must find new, changed, moved and missing files."""
import os
import shutil

import pytest

from app import db, scanner


@pytest.fixture
def etudes(tmp_path):
    """A fake Etudes folder with one subject (Analyse) and one PDF."""
    (tmp_path / "Analyse").mkdir()
    (tmp_path / "Analyse" / "chap1.pdf").write_bytes(b"chapter one")
    return tmp_path


@pytest.fixture
def conn():
    """A database in memory: fast, and gone after the test."""
    return db.connect(":memory:")


def file_row(conn, rel_path):
    return conn.execute("SELECT * FROM files WHERE rel_path = ?", (rel_path,)).fetchone()


def test_first_scan_finds_the_new_file(conn, etudes):
    result = scanner.scan(conn, etudes)
    assert result.new == ["Analyse/chap1.pdf"]
    assert file_row(conn, "Analyse/chap1.pdf")["event"] == "new"


def test_second_scan_reports_nothing(conn, etudes):
    scanner.scan(conn, etudes)
    result = scanner.scan(conn, etudes)
    assert (result.new, result.changed, result.moved, result.missing) == ([], [], [], [])
    assert result.unchanged == 1


def test_edited_file_is_changed(conn, etudes):
    scanner.scan(conn, etudes)
    (etudes / "Analyse" / "chap1.pdf").write_bytes(b"chapter one, corrected by the teacher")
    result = scanner.scan(conn, etudes)
    assert result.changed == ["Analyse/chap1.pdf"]
    assert file_row(conn, "Analyse/chap1.pdf")["event"] == "changed"


def test_new_date_but_same_content_is_not_a_change(conn, etudes):
    scanner.scan(conn, etudes)
    path = etudes / "Analyse" / "chap1.pdf"
    stat = path.stat()
    # Move the modification time 10 seconds later, without touching the content.
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000_000))
    result = scanner.scan(conn, etudes)
    assert result.changed == []
    assert result.unchanged == 1


def test_renamed_file_is_moved_and_keeps_its_row(conn, etudes):
    scanner.scan(conn, etudes)
    old_id = file_row(conn, "Analyse/chap1.pdf")["id"]
    (etudes / "Analyse" / "chap1.pdf").rename(etudes / "Analyse" / "chapitre1.pdf")
    result = scanner.scan(conn, etudes)
    assert result.moved == [("Analyse/chap1.pdf", "Analyse/chapitre1.pdf")]
    assert result.new == [] and result.missing == []
    assert file_row(conn, "Analyse/chapitre1.pdf")["id"] == old_id


def test_file_moved_to_another_subject(conn, etudes):
    scanner.scan(conn, etudes)
    (etudes / "Physique").mkdir()
    (etudes / "Analyse" / "chap1.pdf").rename(etudes / "Physique" / "chap1.pdf")
    result = scanner.scan(conn, etudes)
    assert result.moved == [("Analyse/chap1.pdf", "Physique/chap1.pdf")]
    subject_id = file_row(conn, "Physique/chap1.pdf")["subject_id"]
    subject = conn.execute("SELECT name FROM subjects WHERE id = ?", (subject_id,)).fetchone()
    assert subject["name"] == "Physique"


def test_deleted_file_is_missing_once_then_new_when_it_comes_back(conn, etudes):
    scanner.scan(conn, etudes)
    path = etudes / "Analyse" / "chap1.pdf"
    content = path.read_bytes()
    path.unlink()
    assert scanner.scan(conn, etudes).missing == ["Analyse/chap1.pdf"]
    assert scanner.scan(conn, etudes).missing == []  # not reported twice
    path.write_bytes(content)
    assert scanner.scan(conn, etudes).new == ["Analyse/chap1.pdf"]


def test_copy_is_a_new_file(conn, etudes):
    scanner.scan(conn, etudes)
    shutil.copy(etudes / "Analyse" / "chap1.pdf", etudes / "Analyse" / "chap1 - copie.pdf")
    result = scanner.scan(conn, etudes)
    assert result.new == ["Analyse/chap1 - copie.pdf"]
    assert result.moved == []


def test_temporary_and_system_files_are_ignored(conn, etudes):
    for name in ["~$cours.docx", "desktop.ini", "Thumbs.db", "page.tmp", "serie.pdf.crdownload", ".cache.pdf"]:
        (etudes / "Analyse" / name).write_bytes(b"x")
    result = scanner.scan(conn, etudes)
    assert result.new == ["Analyse/chap1.pdf"]
    assert result.unsupported == 0


def test_other_file_types_are_counted_but_not_tracked(conn, etudes):
    (etudes / "Analyse" / "code.zip").write_bytes(b"x")
    result = scanner.scan(conn, etudes)
    assert result.unsupported == 1
    assert file_row(conn, "Analyse/code.zip") is None


def test_files_outside_subject_folders_are_counted(conn, etudes):
    (etudes / "loose.pdf").write_bytes(b"x")
    result = scanner.scan(conn, etudes)
    assert result.outside_subjects == 1
    assert result.new == ["Analyse/chap1.pdf"]


def test_files_in_subfolders_belong_to_the_subject(conn, etudes):
    (etudes / "Analyse" / "Semaine 2").mkdir()
    (etudes / "Analyse" / "Semaine 2" / "serie2.pdf").write_bytes(b"serie 2")
    result = scanner.scan(conn, etudes)
    assert result.new == ["Analyse/Semaine 2/serie2.pdf", "Analyse/chap1.pdf"]


def test_subject_folders_come_and_go(conn, etudes):
    (etudes / "Physique").mkdir()
    scanner.scan(conn, etudes)
    assert [row["name"] for row in db.list_subjects(conn)] == ["Analyse", "Physique"]
    (etudes / "Physique").rmdir()
    scanner.scan(conn, etudes)
    assert [row["name"] for row in db.list_subjects(conn)] == ["Analyse"]


def test_missing_etudes_folder_is_created(conn, tmp_path):
    etudes = tmp_path / "Etudes"
    scanner.scan(conn, etudes)
    assert etudes.is_dir()


def test_busy_file_is_skipped_until_next_scan(conn, etudes, monkeypatch):
    # Pretend the file is still being copied: reading it "fails".
    monkeypatch.setattr(scanner, "hash_if_stable", lambda path: None)
    result = scanner.scan(conn, etudes)
    assert result.busy == ["Analyse/chap1.pdf"]
    assert result.new == []

    monkeypatch.undo()  # the copy is finished
    assert scanner.scan(conn, etudes).new == ["Analyse/chap1.pdf"]
