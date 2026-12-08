"""Checks for Q8: an automatic check of a website is light. Q8a: it asks only what changes often (the start page,
the pages whose lesson lists other pages or files, what changed in the last 30 days); every address is asked once
a week, on an announced day and in a check you start yourself. Q8b: it first asks the site's map (sitemap.xml):
not published again since the last check, nothing else is asked. Q8c: the school account has its own pause, 1 s
(Settings, Advanced). Against small web sites on this PC (no internet)."""
import threading
import time
from datetime import datetime, timedelta
from urllib.robotparser import RobotFileParser

import pytest
from PySide6.QtWidgets import QWidget

from app import db
from app.config import load_config
from app.ui.add_subject import AddSubjectDialog
from app.ui.crawl_report import check_lines
from app.ui.login_control import Session
from app.ui.site_download import SiteDownloader
from app.web import crawler, moodle, sites
from app.web.crawler import CrawlReport, CrawlSettings, SiteCrawler, SiteMap
from tests.test_announced import FIRST, announce
from tests.test_crawler import FAST, LONG_TEXT, pdf_bytes
from tests.test_cyberlearn_files import COOKIE, pretend_moodle
from tests.test_cyberlearn_files import make_window as cyberlearn_window
from tests.test_planner import add_document
from tests.test_settings_page import field, type_in
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

NOW = datetime(2026, 11, 26, 10, 0)
PAGES = ("", "semaine-1/", "semaine-2/", "lecture/")


def mkdocs_page(title: str, lesson: str, pages=PAGES, notice: str = "") -> str:
    """A page as MkDocs makes it: the site's header, a menu (<nav>) that lists every page, then the lesson."""
    menu = "".join(f'<li><a href="/c/{path}">{path or "Accueil"}</a></li>' for path in pages)
    top = f"<p>{notice}</p>" if notice else ""
    return (f"<html><head><title>{title}</title></head><body><header><a href='/c/'>Cours</a></header>"
            f"<nav><ul>{menu}</ul></nav><main>{top}<h1>{title}</h1>{lesson}<p>{LONG_TEXT}</p></main></body></html>")


def publish(site, lecture: str = "Un texte sans liens.") -> str:
    """The start page, a week that lists a PDF, a week that links a page, and a lecture with no link in its lesson
    (only the menu's). Returns the start address."""
    site.add("/c/", mkdocs_page("Accueil", "<p>Bienvenue.</p>"))
    site.add("/c/semaine-1/", mkdocs_page("Semaine 1", '<p><a href="serie1.pdf">Série 1</a></p>'))
    site.add("/c/semaine-1/serie1.pdf", pdf_bytes("Série 1"), "application/pdf")
    site.add("/c/semaine-2/", mkdocs_page("Semaine 2", '<p>Voir la <a href="../lecture/">lecture</a>.</p>'))
    site.add("/c/lecture/", mkdocs_page("Lecture", f"<p>{lecture}</p>"))
    return site.url + "/c/"


def website(conn, url: str) -> int:
    sites.set_start_url(conn, "Info", url)
    return sites.subject_by_name(conn, "Info")["id"]


def check(conn, folder, start: str, subject_id: int, light: bool, now: datetime = NOW, **options) -> CrawlReport:
    """One check of the site, saved like the app does."""
    report = crawler.crawl(folder, start, sites.known_pages(conn, subject_id, now), FAST,
                           deleted=sites.deleted_urls(conn, subject_id), light=light,
                           site_map=sites.site_map(conn, subject_id), **options)
    sites.save_report(conn, subject_id, report, now)
    return report


def site_map(day: str = "2026-11-25", pages=PAGES, dates: bool = True) -> str:
    """The map MkDocs publishes (sitemap.xml): every page, with the day of the publication."""
    urls = "".join(f"<url><loc>https://cours.example.ch/c/{path}</loc>"
                   + (f"<lastmod>{day}</lastmod>" if dates else "") + "</url>" for path in pages)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>')


def test_a_light_check_asks_only_what_changes_often(tmp_path, course_site):
    conn = db.connect(":memory:")
    start = publish(course_site)
    info = website(conn, start)
    first = check(conn, tmp_path, start, info, light=False)
    assert first.mode == "full" and {result.status for result in first.results} == {"new"}
    # The menu lists every page: only the links of a page's lesson count.
    assert dict(conn.execute("SELECT url, lists FROM web_pages WHERE kind = 'page'").fetchall()) == {
        start: 0, start + "semaine-1/": 1, start + "semaine-2/": 1, start + "lecture/": 0}
    # The site's first download: nothing in it counts as changed lately.
    assert conn.execute("SELECT COUNT(*) FROM web_pages WHERE changed_at IS NOT NULL").fetchone()[0] == 0

    course_site.requests.clear()
    light = check(conn, tmp_path, start, info, light=True, now=NOW + timedelta(days=1))
    assert course_site.requests == ["/robots.txt", "/c/", "/c/semaine-1/", "/c/semaine-2/"]
    assert light.mode == "light" and light.kept == 2 and light.requests == 4
    assert {result.url: result.status for result in light.results} == {
        start: "unchanged", start + "semaine-1/": "unchanged", start + "semaine-2/": "unchanged"}
    # Not asked: their rows stay as they were (last checked the first day).
    assert conn.execute("SELECT COUNT(*) FROM web_pages WHERE last_checked = ?",
                        (NOW.isoformat(timespec="seconds"),)).fetchone()[0] == 2
    assert "2 address(es)" in " ".join(check_lines(light))   # the window's line (crawl_report.subject_part)
    # A full check asks every one (and looks for the site's map again: Q8b).
    course_site.requests.clear()
    full = check(conn, tmp_path, start, info, light=False, now=NOW + timedelta(days=2))
    assert full.kept == 0 and len(course_site.requests) == 1 + 2 + 5


def test_a_link_in_a_drawing_or_out_of_sight_is_no_list(tmp_path):
    """The batch of checks (2026-11-26): TeleInfo's slides (several MB each) have a link inside a drawing; read as a
    list, every light check after a publication would have downloaded them all again (141 MB)."""
    walker = SiteCrawler(tmp_path, "https://cours.example.ch/c/", {}, FAST)

    def lists(lesson: str) -> bool:
        data = mkdocs_page("Diapositives", lesson).encode()
        return walker._links_and_lists(data, None, "https://cours.example.ch/c/slides/")[1]

    assert not lists('<svg><a href="/c/lecture/"><text>Lecture</text></a></svg>')
    assert not lists('<noscript><a href="/c/lecture/">Lecture</a></noscript>')
    assert lists('<iframe src="/c/files/slides-1a2b.html"></iframe>')    # an embedded page: its address changes with it
    assert lists('<p><a href="serie1.pdf">Série 1</a></p>')


def test_what_changed_lately_is_asked_every_day(tmp_path, course_site):
    conn = db.connect(":memory:")
    start = publish(course_site)
    info = website(conn, start)
    check(conn, tmp_path, start, info, light=False)
    # The lecture's lesson changes; the weekly full check finds it, and a new week appears.
    course_site.add("/c/lecture/", mkdocs_page("Lecture", "<p>Un texte sans liens, corrigé.</p>"))
    course_site.add("/c/", mkdocs_page("Accueil", '<p>Bienvenue. <a href="semaine-3/">Semaine 3</a></p>'))
    course_site.add("/c/semaine-3/", mkdocs_page("Semaine 3", "<p>Bientôt.</p>"))
    found = NOW + timedelta(days=7)
    full = check(conn, tmp_path, start, info, light=False, now=found)
    assert {result.url: result.status for result in full.results if result.status != "unchanged"} == {
        start: "changed", start + "lecture/": "changed", start + "semaine-3/": "new"}
    changed = dict(conn.execute("SELECT url, changed_at FROM web_pages").fetchall())
    assert changed[start + "lecture/"] == changed[start + "semaine-3/"] == found.isoformat(timespec="seconds")
    assert changed[start + "semaine-1/serie1.pdf"] is None

    def asked(now: datetime) -> list[str]:
        course_site.requests.clear()
        check(conn, tmp_path, start, info, light=True, now=now)
        return course_site.requests

    # For 30 days they are asked every day, even with no link in their lesson; then once a week.
    assert {"/c/lecture/", "/c/semaine-3/"} <= set(asked(found + timedelta(days=29)))
    assert not {"/c/lecture/", "/c/semaine-3/"} & set(asked(found + timedelta(days=31)))


def test_a_page_not_read_since_the_update_is_read_whole_once(tmp_path, course_site):
    conn = db.connect(":memory:")
    start = publish(course_site)
    info = website(conn, start)
    check(conn, tmp_path, start, info, light=False)
    with conn:   # as saved before database step 37
        conn.execute("UPDATE web_pages SET lists = NULL")
    course_site.requests.clear()
    light = check(conn, tmp_path, start, info, light=True, now=NOW + timedelta(days=1))
    # Every page is asked and read whole (the site would have said "not changed"), the old PDF is not asked.
    assert "/c/lecture/" in course_site.requests and "/c/semaine-1/serie1.pdf" not in course_site.requests
    assert light.kept == 1 and {result.lists for result in light.results} == {True, False}
    assert conn.execute("SELECT COUNT(*) FROM web_pages WHERE kind = 'page' AND lists IS NULL").fetchone()[0] == 0


def test_a_light_check_asks_the_start_page_and_a_file_that_is_gone(tmp_path, course_site):
    conn = db.connect(":memory:")
    start = publish(course_site)
    info = website(conn, start)
    check(conn, tmp_path, start, info, light=False)
    (tmp_path / "Site web" / "lecture" / "index.html").unlink()
    course_site.requests.clear()
    light = check(conn, tmp_path, start, info, light=True, now=NOW + timedelta(days=1))
    assert course_site.requests[:2] == ["/robots.txt", "/c/"]       # the start page, although it lists nothing
    assert "/c/lecture/" in course_site.requests and light.kept == 1   # its saved file was gone
    assert (tmp_path / "Site web" / "lecture" / "index.html").exists()


def test_a_light_check_still_knows_the_sites_frame(tmp_path, course_site):
    """A notice on every page, on a site with 30 pages of which a light check asks 8: the share that makes it the
    site's frame is of the pages asked (else each of the 8 would be analyzed again)."""
    weeks = [f"semaine-{number}/" for number in range(1, 8)]
    texts = [f"texte-{number}/" for number in range(1, 23)]
    pages = ("", *weeks, *texts)

    def put_online(notice: str = "") -> None:
        course_site.add("/c/", mkdocs_page("Accueil", "<p>Bienvenue.</p>", pages, notice))
        for path in weeks:
            course_site.add(f"/c/{path}", mkdocs_page(path, f'<p><a href="/c/{texts[0]}">Lire</a></p>', pages, notice))
        for path in texts:
            course_site.add(f"/c/{path}", mkdocs_page(path, f"<p>Leçon {path}.</p>", pages, notice))

    conn = db.connect(":memory:")
    put_online()
    start = course_site.url + "/c/"
    info = website(conn, start)
    check(conn, tmp_path, start, info, light=False)
    put_online(notice="Pas de cours le 8 décembre.")
    light = check(conn, tmp_path, start, info, light=True, now=NOW + timedelta(days=1))
    assert light.kept == 22 and light.frame_pages == 7
    # One page is replaced anyway, so that the AI reads the notice once: the start page.
    assert [result.url for result in light.results if result.status == "changed"] == [start]


def test_a_check_is_full_once_a_week_and_on_an_announced_day():
    conn = db.connect(":memory:")
    info = website(conn, "https://example.org/c/")
    assert not sites.light_check(conn, info, NOW)                     # never a full check: the first is full
    sites.save_report(conn, info, CrawlReport("https://example.org/c/"), NOW)
    assert sites.light_check(conn, info, NOW + timedelta(days=6, hours=23))
    assert not sites.light_check(conn, info, NOW + timedelta(days=7))
    # A light check, or a full one that was cancelled, is not the weekly full check.
    sites.save_report(conn, info, CrawlReport("https://example.org/c/", mode="light"), NOW + timedelta(days=7))
    sites.save_report(conn, info, CrawlReport("https://example.org/c/", stopped="cancelled"), NOW + timedelta(days=7))
    assert not sites.light_check(conn, info, NOW + timedelta(days=7, hours=1))
    # An announced day (17d): a full check, the user's choice.
    page = add_document(conn, info, "Site web/index.html", "autre", [])
    announce(conn, page, "Le cours 2 sera publié le 1.9.2027.")
    sites.save_report(conn, info, CrawlReport("https://example.org/c/"), datetime(2027, 8, 31, 8, 0))
    assert sites.light_check(conn, info, datetime(2027, 8, 31, 20, 0))
    assert not sites.light_check(conn, info, FIRST)


def test_only_an_automatic_check_is_light(qapp, tmp_path, course_site):
    conn = db.connect(":memory:")
    (tmp_path / "Info").mkdir()
    start = publish(course_site)
    course_site.add("/c/sitemap.xml", site_map(), "application/xml")
    info = website(conn, start)
    subject = sites.subject_by_name(conn, "Info")
    window = QWidget()

    def run(quiet: bool) -> CrawlReport:
        downloader = SiteDownloader(conn, tmp_path, FAST, [subject], window, quiet=quiet)
        results = []
        downloader.finished.connect(results.append)
        downloader.start()
        deadline = time.monotonic() + 10
        while not results and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.01)
        (_subject, report), = results[0]
        sites.save_report(conn, info, report)
        return report

    assert run(quiet=True).mode == "full"       # no full check yet
    assert run(quiet=True).mode == "map"        # the saved map is the site's: nothing else is asked
    course_site.add("/c/sitemap.xml", site_map("2026-11-27"), "application/xml")
    assert run(quiet=True).mode == "light"
    assert run(quiet=False).mode == "full"      # you asked for it


# ----- Q8b: the site's map first -----

def test_a_light_check_ends_at_the_map_when_the_site_was_not_published_again(tmp_path, course_site):
    conn = db.connect(":memory:")
    start = publish(course_site)
    course_site.add("/c/sitemap.xml", site_map(), "application/xml")
    info = website(conn, start)
    first = check(conn, tmp_path, start, info, light=False)
    assert course_site.requests[:3] == ["/robots.txt", "/c/sitemap.xml", "/c/"]
    assert first.map == "new" and sites.site_map(conn, info).url == start + "sitemap.xml"

    course_site.requests.clear()
    light = check(conn, tmp_path, start, info, light=True, now=NOW + timedelta(days=1))
    assert course_site.requests == ["/robots.txt", "/c/sitemap.xml"]     # 2 questions, the map said 304
    assert (light.mode, light.map, light.requests, light.results) == ("map", "same", 2, [])
    assert "The site's map did not change" in " ".join(check_lines(light))
    row = conn.execute("SELECT last_site_check, full_site_check FROM subjects WHERE id = ?", (info,)).fetchone()
    assert row["last_site_check"] == (NOW + timedelta(days=1)).isoformat(timespec="seconds")
    assert row["full_site_check"] == NOW.isoformat(timespec="seconds")     # not the weekly full check
    # A full check asks the map too (for the next light one), then every address.
    course_site.requests.clear()
    full = check(conn, tmp_path, start, info, light=False, now=NOW + timedelta(days=2))
    assert (full.mode, full.map) == ("full", "same") and len(course_site.requests) == 7


def test_a_new_publication_makes_the_light_check_go_on(tmp_path, course_site):
    conn = db.connect(":memory:")
    start = publish(course_site)
    course_site.add("/c/sitemap.xml", site_map(), "application/xml", headers={"ETag": '"publication-1"'})
    info = website(conn, start)
    check(conn, tmp_path, start, info, light=False)

    def light_check(day: int) -> CrawlReport:
        course_site.requests.clear()
        return check(conn, tmp_path, start, info, light=True, now=NOW + timedelta(days=day))

    # Published again another day: the map's dates changed.
    course_site.add("/c/sitemap.xml", site_map("2026-11-27"), "application/xml", headers={"ETag": '"publication-2"'})
    report = light_check(1)
    assert (report.mode, report.map, report.kept) == ("light", "new", 2)
    assert course_site.requests == ["/robots.txt", "/c/sitemap.xml", "/c/", "/c/semaine-1/", "/c/semaine-2/"]
    assert light_check(2).mode == "map"
    # Published again the same day: the same map, with a new ETag (GitLab Pages): a new publication too.
    course_site.add("/c/sitemap.xml", site_map("2026-11-27"), "application/xml", headers={"ETag": '"publication-3"'})
    assert (light_check(3).mode, light_check(4).mode) == ("light", "map")
    # A site that sends the map again although it did not change (no ETag, no date): its content decides.
    course_site.answer_with("/c/sitemap.xml", lambda: (200, "application/xml", site_map("2026-11-27").encode(), {}))
    assert light_check(5).map == "new"            # its ETag is gone: not the saved map
    assert light_check(6).mode == "map"


def test_a_site_without_a_map_uses_only_the_light_rule(tmp_path, course_site):
    conn = db.connect(":memory:")
    start = publish(course_site)
    info = website(conn, start)
    first = check(conn, tmp_path, start, info, light=False)
    assert course_site.requests[:3] == ["/robots.txt", "/c/sitemap.xml", "/sitemap.xml"]   # looked for
    assert first.map == "none" and sites.site_map(conn, info) == SiteMap()
    course_site.requests.clear()
    light = check(conn, tmp_path, start, info, light=True, now=NOW + timedelta(days=1))
    assert course_site.requests == ["/robots.txt", "/c/", "/c/semaine-1/", "/c/semaine-2/"]   # not looked for again
    assert (light.mode, light.map, light.kept) == ("light", "none", 2)
    # A full check looks for it again: a list of maps is not used.
    course_site.add("/sitemap.xml", '<?xml version="1.0"?><sitemapindex><sitemap><loc>x</loc>'
                                    "<lastmod>2026-11-25</lastmod></sitemap></sitemapindex>", "application/xml")
    assert check(conn, tmp_path, start, info, light=False, now=NOW + timedelta(days=2)).map == "none"
    assert crawler.is_site_map(site_map().encode()) and not crawler.is_site_map(b"<html><body>Not found</body></html>")
    # Q9: a map with no dates is read, but here every file has a tag of its own: it says nothing, the check goes on.
    course_site.add("/c/sitemap.xml", site_map(dates=False), "application/xml")
    full = check(conn, tmp_path, start, info, light=False, now=NOW + timedelta(days=3))
    assert full.map == "new" and sites.site_map(conn, info).kind == "plain"
    course_site.requests.clear()
    light = check(conn, tmp_path, start, info, light=True, now=NOW + timedelta(days=4))
    assert (light.mode, light.map) == ("light", "same") and "/c/" in course_site.requests
    assert sites.site_map(conn, info).kind == "plain"


def publish_tagged(site, tag: str, lecture: str = "Un texte sans liens.") -> str:
    """Q9: a publication on GitLab Pages: every file has the publication's one ETag, the map too, which has no page
    and no date (MkDocs without its `site_url`, as Technologie Internet's). Returns the start address."""
    start = publish(site, lecture)
    site.add("/c/sitemap.xml", site_map(pages=(), dates=False), "application/xml")
    for path, (status, kind, body, _headers) in list(site.pages.items()):
        site.pages[path] = (status, kind, body, {"ETag": f'W/"{tag}"' if path.endswith(".xml") else f'"{tag}"'})
    return start


def test_a_map_without_dates_counts_by_the_sites_own_tag(tmp_path, course_site):
    conn = db.connect(":memory:")
    start = publish_tagged(course_site, "publication-1")
    info = website(conn, start)
    first = check(conn, tmp_path, start, info, light=False)
    assert first.map == "new" and sites.site_map(conn, info).kind == "tag"

    def light_check(day: int) -> CrawlReport:
        course_site.requests.clear()
        return check(conn, tmp_path, start, info, light=True, now=NOW + timedelta(days=day))

    report = light_check(1)
    assert course_site.requests == ["/robots.txt", "/c/sitemap.xml"]      # 2 questions: the map's tag is the same
    assert (report.mode, report.map, report.requests) == ("map", "same", 2)
    # Published again: every file gets the new publication's tag, the map too (its content is the same).
    publish_tagged(course_site, "publication-2", lecture="Un texte nouveau.")
    report = light_check(2)
    assert (report.mode, report.map) == ("light", "new") and "/c/lecture/" not in course_site.requests
    assert sites.site_map(conn, info).kind == "tag"                      # learnt again from this check's pages
    assert light_check(3).mode == "map"
    # A map saved before Q9 (no kind) had dates: it still counts.
    conn.execute("UPDATE subjects SET site_map = ? WHERE id = ?",
                 ('{"url": "x", "etag": "e", "last_modified": "", "fingerprint": "f"}', info))
    assert sites.site_map(conn, info).kind == "dates"


@pytest.mark.parametrize("ending", ["-gzip", "-br", "--gzip"])
def test_a_compressed_map_keeps_the_sites_own_tag(tmp_path, course_site, ending):
    """Q9 (point 35): GitLab Pages sends the map's compressed copy (MkDocs's sitemap.xml.gz) with the publication's
    tag and "-gzip" inside its quotes, the pages with the tag alone (Technologie Internet, 2026-12-01)."""
    conn = db.connect(":memory:")
    start = publish_tagged(course_site, "publication-1")
    course_site.add("/c/sitemap.xml", site_map(pages=(), dates=False), "application/xml",
                    headers={"ETag": f'"publication-1{ending}"'})
    info = website(conn, start)
    assert check(conn, tmp_path, start, info, light=False).map == "new" and sites.site_map(conn, info).kind == "tag"
    # Round 2's code saved such a map "plain" (not used): the next check, a light one, reads pages and learns it.
    conn.execute("UPDATE subjects SET site_map = json_set(site_map, '$.kind', 'plain') WHERE id = ?", (info,))
    course_site.requests.clear()
    report = check(conn, tmp_path, start, info, light=True, now=NOW + timedelta(days=1))
    assert (report.mode, report.map) == ("light", "same") and "/c/" in course_site.requests
    assert sites.site_map(conn, info).kind == "tag"
    course_site.requests.clear()
    report = check(conn, tmp_path, start, info, light=True, now=NOW + timedelta(days=2))
    assert course_site.requests == ["/robots.txt", "/c/sitemap.xml"]      # 2 questions from then on
    assert (report.mode, report.map, report.requests) == ("map", "same", 2)


def test_the_map_moves_on_only_with_a_check_that_went_well(tmp_path, course_site):
    conn = db.connect(":memory:")
    start = publish(course_site)
    course_site.add("/c/sitemap.xml", site_map(), "application/xml")
    info = website(conn, start)
    check(conn, tmp_path, start, info, light=False)
    saved = sites.site_map(conn, info)
    course_site.add("/c/sitemap.xml", site_map("2026-11-27"), "application/xml")
    cancel = threading.Event()
    cancelled = check(conn, tmp_path, start, info, light=True, now=NOW + timedelta(days=1), cancel=cancel,
                      progress=lambda count, url: cancel.set())
    assert cancelled.stopped == "cancelled" and cancelled.map == "new"
    assert sites.site_map(conn, info) == saved            # so the next light check finds it new again
    assert check(conn, tmp_path, start, info, light=True, now=NOW + timedelta(days=1, hours=1)).mode == "light"
    # A map that gives no answer ends nothing, and the saved map stays.
    course_site.add("/c/sitemap.xml", "", "text/plain", status=500)
    course_site.requests.clear()
    failed = check(conn, tmp_path, start, info, light=True, now=NOW + timedelta(days=2))
    assert (failed.mode, failed.map) == ("light", "unknown") and "/c/" in course_site.requests
    assert sites.site_map(conn, info).fingerprint != saved.fingerprint    # the one of the check that went well


def test_where_the_map_is_looked_for(tmp_path, other_site):
    walker = SiteCrawler(tmp_path, "https://cours.example.ch/a/b/index.html", {}, FAST)
    walker.robots = RobotFileParser()
    walker.robots.parse(["User-agent: *", "Sitemap: https://cours.example.ch/maps/site.xml",
                         f"Sitemap: {other_site.url}/sitemap.xml"])      # another site's map: never
    assert walker._map_candidates() == [
        "https://cours.example.ch/maps/site.xml", "https://cours.example.ch/a/b/sitemap.xml",
        "https://cours.example.ch/a/sitemap.xml", "https://cours.example.ch/sitemap.xml"]


# ----- Q8c: the school account's own pause -----

def test_the_school_account_has_its_own_pause(qapp, tmp_path, course_site, other_site):
    assert load_config(tmp_path / "config.json")["cyberlearn"]["delay_seconds"] == moodle.PAUSE_SECONDS == 1
    assert [moodle.pause_of(group) for group in ({}, {"delay_seconds": 0}, {"delay_seconds": 600},
                                                 {"delay_seconds": "x"}, None)] == [1, 1, 60, 1, 1]
    pretend_moodle(course_site, other_site)
    course_site.required_cookie = COOKIE
    conn = db.connect(":memory:")
    window = cyberlearn_window(conn, tmp_path, course_site)     # the websites' pause: FAST, 0 s
    window.login.session = Session("127.0.0.1", [("MoodleSession", "abc", "127.0.0.1", "/")], "Mozilla/5.0", NOW)
    window.cyberlearn.read_courses()
    assert window.cyberlearn.reader.settings.delay_seconds == 1 and window.crawl_settings.delay_seconds == 0
    window.cyberlearn.cancel()
    wait = time.monotonic() + 10
    while window.cyberlearn.busy() and time.monotonic() < wait:
        qapp.processEvents()
    assert not window.cyberlearn.busy()
    # Settings, My school account (38b; Advanced until then): the next download follows at once; the websites keep
    # theirs.
    page = window.settings_page
    type_in(field(page, "school_delay_seconds"), "3")
    assert window.config["cyberlearn"]["delay_seconds"] == 3 and window.cyberlearn.pause == 3
    assert window.crawl_settings.delay_seconds == 0
    window.close()


def test_the_add_subject_window_says_each_pause(qapp, tmp_path):
    dialog = AddSubjectDialog(tmp_path, {}, 3, school_pause=1)
    try:
        assert "every 3 s" in dialog.url_note.text() and "every 1 s" in dialog.course_note.text()
    finally:
        dialog.deleteLater()


def test_an_answer_that_asks_to_slow_down_still_slows_the_school_account(course_site):
    answers = [(429, "text/plain", b"slow down", {"Retry-After": "1"})]
    course_site.answer_with("/course/view.php?id=7", lambda: answers.pop() if answers else (
        200, "text/html; charset=utf-8", b"<html><body class='pagelayout-course'>Cours</body></html>", {}))
    http = moodle.make_http([("MoodleSession", "abc", "127.0.0.1", "/")], "Mozilla/5.0", "127.0.0.1")
    reader = moodle.Reader(course_site.url, http, CrawlSettings(delay_seconds=moodle.PAUSE_SECONDS))
    started = time.monotonic()
    reader.page(course_site.url + "/course/view.php?id=7")
    # The site's wait (1 s), then the pause before the second request (1 s): the same page, read.
    assert course_site.requests.count("/course/view.php?id=7") == 2 and time.monotonic() - started >= 2
    course_site.answer_with("/course/view.php?id=7", lambda: (429, "text/plain", b"slow down", {"Retry-After": "1"}))
    with pytest.raises(moodle.SlowDown):
        reader.page(course_site.url + "/course/view.php?id=7")
