"""Checks for part 5e (stage 2): O21, the neutral words ("my school account") wherever you act; O23, one subject's
course from its card; P28, Cyberlearn's download: every file counts in the limit, https only and no session key in
an error text or the log, another site's file listed (never "log in again"), folders shown on the course page and
courses with one section per page. Against a pretend Moodle on this PC (no internet, never the real Cyberlearn)."""
import logging
from datetime import datetime

import requests

from app import db, i18n
from app.config import load_config
from app.ui.background import Job
from app.ui.cyberlearn_control import failed_work
from app.ui.main_window import MainWindow
from app.web import moodle, sites
from app.web.crawler import CrawlSettings
from tests.test_cyberlearn_files import COOKIE, moodle_page, pretend_moodle, reader_for
from tests.test_planner import add_subject
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

NOW = datetime(2026, 11, 25, 10, 0)
KEY_ERROR = ("HTTPSConnectionPool(host='cyberlearn.example', port=443): Max retries exceeded with url: "
             "/lib/ajax/service.php?sesskey=key123&info=core_course_get_enrolled_courses_by_timeline_classification")


# ----- O21: the neutral words -----

def test_only_the_calendars_how_to_names_cyberlearn():
    texts = {language: i18n.load_texts(language) for language in ("en", "fr", "ar")}
    naming = {key for language in texts for key, text in texts[language].items() if "cyberlearn" in text.lower()}
    # The calendar's how-to says where to find its address on the site itself; 38b: the platform's address says
    # Cyberlearn's is the default.
    assert naming == {"settings_calendar_how", "help_school_site"}
    # The button in the user's own words.
    assert [texts[language]["cyberlearn_download"] for language in ("en", "fr", "ar")] == [
        "Download from my school account", "Télécharger depuis mon compte d'école", "تحميل من حساب الدراسة"]


# ----- O23: one subject's course from its card -----

def test_a_subjects_card_downloads_its_course(qapp, tmp_path):
    conn = db.connect(":memory:")
    web, analyse, notes = add_subject(conn, "Web"), add_subject(conn, "Analyse"), add_subject(conn, "Notes")
    sites.set_start_url(conn, "Analyse", "https://example.org/analyse/")
    with conn:
        conn.execute("INSERT INTO calendar_courses (course, subject_id, confirmed, seen_at, moodle_id) VALUES"
                     " ('TI-2026', ?, 1, ?, 7)", (web, NOW.isoformat()))
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path / "Etudes", crawl_settings=CrawlSettings(delay_seconds=0),
                        config=load_config(config_path), config_path=config_path)
    MADE.append(window)
    courses, websites, searches = [], [], []
    window.cyberlearn.download = lambda subject_ids=None: courses.append(subject_ids)
    window.download_sites = lambda subjects, quiet=False: websites.append([row["name"] for row in subjects])
    window.scan_requested.connect(lambda: searches.append(True))
    window.check_subject("Web")          # its course (the login first, as the big button does)
    window.check_subject("Analyse")      # its website, as before
    window.check_subject("Notes")        # neither: the search of the folders, as before
    assert courses == [[web]] and websites == [["Analyse"]] and len(searches) == 1
    assert notes and analyse
    window.close()


# ----- P28: Cyberlearn's download -----

def test_every_file_counts_in_the_limit(tmp_path, course_site, other_site):
    pretend_moodle(course_site, other_site)
    course_site.required_cookie = COOKIE
    reader = moodle.Reader(course_site.url, reader_for(course_site).http, CrawlSettings(delay_seconds=0,
                                                                                        max_pages=3))
    report = moodle.download_course(tmp_path, reader, 7, "TI", {}, set())
    # The folder's files count too (before, only the course page's items did).
    assert report.stopped == "limit"
    assert sorted(result.rel_path.rsplit("/", 1)[1] for result in report.results) == [
        "Cours 1.pdf", "Plan du cours.pdf", "tp1.zip"]


def test_the_session_goes_only_by_https():
    http = moodle.make_http([("MoodleSession", "abc", "cyberlearn.example", "/")], "Mozilla/5.0", secure=True)
    assert [cookie.secure for cookie in http.cookies] == [True]
    reader = moodle.Reader("https://cyberlearn.example", http, CrawlSettings(delay_seconds=0))
    assert reader.secured("http://cyberlearn.example/pluginfile.php/4/a.pdf") == (
        "https://cyberlearn.example/pluginfile.php/4/a.pdf")
    assert reader.secured("http://other.example/a.pdf") == "http://other.example/a.pdf"   # never asked anyway


def test_no_session_key_in_an_error_text_or_the_log(qapp, tmp_path, caplog):
    assert "key123" not in moodle.safe(requests.ConnectionError(KEY_ERROR))
    job = Job(lambda progress: (_ for _ in ()).throw(requests.ConnectionError(KEY_ERROR)), failed=failed_work)
    results = []
    job.done.connect(results.append)
    with caplog.at_level(logging.INFO):
        job.run()          # in this thread: the error is logged, then given back
    assert results and "key123" not in caplog.text and "sesskey=…" in caplog.text
    conn = db.connect(":memory:")
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path / "Etudes", crawl_settings=CrawlSettings(delay_seconds=0),
                        config=load_config(config_path), config_path=config_path)
    MADE.append(window)
    shown = []
    window.cyberlearn.message.connect(shown.append)
    window.cyberlearn._failed(results[0])
    assert shown and "key123" not in shown[0]
    window.close()


def test_a_file_on_another_site_is_listed_not_a_new_login(tmp_path, course_site, other_site):
    pretend_moodle(course_site, other_site)
    course_site.required_cookie = COOKIE
    # "Cours 1" is a file on another site; the label's Word file goes there too.
    course_site.add("/mod/resource/view.php?id=101&redirect=1", b"", "", 303,
                    {"Location": other_site.url + "/cours1.pdf"})
    course_site.add("/pluginfile.php/47/mod_label/intro/lecture.docx", b"", "", 302,
                    {"Location": other_site.url + "/lecture.docx"})
    report = moodle.download_course(tmp_path, reader_for(course_site), 7, "TI", {}, set())
    assert report.stopped == "" and other_site.requests == []
    assert {other_site.url + "/cours1.pdf", other_site.url + "/lecture.docx"} <= {link.url for link in report.external}
    reader = reader_for(course_site)
    for login in ("https://login.eduid.ch/idp/profile/SAML2/Redirect/SSO", "https://aai-logon.hes-so.ch/idp/x",
                  f"{course_site.url}/login/index.php"):
        assert reader.is_login(login), login
    for elsewhere in (other_site.url + "/cours1.pdf", "https://authors.example.com/paper.pdf"):
        assert not reader.is_login(elsewhere), elsewhere


def test_a_folder_shown_on_the_course_page(tmp_path, course_site):
    url = course_site.url
    course_site.add("/course/view.php?id=9", moodle_page(
        '<ul><li id="section-0" class="section main"><h3 class="sectionname">Semaine 1</h3><ul class="section">'
        '<li class="activity folder modtype_folder" id="module-301" data-id="301">'
        '<div data-activityname="Exercices"><span class="instancename">Exercices</span></div>'
        f'<ul><li><a href="{url}/pluginfile.php/80/mod_folder/content/2/serie1.pdf?forcedownload=1">serie1.pdf</a>'
        f'</li><li><a href="{url}/pluginfile.php/80/mod_folder/content/2/corr/serie1_corr.pdf?forcedownload=1">'
        'serie1_corr.pdf</a></li></ul></li></ul></li></ul>'))
    course_site.add("/pluginfile.php/80/mod_folder/content/2/serie1.pdf?forcedownload=1", "%PDF s1", "application/pdf")
    course_site.add("/pluginfile.php/80/mod_folder/content/2/corr/serie1_corr.pdf?forcedownload=1", "%PDF c1",
                    "application/pdf")
    report = moodle.download_course(tmp_path, reader_for(course_site), 9, "X", {}, set())
    assert sorted((result.key, result.rel_path) for result in report.results) == [
        ("folder:301:corr/serie1_corr.pdf", "Cyberlearn/Semaine 1/Exercices/corr/serie1_corr.pdf"),
        ("folder:301:serie1.pdf", "Cyberlearn/Semaine 1/Exercices/serie1.pdf")]


def test_one_section_per_page_with_the_general_section_shown(tmp_path, course_site, caplog):
    # The general section is shown whole on the course page (an announcements forum); the others only as links.
    url = course_site.url
    course_site.add("/course/view.php?id=8", moodle_page(
        '<ul><li id="section-0" class="section main"><h3 class="sectionname">Généralités</h3><ul class="section">'
        f'<li class="activity forum modtype_forum" id="module-200"><a href="{url}/mod/forum/view.php?id=200">'
        '<span class="instancename">Annonces</span></a></li></ul></li>'
        '<li id="section-1" class="section main"><h3 class="sectionname">'
        f'<a href="{url}/course/section.php?id=51">Semaine 1</a></h3></li></ul>'))
    course_site.add("/course/section.php?id=51", moodle_page(
        '<ul><li id="section-1" class="section main"><h3 class="sectionname">Semaine 1</h3><ul class="section">'
        f'<li class="activity resource modtype_resource" id="module-201"><a href="{url}/mod/resource/view.php?id=201">'
        '<span class="instancename">Cours A</span></a></li></ul></li></ul>'))
    course_site.add("/mod/resource/view.php?id=201&redirect=1", b"", "", 303,
                    {"Location": url + "/pluginfile.php/70/mod_resource/content/1/a.pdf"})
    course_site.add("/pluginfile.php/70/mod_resource/content/1/a.pdf", "%PDF a", "application/pdf")
    with caplog.at_level(logging.INFO, logger="app.web.moodle"):
        report = moodle.download_course(tmp_path, reader_for(course_site), 8, "X", {}, set())
    assert [(result.rel_path, result.status) for result in report.results] == [("Cyberlearn/Semaine 1/a.pdf", "new")]
    assert ("Cyberlearn course 8: 3 section(s), 1 read on their own page, 2 activities, 0 folder(s) shown on the "
            "course page") in caplog.text
