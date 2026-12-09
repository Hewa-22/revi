"""Checks for the polite website downloader (with a tiny local web site, no internet)."""
import socket
import threading
import time

import pymupdf
import pytest

from app import db
from app.web import crawler, sites
from app.web.crawler import CrawlSettings

# No waiting between requests in most tests, so they stay fast.
FAST = CrawlSettings(delay_seconds=0, max_pages=50, max_file_mb=5)

LONG_TEXT = "Texte du cours, assez long pour une vraie page. " * 6


def page(title: str, body: str = "") -> str:
    """A normal course page with enough text."""
    return f"<html><head><title>{title}</title></head><body><h1>{title}</h1>{body}<p>{LONG_TEXT}</p></body></html>"


def pdf_bytes(text: str = "Série 1") -> bytes:
    document = pymupdf.open()
    document.new_page().insert_text((72, 72), text)
    return document.tobytes()


@pytest.fixture
def course(course_site, other_site):
    """A course site: a start page with all kinds of links. Returns the start address."""
    other_site.add("/docs/annexe.pdf", pdf_bytes("Annexe"), "application/pdf")
    course_site.add("/robots.txt", "User-agent: *\nDisallow: /cours/analyse/prive/\n", "text/plain")
    course_site.add("/cours/analyse/", page("Analyse I", f"""
        <a href="chap1.html">Chapitre 1</a>
        <a href="planning">Planning</a>
        <a href="prive/notes.html">Privé</a>
        <a href="../physique/index.html">Physique</a>
        <a href="/docs/serie1.pdf">Série 1</a>
        <a href="{other_site.url}/docs/annexe.pdf">Annexe</a>
        <a href="{other_site.url}/page.html">Une page ailleurs</a>
        <a href="mailto:prof@example.ch">Mail</a>
        <a href="#haut">Haut</a>
        <a href="?C=M;O=A">Trier</a>"""))
    course_site.add("/cours/analyse/chap1.html", page("Chapitre 1", "<p>Les limites.</p>"))
    course_site.add("/cours/analyse/planning", page("Planning", "<p>Examen le 15 décembre.</p><script>var v = 1;</script>"))
    course_site.add("/cours/analyse/prive/notes.html", page("Privé"))
    course_site.add("/cours/physique/index.html", page("Physique"))
    course_site.add("/docs/serie1.pdf", pdf_bytes(), "application/pdf")
    return course_site.url + "/cours/analyse/"


def test_first_download_follows_the_rules(tmp_path, course, course_site, other_site):
    report = crawler.crawl(tmp_path, course, {}, FAST)
    saved = {result.rel_path for result in report.results if result.status == "new"}
    assert saved == {
        "Site web/index.html",
        "Site web/chap1.html",
        "Site web/planning.html",
        "Site web/Autres dossiers/docs/serie1.pdf",  # same site, outside the folder: a document is OK
    }
    for rel_path in saved:
        assert (tmp_path / rel_path).exists()
    # Never asked for: outside the course folder, forbidden by robots.txt, sort links, other sites.
    assert "/cours/physique/index.html" not in course_site.requests
    assert "/cours/analyse/prive/notes.html" not in course_site.requests
    assert not any("C=M" in path for path in course_site.requests)
    assert other_site.requests == []
    assert any(result.problem == "robots" for result in report.results)
    # The PDF on the other site is only listed.
    assert [link.url for link in report.external] == [other_site.url + "/docs/annexe.pdf"]
    assert report.external[0].found_on == course


def test_second_download_gets_only_what_changed(tmp_path, course, course_site):
    conn = db.connect(":memory:")
    sites.set_start_url(conn, "Analyse", course)
    subject_id = sites.subject_by_name(conn, "Analyse")["id"]
    sites.save_report(conn, subject_id, crawler.crawl(tmp_path, course, {}, FAST))
    planning = tmp_path / "Site web" / "planning.html"
    planning_time = planning.stat().st_mtime_ns

    # On the site: chapter 1 gets new text, the planning only gets a new script, serie1 disappears.
    course_site.add("/cours/analyse/chap1.html", page("Chapitre 1", "<p>Les limites et la continuité.</p>"))
    course_site.add("/cours/analyse/planning", page("Planning", "<p>Examen le 15 décembre.</p><script>var v = 2;</script>"))
    del course_site.pages["/docs/serie1.pdf"]

    report = crawler.crawl(tmp_path, course, sites.known_pages(conn, subject_id), FAST)
    status = {result.rel_path: result.status for result in report.results if result.rel_path}
    assert status["Site web/index.html"] == "unchanged"     # the server said "304 not changed"
    assert status["Site web/chap1.html"] == "changed"
    assert status["Site web/planning.html"] == "unchanged"  # same visible text
    assert status["Site web/Autres dossiers/docs/serie1.pdf"] == "removed"
    # The unchanged file was not written again; the removed file stays on your PC.
    assert planning.stat().st_mtime_ns == planning_time
    assert (tmp_path / "Site web" / "Autres dossiers" / "docs" / "serie1.pdf").exists()


def test_a_file_you_changed_is_kept_beside_its_new_version(tmp_path, course, course_site):
    """41b: the site gives a new version of a document you changed on this PC: yours is kept as "<name> (my
    version)<ext>", the new one takes the name, and the report says so; a file you did not change is only replaced."""
    conn = db.connect(":memory:")
    sites.set_start_url(conn, "Analyse", course)
    subject_id = sites.subject_by_name(conn, "Analyse")["id"]
    sites.save_report(conn, subject_id, crawler.crawl(tmp_path, course, {}, FAST))
    folder = tmp_path / "Site web" / "Autres dossiers" / "docs"
    (folder / "serie1.pdf").write_bytes(pdf_bytes() + b"% my own notes\n")
    new = pdf_bytes() + b"% the teacher's corrected version\n"
    course_site.add("/docs/serie1.pdf", new, "application/pdf")
    report = crawler.crawl(tmp_path, course, sites.known_pages(conn, subject_id), FAST)
    sites.save_report(conn, subject_id, report)
    assert (folder / "serie1.pdf").read_bytes() == new
    assert (folder / "serie1 (my version).pdf").read_bytes().endswith(b"% my own notes\n")
    assert report.kept_yours == ["Site web/Autres dossiers/docs/serie1 (my version).pdf"]
    from app.ui.crawl_report import kept_lines

    assert "docs/serie1 (my version).pdf" in kept_lines(report)[0]   # the report says it, in its own line
    # Not changed here: the next new version only replaces it.
    course_site.add("/docs/serie1.pdf", new + b"% again\n", "application/pdf")
    again = crawler.crawl(tmp_path, course, sites.known_pages(conn, subject_id), FAST)
    assert again.kept_yours == [] and (folder / "serie1.pdf").read_bytes() == new + b"% again\n"
    assert sorted(path.name for path in folder.iterdir()) == ["serie1 (my version).pdf", "serie1.pdf"]


def test_keep_yours_names_a_second_copy_and_leaves_an_unchanged_file(tmp_path):
    """41b's helper: the last download as it came is not kept; a second changed copy gets "(my version 2)"."""
    import hashlib

    target = tmp_path / "tp.docx"
    target.write_bytes(b"as downloaded")
    last = hashlib.sha256(b"as downloaded").hexdigest()
    assert crawler.keep_yours(target, last) == "" and target.exists()
    (tmp_path / "tp (my version).docx").write_bytes(b"older edit")
    target.write_bytes(b"edited again")
    assert crawler.keep_yours(target, last) == "tp (my version 2).docx" and not target.exists()
    assert crawler.keep_yours(tmp_path / "missing.pdf", last) == ""
    assert crawler.write_problem(target, b"new", last) == ("", "", "")


# ----- the site's frame: its menu is not a lesson -----

WEEKS = ["A01", "A02", "A03", "A04", "A05", "A06"]


def framed(title: str, weeks: list[str], named: bool, lesson: str = "", notice: str = "") -> str:
    """A page of a site that shows its menu (one entry per week) on every page. `named`: the menu
    is a <nav>, so the page says itself that it is a menu; else it is a plain list, as on older
    sites. `notice`: a line shown on every page, above the lesson."""
    items = "".join(f'<li><a href="{week.lower()}.html">{week}</a></li>' for week in weeks)
    menu = f"<nav><ul>{items}</ul></nav>" if named else f"<ul>{items}</ul>"
    top = f"<p>{notice}</p>" if notice else ""
    return (f"<html><head><title>{title}</title></head><body>{menu}{top}<h1>{title}</h1>"
            f"<p>{lesson or 'Leçon ' + title + '.'}</p><p>{LONG_TEXT}</p></body></html>")


def publish(site, weeks: list[str], named: bool, lessons: dict | None = None, notice: str = "") -> str:
    """Put the site online: a start page and one page per week. Returns the start address."""
    site.add("/c/", framed("Cours", weeks, named, notice=notice))
    for week in weeks:
        site.add(f"/c/{week.lower()}.html", framed(week, weeks, named, (lessons or {}).get(week, ""), notice))
    return site.url + "/c/"


def download(conn, folder, start: str, **options):
    """One download, remembered like the app does. Returns (the report, {file name: status})."""
    sites.set_start_url(conn, "Cours", start)
    subject_id = sites.subject_by_name(conn, "Cours")["id"]
    report = crawler.crawl(folder, start, sites.known_pages(conn, subject_id), FAST, **options)
    sites.save_report(conn, subject_id, report)
    status = {result.rel_path.removeprefix("Site web/"): result.status for result in report.results if result.rel_path}
    return report, status


def saved_pages(folder) -> dict:
    """Every saved page: when it was written, and its content."""
    return {path.name: (path.stat().st_mtime_ns, path.read_bytes()) for path in (folder / "Site web").glob("*.html")}


@pytest.mark.parametrize("named", [True, False])
def test_a_new_week_in_the_menu_changes_no_lesson(tmp_path, course_site, named):
    # The bug of 2026-11-09: a course site got two new weeks in its menu, and its 48 older pages
    # became "changed": the whole site waited for a new analysis (about 300,000 tokens).
    conn = db.connect(":memory:")
    download(conn, tmp_path, publish(course_site, WEEKS, named))
    before = saved_pages(tmp_path)

    start = publish(course_site, WEEKS + ["A07"], named)  # a new week: the menu changes on every page
    report, status = download(conn, tmp_path, start)
    assert status.pop("a07.html") == "new"
    assert len(status) == 7 and set(status.values()) == {"unchanged"}
    # No older page was written again: no file changed, so nothing waits for a new analysis.
    after = saved_pages(tmp_path)
    assert all(after[name] == before[name] for name in before)
    if named:
        # The page names its menu: the menu was never part of its text.
        assert report.frame_pages == 0
    else:
        # A plain list: found because the same line is new on most pages of the site.
        assert (report.frame_pages, report.frame_lines) == (7, ["A07"])

    # The next download, with nothing new on the site: nothing to do.
    report, status = download(conn, tmp_path, start)
    assert set(status.values()) == {"unchanged"} and report.frame_pages == 0


def test_a_real_change_is_still_found_when_the_menu_changes_too(tmp_path, course_site):
    conn = db.connect(":memory:")
    download(conn, tmp_path, publish(course_site, WEEKS, named=False))
    start = publish(course_site, WEEKS + ["A07"], named=False, lessons={"A02": "La leçon A02, corrigée."})
    report, status = download(conn, tmp_path, start)
    assert (status["a02.html"], status["a07.html"]) == ("changed", "new")
    assert sorted(name for name, state in status.items() if state == "unchanged") == [
        "a01.html", "a03.html", "a04.html", "a05.html", "a06.html", "index.html"]
    assert "corrigée" in (tmp_path / "Site web" / "a02.html").read_text(encoding="utf-8")
    assert report.frame_pages == 6

    # Later the menu changes again (A08), and A05 gets a new sentence. The saved pages still have
    # the menu of the first download: only A05 is replaced.
    start = publish(course_site, WEEKS + ["A07", "A08"], named=False,
                    lessons={"A02": "La leçon A02, corrigée.", "A05": "La leçon A05, avec un exemple."})
    report, status = download(conn, tmp_path, start)
    assert [name for name, state in status.items() if state == "changed"] == ["a05.html"]
    assert status["a08.html"] == "new" and report.frame_pages == 7


def test_a_notice_on_every_page_is_read_once(tmp_path, course_site):
    conn = db.connect(":memory:")
    download(conn, tmp_path, publish(course_site, WEEKS, named=False))
    start = publish(course_site, WEEKS, named=False, notice="Examen écrit le lundi 16 novembre.")
    report, status = download(conn, tmp_path, start)
    # The same new line on every page: no lesson changed. But it may be news, and no new page
    # carries it: one page (the start page) is replaced, so the AI reads the notice once.
    assert status.pop("index.html") == "changed"
    assert len(status) == 6 and set(status.values()) == {"unchanged"}
    assert (report.frame_pages, report.frame_lines) == (6, ["Examen écrit le lundi 16 novembre."])
    assert "Examen écrit" in (tmp_path / "Site web" / "index.html").read_text(encoding="utf-8")


def test_on_a_small_site_every_change_counts(tmp_path, course_site):
    # 4 pages: a line that is new on all of them may well be news. Nothing is called a "frame".
    conn = db.connect(":memory:")
    download(conn, tmp_path, publish(course_site, WEEKS[:3], named=False))
    start = publish(course_site, WEEKS[:3], named=False, notice="Examen écrit le lundi 16 novembre.")
    report, status = download(conn, tmp_path, start)
    assert len(status) == 4 and set(status.values()) == {"changed"} and report.frame_pages == 0


def test_fingerprints_from_before_the_fix_do_not_make_pages_changed(tmp_path, course_site):
    # Until 2026-11-11 a page's remembered fingerprint counted the site's menu too. A page is now
    # also compared with its saved file: the first download after the update changes nothing.
    conn = db.connect(":memory:")
    start = publish(course_site, WEEKS, named=True)
    download(conn, tmp_path, start)
    before = saved_pages(tmp_path)
    with conn:  # old fingerprints, and no ETag: the site sends every page again
        conn.execute("UPDATE web_pages SET fingerprint = 'counted-with-the-menu', etag = ''")
    _report, status = download(conn, tmp_path, start)
    assert len(status) == 7 and set(status.values()) == {"unchanged"}
    assert saved_pages(tmp_path) == before
    assert "counted-with-the-menu" not in [row[0] for row in conn.execute("SELECT fingerprint FROM web_pages")]


def test_a_cancelled_download_decides_nothing_about_changed_pages(tmp_path, course_site):
    conn = db.connect(":memory:")
    download(conn, tmp_path, publish(course_site, WEEKS, named=False))
    before = saved_pages(tmp_path)
    start = publish(course_site, WEEKS + ["A07"], named=False)
    cancel = threading.Event()

    def stop_at_the_fourth_page(count: int, _url: str) -> None:
        if count == 4:
            cancel.set()

    report, status = download(conn, tmp_path, start, cancel=cancel, progress=stop_at_the_fourth_page)
    # Only some pages were seen: is "A07" a menu entry or a lesson's new line? Nothing is decided.
    assert report.stopped == "cancelled" and "changed" not in status.values()
    assert all(saved_pages(tmp_path)[name] == before[name] for name in before)
    # The next whole download decides.
    report, status = download(conn, tmp_path, start)
    assert status["a07.html"] == "new" and report.frame_pages == 7


def test_stops_at_the_page_limit(tmp_path, course):
    report = crawler.crawl(tmp_path, course, {}, CrawlSettings(delay_seconds=0, max_pages=2))
    assert report.stopped == "limit"
    assert len([result for result in report.results if result.status == "new"]) == 2


def test_cancel_stops_the_download(tmp_path, course):
    cancel = threading.Event()
    cancel.set()
    assert crawler.crawl(tmp_path, course, {}, FAST, cancel=cancel).stopped == "cancelled"


def test_waits_between_requests(tmp_path, course_site):
    course_site.add("/c/", page("Cours", '<a href="a.html">A</a>'))
    course_site.add("/c/a.html", page("A"))
    started = time.monotonic()
    crawler.crawl(tmp_path, course_site.url + "/c/", {}, CrawlSettings(delay_seconds=0.3))
    # robots.txt, the two places of a site's map (Q8b), then 2 pages: 4 waits of 0.3 s.
    assert len(course_site.requests) == 5 and time.monotonic() - started >= 1.2


def test_respects_a_longer_wait_asked_by_the_site(tmp_path, course_site):
    course_site.add("/robots.txt", "User-agent: *\nCrawl-delay: 2\n", "text/plain")
    # Only robots.txt is read (no page, no map to look for: Q8b).
    report = crawler.crawl(tmp_path, course_site.url + "/c/", {}, CrawlSettings(delay_seconds=0, max_pages=0),
                           light=True, site_map=crawler.SiteMap())
    assert report.delay_used == 2


def test_waits_when_the_site_says_too_many_requests(tmp_path, course_site):
    answers = [(429, "text/plain", b"slow down", {"Retry-After": "1"})]

    def start_page():
        return answers.pop() if answers else (200, "text/html; charset=utf-8", page("Cours").encode(), {})

    course_site.answer_with("/c/", start_page)
    report = crawler.crawl(tmp_path, course_site.url + "/c/", {}, FAST)
    assert [result.status for result in report.results] == ["new"]
    assert course_site.requests.count("/c/") == 2


def test_login_pages_and_empty_pages_are_reported(tmp_path, course_site):
    course_site.add("/c/", page("Cours", '<a href="moodle.html">Moodle</a> <a href="app.html">App</a>'))
    course_site.add("/c/moodle.html", "", status=401)
    course_site.add("/c/app.html", "<html><body><div id='app'></div><script>start()</script></body></html>")
    report = crawler.crawl(tmp_path, course_site.url + "/c/", {}, FAST)
    problems = {result.url.rsplit("/", 1)[1]: result.problem for result in report.results if result.problem}
    assert problems == {"moodle.html": "login", "app.html": "no_text"}


def test_server_file_lists_are_followed_but_not_saved(tmp_path, course_site):
    course_site.add("/c/", '<html><head><title>Index of /c</title></head><body>'
                           '<a href="?C=N;O=D">Name</a> <a href="td1.pdf">td1.pdf</a></body></html>')
    course_site.add("/c/td1.pdf", pdf_bytes(), "application/pdf")
    report = crawler.crawl(tmp_path, course_site.url + "/c/", {}, FAST)
    assert [result.rel_path for result in report.results] == ["Site web/td1.pdf"]


def test_address_without_final_slash_is_redirected(tmp_path, course_site):
    course_site.add("/c", "", status=301, headers={"Location": "/c/"})
    course_site.add("/c/", page("Cours"))
    report = crawler.crawl(tmp_path, course_site.url + "/c", {}, FAST)
    assert [result.rel_path for result in report.results] == ["Site web/index.html"]


def test_site_that_cannot_be_reached(tmp_path):
    # A port where nothing answers.
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    report = crawler.crawl(tmp_path, f"http://127.0.0.1:{port}/cours/", {}, FAST)
    assert report.stopped == "unreachable"


def test_file_on_another_site_is_downloaded_only_when_asked(tmp_path, other_site):
    other_site.add("/docs/annexe.pdf", pdf_bytes("Annexe"), "application/pdf")
    rel_path, etag, _last_modified = crawler.download_external(tmp_path, other_site.url + "/docs/annexe.pdf", FAST)
    port = other_site.server.server_port
    assert rel_path == f"Site web/Autres sites/127.0.0.1_{port}/annexe.pdf"
    assert (tmp_path / rel_path).exists() and etag


@pytest.mark.parametrize(
    "url, kind, content_type, expected",
    [
        ("https://s.ch/cours/a/", "page", "", "Site web/index.html"),
        ("https://s.ch/cours/a/td/", "page", "", "Site web/td/index.html"),
        ("https://s.ch/cours/a/planning", "page", "", "Site web/planning.html"),
        ("https://s.ch/cours/a/page.php?id=3", "page", "", "Site web/page_id=3.php.html"),
        ("https://s.ch/cours/a/S%C3%A9rie%201.pdf", "document", "", "Site web/Série 1.pdf"),
        ("https://s.ch/docs/x.pdf", "document", "", "Site web/Autres dossiers/docs/x.pdf"),
        ("https://s.ch/cours/a/download", "document", "application/pdf", "Site web/download.pdf"),
        ("https://s.ch/cours/a/con.html", "page", "", "Site web/_con.html"),
        ("https://s.ch/cours/a/a%3Ab.html", "page", "", "Site web/a_b.html"),
    ],
)
def test_where_files_are_saved(url, kind, content_type, expected):
    scope = crawler.Scope("https://s.ch/cours/a/")
    assert crawler.url_to_rel_path(url, scope, kind, content_type) == expected


def test_scope():
    scope = crawler.Scope("https://s.ch/cours/analyse/index.html")
    assert scope.folder == "/cours/analyse/"
    assert scope.inside("https://s.ch/cours/analyse/chap1.html")
    assert not scope.inside("https://s.ch/cours/analyse-2/x.html")
    assert not scope.inside("https://other.ch/cours/analyse/x.html")
    assert crawler.Scope("https://s.ch/cours/analyse").folder == "/cours/analyse/"


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("HTTPS://S.ch:443/a/b.html#top", "https://s.ch/a/b.html"),
        ("http://s.ch", "http://s.ch/"),
        ("mailto:prof@example.ch", None),
    ],
)
def test_normalize_url(raw, expected):
    assert crawler.normalize_url(raw) == expected


def test_settings_from_config_stay_polite():
    settings = CrawlSettings.from_config({"delay_seconds": 0, "max_pages_per_site": "abc"})
    assert settings.delay_seconds == 1      # never less than 1 second
    assert settings.max_pages == 300        # wrong value -> default
