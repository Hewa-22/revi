"""Checks for the download result window and the Download buttons."""
import pymupdf
from PySide6.QtWidgets import QFrame, QLabel

from app import db, i18n
from app.ui.crawl_report import CrawlReportDialog, ExternalFilesDialog, ExternalFilesTable, subject_part
from app.ui.two_panes import Hero
from app.web import sites
from app.web.crawler import CrawlReport, CrawlSettings, ExternalLink, PageResult


def part_texts(report: CrawlReport) -> list[str]:
    """C1e: every text of one subject's part of the window, also the addresses under "Show the addresses"."""
    part = subject_part("Analyse", 0, report, CrawlSettings())
    shown = [found.text() for found in part.findChildren(QLabel) if found.text()]
    part.deleteLater()
    return shown


def test_a_subjects_part_says_what_came_and_its_problems(qapp, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "fr")
    report = CrawlReport(
        "https://s.ch/c/",
        results=[
            PageResult("https://s.ch/c/", "page", "new", "Site web/index.html"),
            PageResult("https://s.ch/c/a.html", "page", "new", "Site web/a.html"),
            PageResult("https://s.ch/c/x.pdf", "document", "unchanged", "Site web/x.pdf"),
            PageResult("https://s.ch/c/secret.html", "page", "skipped", problem="robots"),
        ],
    )
    shown = part_texts(report)
    assert "Nouveaux : 2" in shown and "Inchangés : 1" in shown     # the pages' and the documents' tags
    assert any("robots.txt" in text for text in shown) and "https://s.ch/c/secret.html" in "\n".join(shown)


def test_a_subjects_part_says_when_only_the_sites_frame_changed(qapp, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    report = CrawlReport(
        "https://s.ch/c/",
        results=[PageResult("https://s.ch/c/", "page", "unchanged", "Site web/index.html")],
        frame_pages=47, frame_lines=["A09", "A10"] + [f"Ligne {number}" for number in range(8)],
    )
    shown = part_texts(report)
    assert any(text.startswith("On 47 page(s) only the site's frame changed") for text in shown)
    # What is new in the frame is shown (the first lines): a notice may be among them.
    assert any(text.startswith("New in the frame: “A09”, “A10”, “Ligne 0”") and text.endswith("…") for text in shown)
    assert not any("frame" in text for text in part_texts(CrawlReport("https://s.ch/c/")))


def test_unreachable_site_says_so(qapp, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "fr")
    report = CrawlReport("https://s.ch/c/", stopped="unreachable", detail="connexion refusée", retry="hour")
    shown = part_texts(report)
    assert "Le site n'a pas répondu" in shown and "connexion refusée" in shown   # the error under "Show the details"
    assert ("Pas d'internet, ou un problème du côté du site, pour un moment. Il est réessayé dans une heure."
            in shown)


def test_download_button_saves_the_file_and_remembers_it(qapp, tmp_path, other_site, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "fr")
    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "Annexe")
    other_site.add("/annexe.pdf", document.tobytes(), "application/pdf")

    conn = db.connect(":memory:")
    sites.set_start_url(conn, "Analyse", "https://s.ch/c/")
    subject_id = sites.subject_by_name(conn, "Analyse")["id"]
    sites.save_report(conn, subject_id, CrawlReport("https://s.ch/c/", external=[ExternalLink(other_site.url + "/annexe.pdf", "https://s.ch/c/")]))

    table = ExternalFilesTable(conn, tmp_path, CrawlSettings(delay_seconds=0))
    assert other_site.requests == []  # nothing downloaded before the click
    table.download(0)
    table.threads[0].wait(10_000)
    qapp.processEvents()  # deliver the "done" message to the table

    assert other_site.requests == ["/annexe.pdf"]
    assert sites.list_external(conn)[0]["status"] == "downloaded"
    saved = sites.list_external(conn)[0]["rel_path"]
    assert (tmp_path / "Analyse" / saved).exists()


def test_each_subject_in_its_colour_with_coloured_counts(qapp, monkeypatch):
    # H6 (the third round): a header in the subject's colour, the counts as coloured tags (only those that are
    # not 0), the problems in a warning box, and the subject's dot in the files on other sites.
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    conn = db.connect(":memory:")
    sites.set_start_url(conn, "Analyse", "https://s.ch/c/")
    subject_id = sites.subject_by_name(conn, "Analyse")["id"]
    conn.execute("UPDATE subjects SET color = 3 WHERE id = ?", (subject_id,))
    sites.save_report(conn, subject_id, CrawlReport("https://s.ch/c/", external=[
        ExternalLink("https://other.ch/annexe.pdf", "https://s.ch/c/")]))
    report = CrawlReport("https://s.ch/c/", results=[
        PageResult("https://s.ch/c/", "page", "new", "Site web/index.html"),
        PageResult("https://s.ch/c/a.html", "page", "unchanged", "Site web/a.html"),
        PageResult("https://s.ch/c/secret.html", "page", "skipped", problem="robots")])
    dialog = CrawlReportDialog(conn, None, CrawlSettings(), [({"id": subject_id, "name": "Analyse"}, report)], "")
    (part,) = [frame for frame in dialog.findChildren(QFrame) if frame.objectName() == "report:Analyse"]
    (header,) = part.findChildren(Hero)
    assert header.subject_color == 3 and header.heading.text() == "Analyse"
    tags = {tag.text(): tag.property("tone") for tag in part.findChildren(QLabel) if tag.property("role") == "chip"}
    assert tags == {"New: 1": "count_new", "Unchanged: 1": "count_unchanged"}
    assert "none" in [found.text() for found in part.findChildren(QLabel)]     # no documents
    (box,) = [frame for frame in part.findChildren(QFrame) if frame.property("role") == "warning_box"]
    assert "robots.txt" in "".join(found.text() for found in box.findChildren(QLabel))
    assert not dialog.table.item(0, 0).icon().isNull()
    dialog.deleteLater()
    every = ExternalFilesDialog(conn, None, CrawlSettings())
    assert not every.table.item(0, 0).icon().isNull()
    every.deleteLater()
