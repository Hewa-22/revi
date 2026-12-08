"""Checks that website downloads really run in the background and report back."""
import time

from PySide6.QtWidgets import QWidget

from app import db
from app.ui.site_download import SiteDownloader
from app.web import sites
from app.web.crawler import CrawlSettings

PAGE = "<html><head><title>Cours</title></head><body><h1>Cours</h1><p>" + "Texte du cours. " * 20 + "</p></body></html>"


def test_downloader_runs_in_the_background_and_gives_the_reports(qapp, tmp_path, course_site):
    course_site.add("/c/", PAGE)
    conn = db.connect(":memory:")
    (tmp_path / "Analyse").mkdir()
    sites.set_start_url(conn, "Analyse", course_site.url + "/c/")
    subject = sites.subject_by_name(conn, "Analyse")

    window = QWidget()
    downloader = SiteDownloader(conn, tmp_path, CrawlSettings(delay_seconds=0), [subject], window)
    results = []
    downloader.finished.connect(results.append)
    downloader.start()

    # The window keeps working while the download runs: we let Qt handle its messages.
    deadline = time.monotonic() + 10
    while not results and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)

    assert results, "the download did not finish in 10 seconds"
    (finished_subject, report), = results[0]
    assert finished_subject["name"] == "Analyse"
    assert [result.rel_path for result in report.results] == ["Site web/index.html"]
    assert (tmp_path / "Analyse" / "Site web" / "index.html").exists()


def test_check_now_shows_a_quiet_check_instead_of_being_ignored(qapp, tmp_path):
    # Review fix: "Check for updates now" did nothing while a quiet check ran in the background.
    conn = db.connect(":memory:")
    for name in ("Analyse", "Info"):
        (tmp_path / name).mkdir()
        sites.set_start_url(conn, name, f"https://s.ch/{name}/")
    analyse, info = sites.subjects_with_sites(conn)
    downloader = SiteDownloader(conn, tmp_path, CrawlSettings(), [analyse], QWidget(), quiet=True)
    downloader.make_visible([analyse, info])
    assert not downloader.quiet                                      # its result window will show
    assert [subject["name"] for subject in downloader.waiting] == ["Analyse", "Info"]  # nothing twice
