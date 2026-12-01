"""Checks for part 5d2 (stage 2), the website downloads: P23 two files with one name (a number, names compared without
case), P24 a file in use (skipped, tried again later; the rest is saved), P25 a document never replaced by a page,
P26 one bad link and the sites' rules (robots.txt with an error, redirections, Crawl-delay), P27 code in web lessons
keeps its lines. Against small web sites on this PC (no internet)."""
import hashlib
from datetime import datetime

from app import db, extract
from app.web import crawler, moodle, sites
from app.web.crawler import CrawlSettings
from tests.test_crawler import FAST, page, pdf_bytes
from tests.test_cyberlearn_files import COOKIE, pretend_moodle, reader_for

NOW = datetime(2026, 11, 25, 10, 0)


def website(conn, url: str) -> int:
    sites.set_start_url(conn, "Info", url)
    return sites.subject_by_name(conn, "Info")["id"]


def check(conn, folder, start: str, subject_id: int):
    """One check, saved like the app does (with the paths already taken: P23)."""
    report = crawler.crawl(folder, start, sites.known_pages(conn, subject_id), FAST,
                           deleted=sites.deleted_urls(conn, subject_id), taken=sites.taken_paths(conn, subject_id))
    sites.save_report(conn, subject_id, report, NOW)
    return report


def saved(report) -> dict:
    return {result.url.rsplit("/", 1)[1]: (result.status, result.rel_path) for result in report.results}


# ----- P23: two files, one name -----

def test_two_addresses_never_share_one_file(tmp_path, course_site):
    course_site.add("/c/", page("Cours", '<a href="TP1.pdf">TP 1</a> <a href="a.html">A</a>'))
    course_site.add("/c/TP1.pdf", pdf_bytes("TP 1, version A"), "application/pdf")
    course_site.add("/c/a.html", page("A"))
    conn = db.connect(":memory:")
    start = course_site.url + "/c/"
    info = website(conn, start)
    check(conn, tmp_path, start, info)
    # The site adds "tp1.pdf" (one file with "TP1.pdf" on Windows), and "a.html" leaves it (its file stays).
    course_site.add("/c/", page("Cours", '<a href="TP1.pdf">TP 1</a> <a href="tp1.pdf">tp 1</a>'))
    course_site.add("/c/tp1.pdf", pdf_bytes("TP 1, version B"), "application/pdf")
    del course_site.pages["/c/a.html"]
    second = saved(check(conn, tmp_path, start, info))
    assert second["a.html"][0] == "removed" and second["tp1.pdf"] == ("new", "Site web/tp1 (2).pdf")
    # Later "A.html" comes: the removed page's file is still on your PC, so it is not taken.
    course_site.add("/c/", page("Cours", '<a href="TP1.pdf">TP 1</a> <a href="tp1.pdf">tp 1</a> <a href="A.html">A</a>'))
    course_site.add("/c/A.html", page("Autre A"))
    assert saved(check(conn, tmp_path, start, info))["A.html"] == ("new", "Site web/A (2).html")
    assert "version A" in pymupdf_text(tmp_path / "Site web/TP1.pdf")
    assert "version B" in pymupdf_text(tmp_path / "Site web/tp1 (2).pdf")
    assert "Autre A" not in (tmp_path / "Site web/a.html").read_text(encoding="utf-8")


def pymupdf_text(path) -> str:
    import pymupdf

    with pymupdf.open(path) as document:
        return document[0].get_text()


def test_two_files_on_another_site_with_one_name(tmp_path, other_site):
    other_site.add("/a/slides.pdf", pdf_bytes("A"), "application/pdf")
    other_site.add("/b/Slides.pdf", pdf_bytes("B"), "application/pdf")
    conn = db.connect(":memory:")
    info = website(conn, "https://s.ch/c/")
    sites.save_report(conn, info, crawler.CrawlReport("https://s.ch/c/", external=[
        crawler.ExternalLink(other_site.url + "/a/slides.pdf", "https://s.ch/c/"),
        crawler.ExternalLink(other_site.url + "/b/Slides.pdf", "https://s.ch/c/")]), NOW)
    rows = sites.list_external(conn)
    paths = []
    for row in rows:
        rel_path, etag, last_modified = crawler.download_external(tmp_path, row["url"], FAST,
                                                                  taken=sites.external_paths(conn, row["id"])[1])
        sites.mark_external_downloaded(conn, row["id"], rel_path, etag, last_modified)
        paths.append(rel_path.rsplit("/", 1)[1])
    assert paths == ["slides.pdf", "Slides (2).pdf"]
    # A new version of the first one takes its own place again.
    own_path, taken = sites.external_paths(conn, rows[0]["id"])
    assert crawler.download_external(tmp_path, rows[0]["url"], FAST, taken=taken, own_path=own_path)[0] == own_path


def test_two_cyberlearn_files_with_one_name(tmp_path):
    work = moodle.CourseDownload(tmp_path, reader_for_nothing(), 7, "TI", {}, {"Cyberlearn/Semaine 1/Cours.pdf"})
    item = moodle.Item("resource:2", "file", "https://cyberlearn.example/x", "Cours", "Semaine 1")
    assert work._new_path(item, "cours.pdf") == "Cyberlearn/Semaine 1/cours (2).pdf"
    assert work._new_path(item, "COURS.pdf") == "Cyberlearn/Semaine 1/COURS (3).pdf"


def test_a_very_long_path_gets_a_short_name(tmp_path):
    """C3b: past MAX_PATH_LENGTH, a file is saved in its source's folder, "_longs", under a name made from its key
    (a website's address, a Cyberlearn item's key) with its own type."""
    long_name = "Cyberlearn/Semaine 1/" + "x" * crawler.MAX_PATH_LENGTH + ".pdf"
    code = hashlib.sha1(b"resource:2").hexdigest()[:12]
    assert crawler.shortened(tmp_path, "Cyberlearn/cours.pdf", moodle.FOLDER, "resource:2") == "Cyberlearn/cours.pdf"
    assert crawler.shortened(tmp_path, long_name, moodle.FOLDER, "resource:2") == f"Cyberlearn/_longs/{code}.pdf"
    # Each name stays under safe_name()'s own limit: the whole path is what is too long.
    work = moodle.CourseDownload(tmp_path, reader_for_nothing(), 7, "TI", {}, set())
    item = moodle.Item("resource:2", "file", "https://cyberlearn.example/x", "Cours", "S" * 70,
                       "F" * 70 + "/" + "G" * 70)
    assert work._new_path(item, "c" * 70 + ".pdf") == f"Cyberlearn/_longs/{code}.pdf"


def reader_for_nothing() -> moodle.Reader:
    return moodle.Reader("https://cyberlearn.example", moodle.make_http([], ""), FAST)


# ----- P24: a file in use -----

def test_a_file_in_use_is_skipped_and_the_rest_is_saved(tmp_path, course_site):
    course_site.add("/c/", page("Cours", '<a href="serie.pdf">Série</a> <a href="b.html">B</a>'))
    course_site.add("/c/serie.pdf", pdf_bytes("Série, version 1"), "application/pdf")
    course_site.add("/c/b.html", page("B"))
    conn = db.connect(":memory:")
    start = course_site.url + "/c/"
    info = website(conn, start)
    check(conn, tmp_path, start, info)
    course_site.add("/c/serie.pdf", pdf_bytes("Série, version 2"), "application/pdf")
    course_site.add("/c/b.html", page("B", "<p>Une nouvelle partie de la leçon.</p>"))
    with open(tmp_path / "Site web/serie.pdf", "rb"):     # open in the reader: Windows refuses to replace it
        report = check(conn, tmp_path, start, info)
    states = saved(report)
    assert states["serie.pdf"] == ("skipped", "Site web/serie.pdf")
    assert [result.problem for result in report.problems] == ["in_use"] and report.stopped == ""
    assert states["b.html"][0] == "changed" and report.retry == ""      # the check went well
    assert "version 1" in pymupdf_text(tmp_path / "Site web/serie.pdf")
    assert not (tmp_path / "Site web/serie.pdf.part").exists()
    # Closed again: the next check replaces it.
    assert saved(check(conn, tmp_path, start, info))["serie.pdf"][0] == "changed"
    assert "version 2" in pymupdf_text(tmp_path / "Site web/serie.pdf")


def test_a_cyberlearn_file_in_use_is_skipped(tmp_path, course_site, other_site):
    pretend_moodle(course_site, other_site)
    course_site.required_cookie = COOKIE
    folder = tmp_path / "Web"
    first = moodle.download_course(folder, reader_for(course_site), 7, "TI", {}, set())
    known = {result.key: moodle.KnownFile(result.key, result.kind, result.url, result.rel_path, result.etag,
                                          result.last_modified, result.fingerprint) for result in first.results}
    pretend_moodle(course_site, other_site, revision=2)
    with open(folder / "Cyberlearn/Généralités/Cours 1.pdf", "rb"):
        report = moodle.download_course(folder, reader_for(course_site), 7, "TI", known,
                                        {result.rel_path for result in first.results})
    assert [(result.key, result.problem) for result in report.problems] == [("resource:101", "in_use")]
    assert report.stopped == "" and report.count("document", "unchanged") == 6


# ----- P25: a document is never replaced by a page -----

def test_a_document_is_never_replaced_by_a_page(tmp_path, course_site):
    course_site.add("/c/", page("Cours", '<a href="cours.pdf">Cours</a> <a href="syllabus">Plan</a>'))
    course_site.add("/c/cours.pdf", pdf_bytes("Le cours"), "application/pdf")
    course_site.add("/c/syllabus", page("Plan du cours"))
    conn = db.connect(":memory:")
    start = course_site.url + "/c/"
    info = website(conn, start)
    check(conn, tmp_path, start, info)
    # The PDF's address now sends a login page as a normal answer; the plan's address now gives a PDF.
    course_site.add("/c/cours.pdf", page("Connexion", "<form>Mot de passe</form>"))
    course_site.add("/c/syllabus", pdf_bytes("Plan, en PDF"), "application/pdf")
    report = check(conn, tmp_path, start, info)
    states = saved(report)
    assert states["cours.pdf"] == ("skipped", "Site web/cours.pdf")
    assert [result.problem for result in report.problems] == ["not_document"]
    assert "Le cours" in pymupdf_text(tmp_path / "Site web/cours.pdf")
    assert states["syllabus"] == ("new", "Site web/syllabus.pdf")       # beside the page, never over it
    assert "Plan du cours" in (tmp_path / "Site web/syllabus.html").read_text(encoding="utf-8")


def test_a_cyberlearn_document_is_never_replaced_by_a_page(tmp_path, course_site, other_site):
    pretend_moodle(course_site, other_site)
    course_site.required_cookie = COOKIE
    course_site.add("/pluginfile.php/40/course/section/10/Plan%20du%20cours.pdf", page("Erreur", "<p>Fichier</p>"))
    report = moodle.download_course(tmp_path, reader_for(course_site), 7, "TI", {}, set())
    assert [(result.key, result.problem) for result in report.problems] == [
        ("file:40/course/section/10/Plan du cours.pdf", "not_document")]
    assert not (tmp_path / "Cyberlearn/Généralités/Plan du cours.pdf").exists()


# ----- P26: one bad link, and the sites' rules -----

def test_one_bad_link_does_not_stop_the_download(tmp_path, course_site):
    course_site.add("/c/", page("Cours", '<a href="http://host]/x">Cassé</a> <a href="a.html">A</a>'))
    course_site.add("/c/a.html", page("A"))
    report = crawler.crawl(tmp_path, course_site.url + "/c/", {}, FAST)
    assert report.stopped == "" and saved(report)["a.html"][0] == "new"


def test_robots_txt_with_a_server_error_means_nothing_is_read(tmp_path, course_site):
    course_site.add("/robots.txt", "", status=500)
    course_site.add("/c/", page("Cours"))
    report = crawler.crawl(tmp_path, course_site.url + "/c/", {}, FAST)
    assert (report.stopped, report.results) == ("unreachable", [])
    assert "/c/" not in course_site.requests and report.detail == "robots.txt: HTTP 500"


def test_redirections_follow_the_rules(tmp_path, course_site, other_site):
    course_site.add("/robots.txt", "User-agent: *\nDisallow: /c/prive/\n", "text/plain")
    course_site.add("/c/", page("Cours", '<a href="vers-prive.html">P</a> <a href="ailleurs.html">E</a>'
                                         ' <a href="boucle.html">B</a> <a href="nouveau.html">N</a>'
                                         ' <a href="casse.html">C</a>'))
    course_site.add("/c/casse.html", "", status=302, headers={"Location": "http://host]/x"})
    course_site.add("/c/vers-prive.html", "", status=302, headers={"Location": "/c/prive/notes.html"})
    course_site.add("/c/prive/notes.html", page("Privé"))
    course_site.add("/c/ailleurs.html", "", status=302, headers={"Location": other_site.url + "/page.html"})
    other_site.add("/page.html", page("Ailleurs"))
    course_site.add("/c/boucle.html", "", status=302, headers={"Location": "/c/boucle.html"})
    course_site.add("/c/nouveau.html", "", status=301, headers={"Location": "/c/neuf.html"})
    course_site.add("/c/neuf.html", page("Neuf"))
    report = crawler.crawl(tmp_path, course_site.url + "/c/", {}, FAST)
    problems = {result.url.rsplit("/", 1)[1]: result.problem for result in report.problems}
    assert problems == {"vers-prive.html": "robots", "ailleurs.html": "outside", "boucle.html": "error",
                        "casse.html": "error"}
    assert "/c/prive/notes.html" not in course_site.requests and other_site.requests == []
    assert saved(report)["neuf.html"] == ("new", "Site web/neuf.html")


def test_a_very_long_crawl_delay_is_capped(tmp_path, course_site):
    course_site.add("/robots.txt", "User-agent: *\nCrawl-delay: 3600\n", "text/plain")
    # Only robots.txt is read: no page (max_pages 0), and no map to look for (Q8b: a light check, a site with none).
    report = crawler.crawl(tmp_path, course_site.url + "/c/", {}, CrawlSettings(delay_seconds=0, max_pages=0),
                           light=True, site_map=crawler.SiteMap())
    assert report.delay_used == crawler.MAX_CRAWL_DELAY == 60 and course_site.requests == ["/robots.txt"]


def test_a_cyberlearn_redirection_written_wrong_is_one_problem(tmp_path, course_site, other_site):
    pretend_moodle(course_site, other_site)
    course_site.required_cookie = COOKIE
    course_site.add("/mod/resource/view.php?id=101&redirect=1", b"", "", 303, {"Location": "http://host]/x"})
    report = moodle.download_course(tmp_path, reader_for(course_site), 7, "TI", {}, set())
    assert [(result.key, result.problem) for result in report.problems] == [("resource:101", "error")]
    assert report.stopped == "" and report.count("document", "new") == 6


# ----- P27: code keeps its lines -----

CODE_PAGE = ("<html><body><h1>Les boucles</h1><p>Voici une boucle :</p>"
             "<pre><code>for i in range(3):\n    print(i)\n\nprint('fin')</code></pre>"
             "<div>Et en C :<pre>\nint main(void) {\n    return 0;\n}\n</pre></div></body></html>")


def test_code_in_a_web_lesson_keeps_its_lines():
    text = extract.html_to_text(CODE_PAGE.encode("utf-8")).text
    assert "for i in range(3):\n    print(i)\n\nprint('fin')" in text
    assert "Et en C : int main(void) {\n    return 0;\n}" in text


def test_the_lessons_fingerprint_does_not_change():
    # Before P27 a <pre> was read like any block: its spaces and line breaks joined. Its words are the same,
    # so no page saved before becomes "changed", and the analyses made already stay.
    before = CODE_PAGE.replace("<pre>", "<div>").replace("</pre>", "</div>")
    assert extract.html_to_text(CODE_PAGE.encode("utf-8")).fingerprint == extract.html_to_text(
        before.encode("utf-8")).fingerprint
