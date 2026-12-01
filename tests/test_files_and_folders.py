"""Checks for part 5h (stage 3): a copy of a file deleted in the app brings its row back at once (P30), a renamed
subject folder keeps its subject (P31), and a scan whose reading failed for a reason that is not the file's own is
read again at the next start (P32)."""
import json
import os
import shutil
from datetime import datetime

import pymupdf
import pytest

from app import db, deleting, fiche, ocr, ocr_store, scanner
from app.ui.ocr_control import HelperRunner, OcrController
from tests.test_deleting import recycle_bin  # noqa: F401  (pytest uses it: a pretend Recycle Bin)
from tests.test_ocr import LESSON, PretendRunner, scanned_pdf, wait_until

NOW = datetime(2026, 11, 25, 20, 0)


def file_row(conn, rel_path: str):
    return conn.execute("SELECT * FROM files WHERE rel_path = ?", (rel_path,)).fetchone()


# ----- P30: a copy of a file deleted in the app -----

def test_a_copy_of_a_deleted_file_brings_its_row_back_at_once(tmp_path, recycle_bin):  # noqa: F811
    etudes = tmp_path / "Etudes"
    (etudes / "Analyse" / "Site web").mkdir(parents=True)
    (etudes / "Analyse" / "Site web" / "cours1.pdf").write_bytes(b"%PDF cours 1")
    conn = db.connect(":memory:")
    scanner.scan(conn, etudes)
    lecture = file_row(conn, "Analyse/Site web/cours1.pdf")["id"]
    subject = lecture_subject = file_row(conn, "Analyse/Site web/cours1.pdf")["subject_id"]
    with conn:
        conn.execute("INSERT INTO reading (file_id, page, read_at) VALUES (?, 7, ?)", (lecture, NOW.isoformat()))
        conn.execute("INSERT INTO notes (file_id, section_id, text, updated_at) VALUES (?, 0, 'mine', ?)",
                     (lecture, NOW.isoformat()))
        conn.execute("INSERT INTO web_pages (subject_id, url, kind, rel_path, status, first_seen, last_checked)"
                     " VALUES (?, 'https://example.org/cours1.pdf', 'document', 'Site web/cours1.pdf', 'ok', ?, ?)",
                     (subject, NOW.isoformat(), NOW.isoformat()))
    assert deleting.delete_file(conn, etudes, lecture, NOW) and deleting.count(conn) == 1
    # You put a copy of it in another folder (from your downloads, say).
    (etudes / "Analyse" / "Mes copies").mkdir()
    shutil.copy(next(path for path in recycle_bin.iterdir() if path.name.startswith("$R")),
                etudes / "Analyse" / "Mes copies" / "cours 1.pdf")

    result = scanner.scan(conn, etudes)
    assert result.moved == [("Analyse/Site web/cours1.pdf", "Analyse/Mes copies/cours 1.pdf")]
    row, = db.list_files(conn)   # shown at once, not after a second search
    assert row["id"] == lecture and file_row(conn, "Analyse/Mes copies/cours 1.pdf")["subject_id"] == lecture_subject
    assert deleting.count(conn) == 0 and deleting.deleted(conn) == []
    assert conn.execute("SELECT page FROM reading WHERE file_id = ?", (lecture,)).fetchone()["page"] == 7
    assert conn.execute("SELECT text FROM notes WHERE file_id = ?", (lecture,)).fetchone()["text"] == "mine"
    # The website's copy you deleted is still not downloaded again.
    assert conn.execute("SELECT status FROM web_pages").fetchone()["status"] == "deleted"
    assert scanner.scan(conn, etudes).moved == [] and len(db.list_files(conn)) == 1


# ----- P31: a renamed subject folder -----

def subject_named(conn, name: str):
    return conn.execute("SELECT * FROM subjects WHERE name = ?", (name,)).fetchone()


@pytest.fixture
def electronique(tmp_path):
    """A subject with two files, a colour, a website, a school course, your own date and a mark part."""
    etudes = tmp_path / "Etudes"
    (etudes / "Electronique" / "TP").mkdir(parents=True)
    (etudes / "Electronique" / "cours1.pdf").write_bytes(b"%PDF cours 1")
    (etudes / "Electronique" / "TP" / "tp1.pdf").write_bytes(b"%PDF tp 1")
    conn = db.connect(":memory:")
    scanner.scan(conn, etudes)
    subject = subject_named(conn, "Electronique")["id"]
    with conn:
        conn.execute("UPDATE subjects SET color = 3, start_url = 'https://example.org/elec/' WHERE id = ?", (subject,))
        conn.execute("INSERT INTO calendar_courses (course, subject_id, confirmed, seen_at) VALUES ('ELEC1', ?, 1, ?)",
                     (subject, NOW.isoformat()))
        conn.execute("INSERT INTO own_deadlines (subject_id, title, kind, due_date, made_at)"
                     " VALUES (?, 'Examen 1', 'examen', '2026-12-10', ?)", (subject, NOW.isoformat()))
        conn.execute("INSERT INTO mark_parts (subject_id, name, weight) VALUES (?, 'Examen', 60)", (subject,))
    return conn, etudes, subject


def test_a_renamed_subject_folder_keeps_everything(electronique):
    conn, etudes, subject = electronique
    files = {row["rel_path"].split("/", 1)[1]: row["id"] for row in db.list_files(conn)}
    (etudes / "Electronique").rename(etudes / "Électronique 1")
    (etudes / "Électronique 1" / "cours2.pdf").write_bytes(b"%PDF cours 2")   # a new file came with it

    result = scanner.scan(conn, etudes)
    assert result.renamed_subjects == [("Electronique", "Électronique 1")]
    assert result.moved == [] and result.missing == [] and result.new == ["Électronique 1/cours2.pdf"]
    row = subject_named(conn, "Électronique 1")
    assert (row["id"], row["active"], row["color"], row["start_url"]) == (subject, 1, 3, "https://example.org/elec/")
    assert subject_named(conn, "Electronique") is None
    assert [row["name"] for row in db.list_subjects(conn)] == ["Électronique 1"]
    for inner, file_id in files.items():   # the same rows, at their new place
        assert file_row(conn, f"Électronique 1/{inner}")["id"] == file_id
    for table in ("calendar_courses", "own_deadlines", "mark_parts"):
        assert conn.execute(f"SELECT subject_id FROM {table}").fetchone()["subject_id"] == subject
    assert scanner.scan(conn, etudes).renamed_subjects == []


def test_the_window_says_it_and_its_subject_page_follows(qapp, electronique, monkeypatch):
    from app import i18n
    from app.ui.main_window import MainWindow

    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    conn, etudes, subject = electronique
    window = MainWindow(conn, etudes)
    window.subject_page.show_subject("Electronique")
    (etudes / "Electronique").rename(etudes / "Elec")
    window.show_scan_result(scanner.scan(conn, etudes))
    assert "“Electronique” is now called “Elec”" in window.summary_label.text()
    assert window.subject_page.subject == "Elec" and window.subject_page.subject_id == subject
    window.close()
    window.deleteLater()


def test_a_new_folder_without_all_the_files_is_a_new_subject(electronique):
    conn, etudes, subject = electronique
    (etudes / "Electronique").rename(etudes / "Elec")
    (etudes / "Elec" / "TP" / "tp1.pdf").unlink()   # one file of the subject is not in it
    result = scanner.scan(conn, etudes)
    assert result.renamed_subjects == []
    assert subject_named(conn, "Electronique")["active"] == 0 and subject_named(conn, "Elec")["id"] != subject


def test_a_changed_file_or_two_folders_are_no_rename(electronique):
    conn, etudes, subject = electronique
    # Copied into two new folders: which one is the subject cannot be told.
    shutil.copytree(etudes / "Electronique", etudes / "Elec A", copy_function=shutil.copy2)
    (etudes / "Electronique").rename(etudes / "Elec B")
    assert scanner.scan(conn, etudes).renamed_subjects == []
    assert subject_named(conn, "Electronique")["active"] == 0


def test_a_file_written_again_is_no_rename(electronique):
    conn, etudes, _subject = electronique
    (etudes / "Electronique").rename(etudes / "Elec")
    path = etudes / "Elec" / "cours1.pdf"
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000_000))   # its time changed
    assert scanner.scan(conn, etudes).renamed_subjects == []


def test_the_fiche_takes_the_new_name(electronique):
    conn, etudes, subject = electronique
    old = etudes / fiche.fiche_rel_path("Electronique")
    old.write_bytes(b"%PDF the fiche")
    with conn:
        conn.execute("INSERT INTO generated_files (subject_id, rel_path, kind, sha256, created_at)"
                     " VALUES (?, ?, 'fiche', ?, ?)", (subject, fiche.fiche_rel_path("Electronique"),
                                                       scanner.file_hash(old), NOW.isoformat()))
        conn.execute("INSERT INTO fiches (subject_id, built_at, snapshot, changes) VALUES (?, ?, ?, '[\"x\"]')",
                     (subject, NOW.isoformat(), json.dumps({"version": 2, "look": ["en", True], "data": {}})))
    (etudes / "Electronique").rename(etudes / "Elec")
    result = scanner.scan(conn, etudes)
    assert result.renamed_subjects == [("Electronique", "Elec")] and result.new == []
    assert (etudes / fiche.fiche_rel_path("Elec")).read_bytes() == b"%PDF the fiche"
    assert conn.execute("SELECT rel_path FROM generated_files").fetchone()["rel_path"] == fiche.fiche_rel_path("Elec")
    snapshot = json.loads(conn.execute("SELECT snapshot FROM fiches").fetchone()["snapshot"])
    assert snapshot["look"] is None and snapshot["data"] == {}   # built again with the new name, its box kept


# ----- P32: a scan's reading tried again -----

def test_only_the_files_own_problems_are_failed(tmp_path, monkeypatch):
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"not a pdf at all")
    assert ocr.read_file(broken, recognize=lambda _picture: LESSON).status == "failed"
    locked = scanned_pdf(tmp_path / "scan.pdf", 1)
    real_open = open

    def in_use(path, *args, **kwargs):
        if str(path) == str(locked):
            raise PermissionError(13, "The process cannot access the file because it is being used")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", in_use)
    result = ocr.read_file(locked, recognize=lambda _picture: LESSON)
    assert result.status == "later" and "PermissionError" in result.note
    monkeypatch.undo()

    def windows_stopped(_picture):
        raise OSError("the device is not ready")

    assert ocr.read_file(locked, recognize=windows_stopped).status == "later"


def test_a_broken_page_is_the_files_own_problem(tmp_path, monkeypatch):
    path = scanned_pdf(tmp_path / "scan.pdf", 1)

    def broken(*args, **kwargs):
        raise pymupdf.mupdf.FzErrorFormat("syntax error in content stream")

    monkeypatch.setattr(pymupdf.Page, "get_pixmap", broken)
    assert ocr.read_file(path, recognize=lambda _picture: LESSON).status == "failed"


def test_no_answer_from_the_small_program_is_read_again_later(tmp_path, monkeypatch):
    from app.ui import ocr_control

    class Silent:
        returncode = 1

        def __init__(self, *args, **kwargs):
            pass

        def communicate(self, timeout=None):
            if timeout is not None:
                raise ocr_control.subprocess.TimeoutExpired("python", timeout)
            return b"", b""

        def kill(self):
            pass

    monkeypatch.setattr(ocr_control.subprocess, "Popen", Silent)
    assert HelperRunner()(tmp_path / "scan.pdf")["status"] == "later"


def test_a_scan_not_read_now_is_read_at_the_next_start(qapp, tmp_path):
    (tmp_path / "Analyse").mkdir()
    scanned_pdf(tmp_path / "Analyse" / "scan_0001.pdf", 1)
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    runner = PretendRunner({"status": "later", "note": "PermissionError: in use"})
    control = OcrController(conn, tmp_path, runner=runner)
    finished = []
    control.finished.connect(lambda: finished.append(True))
    control.start()
    wait_until(qapp, lambda: finished)
    sha256 = conn.execute("SELECT sha256 FROM files").fetchone()["sha256"]
    assert ocr_store.result_for(conn, sha256) is None   # nothing kept
    control.start()
    assert runner.read == ["scan_0001.pdf"] and control.thread is None   # not again in this run
    # The next start: read again, and now it works.
    runner = PretendRunner({"status": "ok", "text": "=== Page 1 ===\n" + LESSON, "pages": 1, "language": "fr-FR"})
    control = OcrController(conn, tmp_path, runner=runner)
    finished.clear()
    control.finished.connect(lambda: finished.append(True))
    control.start()
    wait_until(qapp, lambda: finished)
    assert runner.read == ["scan_0001.pdf"] and ocr_store.result_for(conn, sha256)["status"] == "ok"
