"""Checks for the delete buttons (asked on 2026-11-18): a file or a subject goes to the Recycle Bin
(here a pretend one in the test's folder: never the real one), its data stays hidden and comes back
with it, a downloaded file is not downloaded again while it is deleted, and "Deleted (N)" restores."""
import shutil
from datetime import datetime
from itertools import count

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from app import cyberlearn, db, deleting, scanner
from app.ui.main_window import PAGE_FILES, MainWindow
from app.ui.week_cards import DocumentCard
from app.web import crawler, moodle, sites
from tests.test_cyberlearn_files import pretend_moodle, reader_for
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

NOW = datetime(2026, 11, 18, 21, 0)
FAST = crawler.CrawlSettings(delay_seconds=0)


@pytest.fixture
def recycle_bin(tmp_path, monkeypatch):
    """A pretend Recycle Bin: "$R…" items with their "$I…" notes, like Windows'."""
    folder = tmp_path / "bin"
    folder.mkdir()
    numbers = count(1)

    def to_bin(path):
        number = next(numbers)
        inside = folder / f"$R{number:06d}{path.suffix if path.is_file() else ''}"
        shutil.move(str(path), str(inside))
        (folder / ("$I" + inside.name[2:])).write_text("note", encoding="utf-8")
        return str(inside)

    monkeypatch.setattr(deleting, "move_to_trash", to_bin)
    return folder


def file_id(conn, rel_path: str) -> int:
    return conn.execute("SELECT id FROM files WHERE rel_path = ?", (rel_path,)).fetchone()["id"]


def test_a_file_goes_to_the_bin_and_comes_back_with_its_data(tmp_path, recycle_bin):
    etudes = tmp_path / "Etudes"
    (etudes / "Analyse").mkdir(parents=True)
    (etudes / "Analyse" / "cours1.pdf").write_bytes(b"%PDF cours 1")
    conn = db.connect(":memory:")
    scanner.scan(conn, etudes)
    lecture = file_id(conn, "Analyse/cours1.pdf")
    conn.execute("UPDATE files SET ai_name = 'Cours 1 - Limites' WHERE id = ?", (lecture,))
    assert deleting.delete_file(conn, etudes, lecture, NOW)
    assert not (etudes / "Analyse" / "cours1.pdf").exists() and len(list(recycle_bin.iterdir())) == 2
    assert db.list_files(conn) == [] and deleting.count(conn) == 1
    item, = deleting.deleted(conn)
    assert (item.kind, item.name, item.subject) == ("file", "cours1.pdf", "Analyse")
    scanner.scan(conn, etudes)                                        # still deleted, still hidden
    assert deleting.count(conn) == 1
    assert deleting.restore_file(conn, etudes, lecture) == "restored"
    assert (etudes / "Analyse" / "cours1.pdf").exists() and list(recycle_bin.iterdir()) == []
    result = scanner.scan(conn, etudes)
    assert result.new == ["Analyse/cours1.pdf"] and deleting.count(conn) == 0
    row, = db.list_files(conn)
    assert row["id"] == lecture and row["display_name"] == "Cours 1 - Limites"   # the same row: its data is back
    # The bin was emptied: a file of your own cannot come back, and it leaves the list.
    assert deleting.delete_file(conn, etudes, lecture, NOW)
    for path in recycle_bin.iterdir():
        path.unlink()
    assert deleting.restore_file(conn, etudes, lecture) == "gone" and deleting.count(conn) == 0


def test_a_subject_goes_to_the_bin_and_comes_back(tmp_path, recycle_bin):
    etudes = tmp_path / "Etudes"
    (etudes / "Physique" / "TP").mkdir(parents=True)
    (etudes / "Physique" / "TP" / "tp1.pdf").write_bytes(b"%PDF tp1")
    (etudes / "Physique" / "cours.pdf").write_bytes(b"%PDF cours")
    conn = db.connect(":memory:")
    scanner.scan(conn, etudes)
    subject = sites.subject_by_name(conn, "Physique")["id"]
    assert deleting.delete_subject(conn, etudes, subject, NOW)
    assert not (etudes / "Physique").exists() and db.list_subjects(conn) == [] and db.list_files(conn) == []
    scanner.scan(conn, etudes)
    item, = deleting.deleted(conn)
    assert (item.kind, item.name) == ("subject", "Physique")
    # You put it back yourself (Windows' Recycle Bin → Restore): the next search sees it.
    shutil.move(str(next(path for path in recycle_bin.iterdir() if path.name.startswith("$R"))),
                str(etudes / "Physique"))
    scanner.scan(conn, etudes)
    assert deleting.count(conn) == 0 and [row["name"] for row in db.list_subjects(conn)] == ["Physique"]
    assert len(db.list_files(conn)) == 2
    # A subject with a website whose copy left the bin: an empty folder, filled by the next update.
    sites.set_start_url(conn, "Physique", "https://example.org/physique/")
    assert deleting.delete_subject(conn, etudes, subject, NOW)
    for path in recycle_bin.iterdir():
        shutil.rmtree(path) if path.is_dir() else path.unlink()
    assert deleting.restore_subject(conn, etudes, subject) == "download" and (etudes / "Physique").is_dir()


def test_a_deleted_website_file_is_not_downloaded_again(tmp_path, recycle_bin, course_site):
    page = '<html><head><title>Cours</title></head><body><h1>Cours</h1><p>' + "Texte. " * 50 + \
           '<a href="td1.pdf">TD 1</a></p></body></html>'
    course_site.add("/c/", page)
    course_site.add("/c/td1.pdf", b"%PDF td1", "application/pdf")
    etudes = tmp_path / "Etudes"
    (etudes / "Analyse").mkdir(parents=True)
    conn = db.connect(":memory:")
    sites.set_start_url(conn, "Analyse", course_site.url + "/c/")
    subject = sites.subject_by_name(conn, "Analyse")["id"]

    def download() -> crawler.CrawlReport:
        report = crawler.crawl(etudes / "Analyse", course_site.url + "/c/", sites.known_pages(conn, subject), FAST,
                               deleted=sites.deleted_urls(conn, subject))
        sites.save_report(conn, subject, report, NOW)
        scanner.scan(conn, etudes)
        return report

    download()
    td1 = file_id(conn, "Analyse/Site web/td1.pdf")
    assert deleting.delete_file(conn, etudes, td1, NOW)
    course_site.requests.clear()
    download()
    assert "/c/td1.pdf" not in course_site.requests and not (etudes / "Analyse/Site web/td1.pdf").exists()
    item, = deleting.deleted(conn)
    assert (item.kind, item.name) == ("file", "Site web/td1.pdf")
    # Its copy left the Recycle Bin: "Restore" brings it back with the next update.
    for path in recycle_bin.iterdir():
        path.unlink()
    assert deleting.restore_file(conn, etudes, td1) == "download"
    download()
    assert (etudes / "Analyse/Site web/td1.pdf").exists()
    assert file_id(conn, "Analyse/Site web/td1.pdf") == td1          # the same row: its data is back
    # A deleted page is read for its links only: never saved again.
    index = file_id(conn, "Analyse/Site web/index.html")
    assert deleting.delete_file(conn, etudes, index, NOW)
    course_site.requests.clear()
    download()
    assert "/c/" in course_site.requests and not (etudes / "Analyse/Site web/index.html").exists()


def test_a_deleted_cyberlearn_file_is_not_downloaded_again(tmp_path, recycle_bin, course_site, other_site):
    pretend_moodle(course_site, other_site)
    etudes = tmp_path / "Etudes"
    (etudes / "Web").mkdir(parents=True)
    conn = db.connect(":memory:")
    scanner.scan(conn, etudes)
    web = sites.subject_by_name(conn, "Web")["id"]

    def download() -> moodle.CourseReport:
        report = moodle.download_course(etudes / "Web", reader_for(course_site), 7, "TI",
                                        cyberlearn.known_files(conn, web, 7), cyberlearn.used_paths(conn, web))
        cyberlearn.save_files(conn, web, 7, report, NOW)
        scanner.scan(conn, etudes)
        return report

    download()
    lecture = file_id(conn, "Web/Cyberlearn/Généralités/Cours 1.pdf")
    assert deleting.delete_file(conn, etudes, lecture, NOW)
    course_site.requests.clear()
    report = download()
    assert not [path for path in course_site.requests if "/mod_resource/content/" in path]
    assert not (etudes / "Web/Cyberlearn/Généralités/Cours 1.pdf").exists()
    assert "removed" not in {result.status for result in report.results}
    assert conn.execute("SELECT status FROM cyberlearn_files WHERE item_key = 'resource:101'").fetchone()[0] == "deleted"


def test_the_delete_buttons_and_the_deleted_window(qapp, tmp_path, recycle_bin):
    etudes = tmp_path / "Etudes"
    (etudes / "Analyse").mkdir(parents=True)
    (etudes / "Analyse" / "cours1.pdf").write_bytes(b"%PDF cours 1")
    (etudes / "Physique").mkdir()
    (etudes / "Physique" / "tp1.pdf").write_bytes(b"%PDF tp1")
    conn = db.connect(":memory:")
    scanner.scan(conn, etudes)
    window = MainWindow(conn, etudes)
    MADE.append(window)
    asked, done = [], []
    window.confirm = lambda title, text: asked.append(title) or len(asked) > 1   # the first answer: Cancel
    window.show_done = done.append
    window.refresh()
    card_button = window.findChild(QPushButton, "delete_subject:Physique")
    card_button.click()                                   # "Cancel": nothing happens
    assert (etudes / "Physique").exists() and window.deleted_button.isHidden()
    card_button.click()
    assert not (etudes / "Physique").exists() and done[-1] == "“Physique” went to the Recycle Bin"
    assert not window.deleted_button.isHidden() and window.deleted_button.text() == "Deleted (1)"
    # The subject page's own button, and a file card's button.
    window.show_subject("Analyse")
    QApplication.processEvents()
    rows = [row for row in window.subject_page.findChildren(DocumentCard) if row.isVisibleTo(window.subject_page)]
    assert window.subject_page.findChild(QPushButton, "delete_subject") is not None and len(rows) == 1
    rows[0].findChild(QPushButton, "row_delete").click()   # its buttons show under the mouse
    assert not (etudes / "Analyse" / "cours1.pdf").exists() and window.deleted_button.text() == "Deleted (2)"
    # The Files page: no file chosen, no Delete.
    window.show_page(PAGE_FILES)
    assert not window.delete_file_button.isEnabled()

    def restore_all(dialog) -> None:
        for button in [button for button in dialog.table.findChildren(QPushButton) if button.objectName().startswith("restore:")]:
            button.click()
        labels = [label.text() for label in dialog.table.findChildren(QLabel) if label.objectName().startswith("restored:")]
        assert labels == ["Restored ✓", "Restored ✓"]

    window.show_deleted_window = restore_all
    window.show_deleted()
    scanner.scan(conn, etudes)
    window.refresh()
    assert (etudes / "Physique" / "tp1.pdf").exists() and (etudes / "Analyse" / "cours1.pdf").exists()
    assert window.deleted_button.isHidden() and len(db.list_files(conn)) == 2
    window.close()


def test_a_place_the_bin_did_not_give_is_never_moved_back(tmp_path):
    # P6: Qt gives "" when Windows does not say where the item went, and Path("") is "." (the working folder).
    target = tmp_path / "Etudes" / "Analyse" / "cours1.pdf"
    assert deleting.trash_place("", target) == ""
    assert deleting.trash_place(str(target), target) == ""
    inside = r"C:\$Recycle.Bin\S-1-5-21\$RAB12CD.pdf"
    assert deleting.trash_place(inside, target) == inside
    (tmp_path / "cours1.pdf").write_bytes(b"%PDF")
    for place in (".", "$R000001.pdf", str(tmp_path / "cours1.pdf"), str(tmp_path)):
        assert not deleting.put_back(place, target)
    assert not target.parent.exists() and (tmp_path / "cours1.pdf").exists()   # nothing was moved
