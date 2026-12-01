"""Checks for remembering course websites in the database."""
from app import db
from app.web import sites
from app.web.crawler import CrawlReport, ExternalLink, PageResult


def test_start_url_creates_the_subject_if_needed():
    conn = db.connect(":memory:")
    sites.set_start_url(conn, "Analyse", "https://s.ch/cours/analyse/")
    assert [(row["name"], row["start_url"]) for row in sites.subjects_with_sites(conn)] == [
        ("Analyse", "https://s.ch/cours/analyse/")
    ]
    sites.set_start_url(conn, "Analyse", None)
    assert sites.subjects_with_sites(conn) == []


def test_report_is_saved_and_known_next_time():
    conn = db.connect(":memory:")
    sites.set_start_url(conn, "Analyse", "https://s.ch/c/")
    subject_id = sites.subject_by_name(conn, "Analyse")["id"]
    report = CrawlReport(
        "https://s.ch/c/",
        results=[
            PageResult("https://s.ch/c/", "page", "new", "Site web/index.html", '"e1"', "", "f1"),
            PageResult("https://s.ch/c/x.pdf", "document", "new", "Site web/x.pdf", "", "", "f2"),
            PageResult("https://s.ch/c/secret.html", "page", "skipped", problem="robots"),
        ],
        external=[ExternalLink("https://other.ch/a.pdf", "https://s.ch/c/")],
    )
    sites.save_report(conn, subject_id, report)

    known = sites.known_pages(conn, subject_id)
    assert set(known) == {"https://s.ch/c/", "https://s.ch/c/x.pdf"}  # skipped pages are not kept
    assert known["https://s.ch/c/"].etag == '"e1"'

    # Next time the PDF is gone from the site: it is not "known" any more.
    gone = CrawlReport("https://s.ch/c/", results=[PageResult("https://s.ch/c/x.pdf", "document", "removed", "Site web/x.pdf")])
    sites.save_report(conn, subject_id, gone)
    assert set(sites.known_pages(conn, subject_id)) == {"https://s.ch/c/"}


def test_files_on_other_sites_wait_for_your_click():
    conn = db.connect(":memory:")
    sites.set_start_url(conn, "Analyse", "https://s.ch/c/")
    subject_id = sites.subject_by_name(conn, "Analyse")["id"]
    report = CrawlReport("https://s.ch/c/", external=[ExternalLink("https://other.ch/a.pdf", "https://s.ch/c/")])
    sites.save_report(conn, subject_id, report)
    sites.save_report(conn, subject_id, report)  # found again: still one row
    assert sites.count_waiting_external(conn) == 1

    row = sites.list_external(conn)[0]
    assert (row["subject"], row["status"]) == ("Analyse", "listed")
    sites.mark_external_downloaded(conn, row["id"], "Site web/Autres sites/other.ch/a.pdf", '"e"', "")
    assert sites.count_waiting_external(conn) == 0
    assert sites.list_external(conn, [subject_id])[0]["status"] == "downloaded"
