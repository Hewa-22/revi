"""Checks for part 5d (stage 2): O17, a page's links are remembered, so a site that renamed its files gives no false
"not found"; O18, the problems of a download grouped by kind and said in plain words, with "Download it anyway" for
what was too big (websites, files on other sites, Cyberlearn); O22 and P22, a check that could not read the site
(no answer, a server error) is tried again in an hour. Against small web sites on this PC (no internet)."""
from datetime import datetime, timedelta

from PySide6.QtWidgets import QLabel, QPushButton

from app import cyberlearn, db, i18n
from app.config import load_config
from app.ui.crawl_report import ExternalFilesTable, TroubleBox, troubles
from app.ui.login_control import Session
from app.ui.main_window import MainWindow
from app.ui.site_download import AnywayDownload
from app.web import crawler, moodle, sites
from app.web.crawler import CrawlReport, CrawlSettings, ExternalLink, PageResult
from tests.test_crawler import FAST, page, pdf_bytes
from tests.test_cyberlearn_files import COOKIE, pretend_moodle, reader_for
from tests.test_planner import add_subject
from tests.test_study import wait_until
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

NOW = datetime(2026, 11, 25, 10, 0)
LESSON = "<p>" + "Le cours de la semaine, avec ses exemples. " * 8 + "</p>"
BIG = b"%PDF-1.4 " + b"x" * (1024 * 1024 + 100)    # a little more than 1 MB
SMALL_FILES = CrawlSettings(delay_seconds=0, max_pages=50, max_file_mb=1)


def website(conn, url: str) -> int:
    sites.set_start_url(conn, "Info", url)
    return sites.subject_by_name(conn, "Info")["id"]


def check(conn, folder, start: str, subject_id: int, now: datetime = NOW, settings: CrawlSettings = FAST):
    """One check of the site, saved like the app does."""
    report = crawler.crawl(folder, start, sites.known_pages(conn, subject_id), settings,
                           deleted=sites.deleted_urls(conn, subject_id))
    sites.save_report(conn, subject_id, report, now)
    return report


def renamed_site(site, folder, conn) -> tuple[str, int]:
    """O17's story (TeleInfo, 2026-11-20): the site renamed its file; the page's lesson stayed the same, so its
    saved copy still holds the old link. Returns (the start address, the subject)."""
    site.add("/c/", page("Cours", f'<a href="slides-8e2d.pdf">Slides</a>{LESSON}'))
    site.add("/c/slides-8e2d.pdf", pdf_bytes("Slides"), "application/pdf")
    start = site.url + "/c/"
    info = website(conn, start)
    check(conn, folder, start, info)
    site.add("/c/", page("Cours", f'<a href="slides_rdwQ.pdf">Slides</a>{LESSON}'))
    del site.pages["/c/slides-8e2d.pdf"]
    site.add("/c/slides_rdwQ.pdf", pdf_bytes("Slides"), "application/pdf")
    second = check(conn, folder, start, info)
    assert {result.url.rsplit("/", 1)[1]: result.status for result in second.results} == {
        "": "unchanged", "slides_rdwQ.pdf": "new", "slides-8e2d.pdf": "removed"}
    assert "slides-8e2d" in (folder / "Site web/index.html").read_text(encoding="utf-8")   # the old saved copy
    return start, info


def test_renamed_files_give_no_false_not_found(tmp_path, course_site):
    conn = db.connect(":memory:")
    start, info = renamed_site(course_site, tmp_path, conn)
    # The site now says "not changed" for the page: the links it had when it was read are followed.
    course_site.requests.clear()
    third = check(conn, tmp_path, start, info)
    assert third.problems == [] and "/c/slides-8e2d.pdf" not in course_site.requests
    assert {result.status for result in third.results} == {"unchanged"}


def test_a_page_known_before_the_update_is_read_whole_once(tmp_path, course_site):
    conn = db.connect(":memory:")
    start, info = renamed_site(course_site, tmp_path, conn)
    with conn:   # as saved before database step 32: no links
        conn.execute("UPDATE web_pages SET links = NULL")
    course_site.requests.clear()
    report = check(conn, tmp_path, start, info)
    # Read whole (the site would have said "not changed"): its links are the new ones, and they are remembered.
    assert report.problems == [] and "/c/slides-8e2d.pdf" not in course_site.requests
    links = conn.execute("SELECT links FROM web_pages WHERE url = ?", (start,)).fetchone()[0]
    assert links == f'["{course_site.url}/c/slides_rdwQ.pdf"]'


def test_an_old_link_of_a_saved_copy_is_no_problem(tmp_path, course_site):
    conn = db.connect(":memory:")
    start, info = renamed_site(course_site, tmp_path, conn)
    with conn:
        conn.execute("UPDATE web_pages SET links = NULL")
    # A server that says "not changed" without being asked: only the saved copy's links are there.
    course_site.answer_with("/c/", lambda: (304, "", b"", {}))
    report = check(conn, tmp_path, start, info)
    assert "/c/slides-8e2d.pdf" in course_site.requests and report.problems == []   # the log only


def test_each_problem_has_its_kind(tmp_path, course_site):
    course_site.add("/c/", page("Cours", '<a href="gone.html">G</a> <a href="broken.html">B</a>'
                                         ' <a href="secret.html">S</a> <a href="odd.html">O</a>'))
    course_site.add("/c/broken.html", "", status=500)
    course_site.add("/c/secret.html", "", status=403)
    course_site.add("/c/odd.html", "", status=400)
    report = crawler.crawl(tmp_path, course_site.url + "/c/", {}, FAST)
    kinds = {result.url.rsplit("/", 1)[1]: result.problem for result in report.problems}
    assert kinds == {"gone.html": "not_found", "broken.html": "no_answer", "secret.html": "login", "odd.html": "error"}
    assert [trouble.kind for trouble in troubles(report)] == ["not_found", "no_answer", "login", "error"]


def test_a_server_error_on_the_start_page_is_tried_again_in_an_hour(tmp_path, course_site):
    course_site.add("/c/", "", status=500)
    conn = db.connect(":memory:")
    start = course_site.url + "/c/"
    info = website(conn, start)
    with conn:   # checked two days ago, and an update announced for today (17d)
        conn.execute("UPDATE subjects SET last_site_check = ? WHERE id = ?", ((NOW - timedelta(days=2)).isoformat(),
                                                                              info))
        conn.execute("INSERT INTO announced_dates (subject_id, day, what, first_seen) VALUES (?, ?, 'Cours 2', ?)",
                     (info, NOW.date().isoformat(), (NOW - timedelta(days=3)).isoformat()))
    report = check(conn, tmp_path, start, info)
    # P22: nothing was read: not a check that went well; the announced day stays open.
    assert (report.stopped, report.detail, report.retry) == ("unreachable", "HTTP 500", "hour")
    assert conn.execute("SELECT done_at FROM announced_dates").fetchone()[0] is None
    assert sites.due_for_check(conn, 24, NOW + timedelta(minutes=59)) == []
    assert [row["id"] for row in sites.due_for_check(conn, 24, NOW + timedelta(hours=1))] == [info]
    # The second try fails too: the next check at the usual time, not every hour (but an announced day in an hour).
    later = NOW + timedelta(hours=1)
    assert check(conn, tmp_path, start, info, later).retry == "next"
    with conn:
        conn.execute("DELETE FROM announced_dates")
    assert sites.due_for_check(conn, 24, later + timedelta(hours=23)) == []
    assert sites.due_for_check(conn, 24, later + timedelta(hours=24)) != []
    # A check that goes well.
    course_site.add("/c/", page("Cours"))
    report = check(conn, tmp_path, start, info, later + timedelta(hours=24))
    assert (report.stopped, report.retry) == ("", "")
    assert conn.execute("SELECT site_retry_at FROM subjects WHERE id = ?", (info,)).fetchone()[0] is None


def test_a_quiet_check_that_could_not_reach_the_site_waits_an_hour(qapp, tmp_path):
    conn = db.connect(":memory:")
    info = website(conn, "https://example.org/c/")
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path / "Etudes", crawl_settings=FAST, config=load_config(config_path),
                        config_path=config_path)
    MADE.append(window)
    window._sites_checked_quietly([(sites.subject_by_name(conn, "Info"),
                                    CrawlReport("https://example.org/c/", stopped="unreachable", detail="no DNS"))])
    # Before O22 an automatic check that could not reach the site was not saved: tried again every 10 minutes.
    retry_at = conn.execute("SELECT site_retry_at FROM subjects WHERE id = ?", (info,)).fetchone()[0]
    assert retry_at is not None and datetime.fromisoformat(retry_at) > datetime.now() + timedelta(minutes=50)
    window.close()


def test_the_problems_are_grouped_and_explained(qapp, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    report = CrawlReport("https://s.ch/c/", results=[
        PageResult("https://s.ch/c/a.pdf", "document", "error", problem="not_found", detail="HTTP 404"),
        PageResult("https://s.ch/c/b.pdf", "document", "error", problem="not_found", detail="HTTP 404"),
        PageResult("https://s.ch/c/big.html", "page", "skipped", problem="too_big"),
        PageResult("https://s.ch/c/odd.html", "page", "error", problem="error", detail="HTTP 400")])
    asked = []
    box = TroubleBox(report, CrawlSettings(), asked.append)
    texts = [found.text() for found in box.findChildren(QLabel)]
    for title in ("Problems (4)", "Not found (2)", "Too big (1)", "Other problems (1)"):
        assert title in texts
    assert any("usually one the teacher renamed or removed" in text for text in texts)
    assert "Bigger than 50 MB (Settings → Advanced → “Files bigger than this are skipped (MB)”)." in texts
    # The addresses only on a click.
    addresses = box.findChild(QLabel, "addresses:not_found")
    assert addresses.isHidden() and addresses.text() == "https://s.ch/c/a.pdf\nhttps://s.ch/c/b.pdf"
    toggle = box.findChild(QPushButton, "show:addresses:not_found")
    toggle.click()
    assert not addresses.isHidden() and toggle.text() == "Hide the addresses"
    assert box.findChild(QLabel, "addresses:error").text() == "https://s.ch/c/odd.html (HTTP 400)"
    box.findChild(QPushButton, "download_anyway").click()
    assert asked == [[report.results[2]]]
    box.deleteLater()


def test_a_website_file_too_big_is_downloaded_anyway(qapp, tmp_path, course_site, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    course_site.add("/c/", page("Cours", '<a href="big.pdf">Big</a>'))
    course_site.add("/c/big.pdf", BIG, "application/pdf")
    conn = db.connect(":memory:")
    start = course_site.url + "/c/"
    info = website(conn, start)
    report = check(conn, tmp_path / "Info", start, info, settings=SMALL_FILES)
    (too_big,) = report.problems
    assert too_big.problem == "too_big"
    checked = conn.execute("SELECT last_site_check FROM subjects WHERE id = ?", (info,)).fetchone()[0]
    job = AnywayDownload(conn, tmp_path, SMALL_FILES, sites.subject_by_name(conn, "Info"), [too_big.url])
    texts = []
    job.finished.connect(texts.append)
    job.start()
    wait_until(qapp, lambda: texts)
    assert texts == ["Info: the big files are downloaded (1)"]
    assert (tmp_path / "Info/Site web/big.pdf").read_bytes() == BIG
    assert too_big.url in sites.known_pages(conn, info)
    # Only these addresses: the check's moment does not move.
    assert conn.execute("SELECT last_site_check FROM subjects WHERE id = ?", (info,)).fetchone()[0] == checked


def test_a_file_on_another_site_too_big_is_downloaded_anyway(qapp, tmp_path, other_site, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    other_site.add("/big.pdf", BIG, "application/pdf")
    conn = db.connect(":memory:")
    info = website(conn, "https://s.ch/c/")
    sites.save_report(conn, info, CrawlReport("https://s.ch/c/", external=[
        ExternalLink(other_site.url + "/big.pdf", "https://s.ch/c/"),
        ExternalLink(other_site.url + "/gone.pdf", "https://s.ch/c/")]), NOW)
    table = ExternalFilesTable(conn, tmp_path, SMALL_FILES)

    def download(index: int, button: QPushButton | None = None) -> None:
        (button.click if button is not None else lambda: table.download(index))()
        table.threads[-1].wait(10_000)
        qapp.processEvents()

    download(1)
    assert table.cellWidget(1, 4).text() == "Failed: not found"
    download(0)
    button = table.cellWidget(0, 4)
    assert isinstance(button, QPushButton) and button.text() == "Too big (over 1 MB): download anyway"
    download(0, button)
    row = sites.list_external(conn)[0]
    assert row["status"] == "downloaded" and (tmp_path / "Info" / row["rel_path"]).read_bytes() == BIG
    table.deleteLater()


def test_a_cyberlearn_file_too_big_is_downloaded_anyway(qapp, tmp_path, course_site, other_site, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    pretend_moodle(course_site, other_site)
    course_site.required_cookie = COOKIE
    course_site.add("/pluginfile.php/55/mod_resource/content/1/Cours%201.pdf", BIG, "application/pdf")
    del course_site.pages["/pluginfile.php/40/course/section/10/Plan%20du%20cours.pdf"]
    small = moodle.Reader(course_site.url, reader_for(course_site).http, SMALL_FILES)
    report = moodle.download_course(tmp_path / "Web", small, 7, "TI", {}, set())
    problems = {result.url.rsplit("/", 1)[1]: result.problem for result in report.problems}
    assert problems == {"Cours%201.pdf": "too_big", "Plan%20du%20cours.pdf": "not_found"}
    assert report.course_id == 7
    (too_big,) = [result for result in report.problems if result.problem == "too_big"]
    assert (too_big.key, too_big.name, too_big.section) == ("resource:101", "Cours 1", "Généralités")

    # In the window: the session is there, the file comes once, with a small message.
    conn = db.connect(":memory:")
    web = add_subject(conn, "Web")
    with conn:
        conn.execute("INSERT INTO calendar_courses (course, subject_id, confirmed, seen_at, moodle_id) VALUES"
                     " ('TI-2026', ?, 1, ?, 7)", (web, NOW.isoformat()))
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path / "Etudes", crawl_settings=SMALL_FILES, config=load_config(config_path),
                        config_path=config_path)
    MADE.append(window)
    window.config["cyberlearn"]["site"] = course_site.url
    window.login.session = Session("127.0.0.1", [("MoodleSession", "abc", "127.0.0.1", "/")], "Mozilla/5.0", NOW)
    shown = []
    window.show_done = shown.append
    window.download_anyway({"id": web, "name": "Web · TI"}, report, [too_big])
    wait_until(qapp, lambda: shown, seconds=20)
    assert shown == ["Web: the big files are downloaded (1)"]
    assert (tmp_path / "Etudes/Web/Cyberlearn/Généralités/Cours 1.pdf").read_bytes() == BIG
    rows = [tuple(row) for row in conn.execute("SELECT item_key, status FROM cyberlearn_files")]
    assert rows == [("resource:101", "ok")] and cyberlearn.known_files(conn, web, 7)["resource:101"].fingerprint
    window.close()
