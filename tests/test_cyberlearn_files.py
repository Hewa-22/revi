"""Checks for part 17c, your Cyberlearn courses' files: the course list (and its link to the calendar's
courses), a course page read like Moodle shows it, the polite download of only what is new or
changed, a session that ended, "Download from Cyberlearn" in the window (the login first when
needed), and the Add subject window's "A Cyberlearn course". All against a pretend Moodle on this PC."""
import json
from datetime import datetime

from PySide6.QtWidgets import QPushButton

from app import cyberlearn, db
from app.config import load_config
from app.ui.add_subject import SOURCE_CYBERLEARN, AddSubjectDialog, SubjectChoice, folder_name
from app.ui.login_control import Session
from app.ui.main_window import MainWindow
from app.ui.work_progress import WorkRing
from app.web import moodle
from app.web.crawler import CrawlSettings
from tests.test_planner import add_subject
from tests.test_study import wait_until
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

NOW = datetime(2026, 11, 18, 20, 0)
FAST = CrawlSettings(delay_seconds=0)
SERVICE = "/lib/ajax/service.php?sesskey=key123&info=core_course_get_enrolled_courses_by_timeline_classification"
COOKIE = "MoodleSession=abc"


def moodle_page(main: str, body: str = "pagelayout-course") -> str:
    return ('<html><head><title>Cyberlearn</title><script>M.cfg = {"wwwroot":"x","sesskey":"key123"};</script>'
            f'</head><body class="{body}"><nav><a href="/my/">Tableau de bord</a></nav>'
            f'<div id="page"><div role="main">{main}</div></div><aside>Utilisateurs en ligne : 12</aside></body></html>')


def course_page(site: str, other: str, label: bool = True) -> str:
    label_html = (f'<li class="activity label modtype_label" id="module-107"><div>Lisez '
                  f'<a href="{site}/pluginfile.php/47/mod_label/intro/lecture.docx">ceci</a> et '
                  f'<a href="{other}/docs/article.pdf">cet article</a>.</div></li>') if label else ""
    return moodle_page(f"""
<ul class="topics">
 <li id="section-0" class="section main"><h3 class="sectionname">Généralités</h3>
  <div class="summary"><a href="{site}/pluginfile.php/40/course/section/10/Plan%20du%20cours.pdf">Plan</a>
   <img src="{site}/pluginfile.php/40/course/section/10/banner.png"></div>
  <ul class="section">
   <li class="activity resource modtype_resource" id="module-101" data-id="101">
    <div class="activity-item" data-activityname="Cours 1"><a class="aalink" href="{site}/mod/resource/view.php?id=101">
     <span class="instancename">Cours 1<span class="accesshide"> Fichier</span></span></a></div></li>
   <li class="activity url modtype_url" id="module-104"><a href="{site}/mod/url/view.php?id=104">
     <span class="instancename">Annexe</span></a></li>
   <li class="activity url modtype_url" id="module-106"><a href="{site}/mod/url/view.php?id=106">
     <span class="instancename">Vidéo</span></a></li>
  </ul></li>
 <li id="section-1" class="section main"><h3 class="sectionname"><a href="#section-1">Semaine 1</a></h3>
  <ul class="section">
   <li class="activity folder modtype_folder" id="module-102"><a href="{site}/mod/folder/view.php?id=102">
     <span class="instancename">TP</span></a></li>
   <li class="activity page modtype_page" id="module-103"><a href="{site}/mod/page/view.php?id=103">
     <span class="instancename">Consignes</span></a></li>
   <li class="activity assign modtype_assign" id="module-105"><a href="{site}/mod/assign/view.php?id=105">
     <span class="instancename">TP 1</span></a></li>
   {label_html}
   <li class="activity resource modtype_resource" id="module-108"><span class="instancename">Cours 2</span>
     <div class="availabilityinfo">Disponible dès le 1 décembre 2026</div></li>
  </ul></li>
</ul>""")


def pretend_moodle(site, other, revision: int = 1) -> None:
    """A course (number 7) with every kind of thing 17c reads."""
    url = site.url
    site.add("/my/", moodle_page("<h2>Tableau de bord</h2>", "pagelayout-mydashboard"))
    old = int(datetime(2025, 1, 31).timestamp())
    site.add("POST " + SERVICE, json.dumps([{"error": False, "data": {"courses": [
        {"id": 7, "shortname": "TI-2026", "fullname": "Technologies Internet (2026-2027)", "enddate": 0},
        {"id": 8, "shortname": "OLD", "fullname": "Ancien cours", "enddate": old},
        {"id": 9, "shortname": "ELN", "fullname": "Electronique (2026-2027)", "enddate": 0}]}}]),
             "application/json")
    site.add("/course/view.php?id=7", course_page(url, other.url))
    pdf = f"/pluginfile.php/55/mod_resource/content/{revision}/Cours%201.pdf"
    site.add("/mod/resource/view.php?id=101&redirect=1", b"", "", 303, {"Location": url + pdf})
    site.add(pdf, f"%PDF-1.4 cours 1, version {revision}", "application/pdf")
    site.add("/pluginfile.php/40/course/section/10/Plan%20du%20cours.pdf", "%PDF-1.4 plan", "application/pdf")
    site.add("/pluginfile.php/40/course/section/10/banner.png", b"\x89PNG banner", "image/png")
    site.add("/mod/folder/view.php?id=102", moodle_page(
        f'<a href="{url}/pluginfile.php/56/mod_folder/content/3/tp1.zip?forcedownload=1">tp1.zip</a>'
        f'<a href="{url}/pluginfile.php/56/mod_folder/content/3/code/main.c?forcedownload=1">main.c</a>'
        f'<a href="{url}/mod/folder/download_folder.php?id=102">Télécharger le dossier</a>'))
    site.add("/pluginfile.php/56/mod_folder/content/3/tp1.zip?forcedownload=1", b"PK zip", "application/zip")
    site.add("/pluginfile.php/56/mod_folder/content/3/code/main.c?forcedownload=1", "int main(void) {}", "text/plain")
    site.add("/mod/page/view.php?id=103", moodle_page(
        '<h2>Consignes</h2><div class="activity-header">Fait : Afficher</div>'
        '<div class="box generalbox"><p>Rendez le TP 1 avant le vendredi 27 novembre.</p>'
        f'<a href="{url}/pluginfile.php/58/mod_page/content/2/schema.png">schéma</a></div>'))
    site.add("/pluginfile.php/58/mod_page/content/2/schema.png", b"\x89PNG schema", "image/png")
    site.add("/mod/assign/view.php?id=105", moodle_page(
        '<div class="activity-description" id="intro"><div class="box generalbox"><p>Énoncé du TP</p></div>'
        f'<a href="{url}/pluginfile.php/59/mod_assign/introattachment/0/enonce.pdf?forcedownload=1">enonce.pdf</a>'
        '</div><table><tr><td>'
        f'<a href="{url}/pluginfile.php/59/assignsubmission_file/submission_files/9/mon_rendu.pdf?forcedownload=1">'
        'mon_rendu.pdf</a></td></tr></table>'))
    site.add("/pluginfile.php/59/mod_assign/introattachment/0/enonce.pdf?forcedownload=1", "%PDF-1.4 enonce",
             "application/pdf")
    site.add("/mod/url/view.php?id=104&redirect=1", b"", "", 303, {"Location": other.url + "/docs/annexe.pdf"})
    site.add("/mod/url/view.php?id=106&redirect=1", b"", "", 303, {"Location": "https://video.example.org/watch?v=1"})
    site.add("/pluginfile.php/47/mod_label/intro/lecture.docx", b"PK docx", "application/octet-stream")


def reader_for(site, cookie: str = "abc", domain: str = "127.0.0.1") -> moodle.Reader:
    http = moodle.make_http([("MoodleSession", cookie, domain, "/")], "Mozilla/5.0", "127.0.0.1")
    return moodle.Reader(site.url, http, FAST)


def files_in(folder) -> list[str]:
    return sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file())


def test_your_course_list_and_its_link_to_the_calendar(course_site, other_site):
    pretend_moodle(course_site, other_site)
    course_site.required_cookie = COOKIE
    found = moodle.read_courses(reader_for(course_site), NOW.timestamp())
    assert [(course.id, course.shortname) for course in found] == [(7, "TI-2026"), (9, "ELN")]  # 8 ended long ago
    conn = db.connect(":memory:")
    web, electronique = add_subject(conn, "Web"), add_subject(conn, "Electronique")
    with conn:   # a course of the calendar (17a), already linked to a subject
        conn.execute("INSERT INTO calendar_courses (course, subject_id, confirmed, seen_at) VALUES (?, ?, 1, ?)",
                     ("TI-2026", web, NOW.isoformat()))
    assert cyberlearn.save_courses(conn, found, NOW) == ["Electronique (2026-2027)"]
    courses = {course.course: course for course in cyberlearn.courses(conn)}
    assert courses["TI-2026"].moodle_id == 7 and courses["TI-2026"].title == "Technologies Internet (2026-2027)"
    assert courses["ELN"].proposed == electronique and not courses["ELN"].confirmed
    assert [row["moodle_id"] for row in cyberlearn.to_download(conn)] == [7]
    assert [course.course for course in cyberlearn.free_courses(conn)] == ["ELN"]
    # Reading it again changes nothing; the calendar later finding a course by its full name takes its row.
    assert cyberlearn.save_courses(conn, found, NOW) == []
    cyberlearn.sync(conn, cyberlearn.parse(
        "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:1@x\r\nSUMMARY:TP 2 is due\r\nCATEGORIES:Electronique (2026-2027)\r\n"
        "DTSTART:20261201T120000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"), NOW)
    assert sorted(course.course for course in cyberlearn.courses(conn)) == ["Electronique (2026-2027)", "TI-2026"]
    # The dashboard's list does not answer: the profile page's list is read instead.
    course_site.add("POST " + SERVICE, json.dumps([{"error": True, "exception": {"errorcode": "unknown"}}]),
                    "application/json")
    course_site.add("/user/profile.php?showallcourses=1", moodle_page(
        '<a href="/user/view.php?id=3&amp;course=7">Technologies Internet (2026-2027)</a>'
        '<a href="/user/view.php?id=3&amp;course=1">Cyberlearn</a>'))
    found = moodle.read_courses(reader_for(course_site), NOW.timestamp())
    assert [(course.id, course.fullname) for course in found] == [(7, "Technologies Internet (2026-2027)")]


def test_a_course_is_downloaded_politely_and_only_what_changed(tmp_path, course_site, other_site):
    pretend_moodle(course_site, other_site)
    course_site.required_cookie = COOKIE
    folder = tmp_path / "Web"
    report = moodle.download_course(folder, reader_for(course_site), 7, "TI", {}, set())
    assert files_in(folder) == sorted([
        "Cyberlearn/Généralités/Cours 1.pdf", "Cyberlearn/Généralités/Plan du cours.pdf",
        "Cyberlearn/Semaine 1/Consignes.html", "Cyberlearn/Semaine 1/Consignes/schema.png",
        "Cyberlearn/Semaine 1/TP/code/main.c", "Cyberlearn/Semaine 1/TP/tp1.zip",
        "Cyberlearn/Semaine 1/TP 1/enonce.pdf", "Cyberlearn/Semaine 1/lecture.docx"])
    # Never your own submission, never a picture shown in a text, never a document of another site.
    assert not any("mon_rendu" in path or "banner" in path for path in course_site.requests)
    assert sorted(link.url for link in report.external) == [other_site.url + "/docs/annexe.pdf",
                                                            other_site.url + "/docs/article.pdf"]
    assert other_site.requests == [] and report.stopped == ""
    assert report.count("document", "new") == 7 and report.count("page", "new") == 1
    page = (folder / "Cyberlearn/Semaine 1/Consignes.html").read_text(encoding="utf-8")
    assert "vendredi 27 novembre" in page and "Afficher" not in page and "en ligne" not in page

    # Saved, then downloaded again: nothing changed, and a file whose address holds its revision is
    # not even asked for again.
    conn = db.connect(":memory:")
    web = add_subject(conn, "Web")
    cyberlearn.save_files(conn, web, 7, report, NOW)
    course_site.requests.clear()
    known = cyberlearn.known_files(conn, web, 7)
    again = moodle.download_course(folder, reader_for(course_site), 7, "TI", known, cyberlearn.used_paths(conn, web))
    assert {result.status for result in again.results} == {"unchanged"} and len(again.results) == 8
    assert not [path for path in course_site.requests if "/mod_resource/content/" in path or "/mod_folder/content/" in path]

    # The teacher replaces "Cours 1" and removes the label: changed (same place), and removed (the file stays).
    pretend_moodle(course_site, other_site, revision=2)
    course_site.add("/course/view.php?id=7", course_page(course_site.url, other_site.url, label=False))
    third = moodle.download_course(folder, reader_for(course_site), 7, "TI", cyberlearn.known_files(conn, web, 7),
                                   cyberlearn.used_paths(conn, web))
    statuses = {result.rel_path: result.status for result in third.results if result.status != "unchanged"}
    assert statuses == {"Cyberlearn/Généralités/Cours 1.pdf": "changed", "Cyberlearn/Semaine 1/lecture.docx": "removed"}
    assert (folder / "Cyberlearn/Généralités/Cours 1.pdf").read_text() == "%PDF-1.4 cours 1, version 2"
    cyberlearn.save_files(conn, web, 7, third, NOW)
    assert (folder / "Cyberlearn/Semaine 1/lecture.docx").exists()
    rows = dict(conn.execute("SELECT item_key, status FROM cyberlearn_files").fetchall())
    assert rows["file:47/mod_label/intro/lecture.docx"] == "removed" and rows["resource:101"] == "ok"
    listed = conn.execute("SELECT url, folder, status FROM external_files ORDER BY url").fetchall()
    assert [tuple(row) for row in listed] == [(other_site.url + "/docs/annexe.pdf", "Cyberlearn", "listed"),
                                              (other_site.url + "/docs/article.pdf", "Cyberlearn", "listed")]


def test_one_dead_link_does_not_stop_removed_from_the_course(tmp_path, course_site, other_site):
    # 41i: only a folder, an assignment or a page that could not be read hides what was removed.
    pretend_moodle(course_site, other_site)
    folder = tmp_path / "Web"
    conn = db.connect(":memory:")
    web = add_subject(conn, "Web")
    cyberlearn.save_files(conn, web, 7, moodle.download_course(folder, reader_for(course_site), 7, "TI", {}, set()), NOW)
    known, used = cyberlearn.known_files(conn, web, 7), cyberlearn.used_paths(conn, web)
    course_site.add("/course/view.php?id=7", course_page(course_site.url, other_site.url, label=False))
    course_site.add("/mod/resource/view.php?id=101&redirect=1", "gone", status=404)
    report = moodle.download_course(folder, reader_for(course_site), 7, "TI", known, set(used))
    statuses = {result.key: result.status for result in report.results if result.status != "unchanged"}
    assert statuses == {"resource:101": "error", "file:47/mod_label/intro/lecture.docx": "removed"}
    course_site.add("/mod/folder/view.php?id=102", "gone", status=404)
    report = moodle.download_course(folder, reader_for(course_site), 7, "TI", known, set(used))
    assert not [result for result in report.results if result.status == "removed"]
    assert {result.key for result in report.results if result.status == "error"} == {"resource:101", "folder:102"}

def test_a_session_that_ended_stops_the_download(tmp_path, course_site, other_site):
    pretend_moodle(course_site, other_site)
    course_site.required_cookie = COOKIE
    report = moodle.download_course(tmp_path, reader_for(course_site, cookie="old"), 7, "TI", {}, set())
    assert report.stopped == "login" and report.results == []
    assert course_site.requests == ["/course/view.php?id=7"]          # nothing more after the login page
    assert moodle.read_courses(reader_for(course_site, domain=""), 0)     # a cookie without a domain is Cyberlearn's
    # A page that is not the course (hidden, or "enrol first"): an error, and nothing counts as removed.
    course_site.add("/course/view.php?id=7", moodle_page("<p>Ce cours n'est pas disponible.</p>"))
    known = {"resource:101": moodle.KnownFile("resource:101", "document", "x", "Cyberlearn/a.pdf")}
    report = moodle.download_course(tmp_path, reader_for(course_site), 7, "TI", known, set())
    assert report.stopped == "error" and report.results == []


def make_window(conn, tmp_path, site) -> MainWindow:
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path / "Etudes", crawl_settings=FAST, config=load_config(config_path),
                        config_path=config_path)
    window.config["cyberlearn"]["site"] = site.url
    MADE.append(window)
    return window


def test_download_from_cyberlearn_logs_in_first_and_reports(qapp, tmp_path, course_site, other_site):
    pretend_moodle(course_site, other_site)
    course_site.required_cookie = COOKIE
    conn = db.connect(":memory:")
    web = add_subject(conn, "Web")
    with conn:
        conn.execute("INSERT INTO calendar_courses (course, subject_id, confirmed, seen_at) VALUES (?, ?, 1, ?)",
                     ("TI-2026", web, NOW.isoformat()))
    window = make_window(conn, tmp_path, course_site)
    assert not window.cyberlearn_button.isHidden()               # a course is known: the button shows
    reports, logins = [], []

    def pretend_login() -> None:
        # The first login brings an old session: Cyberlearn shows its login page, and the app asks again.
        logins.append(True)
        cookie = "old" if len(logins) == 1 else "abc"
        window.login.finish(Session("127.0.0.1", [("MoodleSession", cookie, "127.0.0.1", "/")], "Mozilla/5.0", NOW))

    window.login.open_window = pretend_login
    window.show_report = reports.append
    window.cyberlearn.download()
    # F2: no progress window; the progress goes around the "Download from Cyberlearn" buttons.
    settings_button = window.settings_page.findChild(QPushButton, "cyberlearn_download")
    assert window.cyberlearn.work.busy and not window.cyberlearn_ring.isHidden()
    assert not settings_button.findChild(WorkRing).isHidden()
    wait_until(qapp, lambda: reports, seconds=20)
    assert not window.cyberlearn.work.busy and window.cyberlearn_ring.isHidden()
    assert len(logins) == 2 and window.login.logged_in()
    dialog = reports[0]
    assert (tmp_path / "Etudes/Web/Cyberlearn/Généralités/Cours 1.pdf").exists()
    assert conn.execute("SELECT COUNT(*) FROM cyberlearn_files WHERE subject_id = ? AND status = 'ok'",
                        (web,)).fetchone()[0] == 8
    assert dialog.windowTitle() == "My school account: what was downloaded"   # O21: the neutral words
    assert [course.files for course in cyberlearn.courses(conn) if course.course == "TI-2026"] == [8]
    window.close()


def test_no_linked_course_opens_settings(qapp, tmp_path, course_site, other_site):
    pretend_moodle(course_site, other_site)
    conn = db.connect(":memory:")
    window = make_window(conn, tmp_path, course_site)
    window.login.session = Session("127.0.0.1", [], "Mozilla/5.0", NOW)
    window.cyberlearn.download()
    wait_until(qapp, lambda: not window.cyberlearn.busy())
    assert window.pages.currentWidget() is window.settings_page
    courses = cyberlearn.courses(conn)
    assert len(courses) == 2 and not any(course.confirmed for course in courses)   # their subjects still to choose
    window.close()


def test_add_a_subject_from_a_cyberlearn_course(qapp, tmp_path, course_site, other_site):
    assert folder_name("Technologies Internet (2026-2027)") == "Technologies Internet"
    assert folder_name("Réseaux: TCP/IP") == "Réseaux TCP IP"
    dialog = AddSubjectDialog(tmp_path, {}, 3)
    MADE.append(dialog)
    dialog.source_buttons[SOURCE_CYBERLEARN].setChecked(True)
    assert dialog.read_button.isVisibleTo(dialog) and not dialog.course_combo.isVisibleTo(dialog)
    asked = []
    dialog.courses_requested.connect(lambda: asked.append(True))
    dialog.read_button.click()
    assert asked and not dialog.read_button.isEnabled()
    dialog.set_courses([cyberlearn.Course("ELN", None, None, False, 0, 9, "Electronique (2026-2027)")])
    assert dialog.course_combo.isVisibleTo(dialog) and dialog.name_edit.text() == "Electronique"
    assert dialog.problem() == "" and dialog.choice().course == "ELN"

    pretend_moodle(course_site, other_site)
    conn = db.connect(":memory:")
    window = make_window(conn, tmp_path, course_site)
    cyberlearn.save_courses(conn, [moodle.MoodleCourse(9, "ELN", "Electronique (2026-2027)")], NOW)
    started = []
    window.cyberlearn.download = lambda subject_ids=None: started.append(subject_ids)

    def answer(dialog) -> bool:
        assert [dialog.course_combo.itemData(index) for index in range(dialog.course_combo.count())] == ["ELN"]
        dialog.source_buttons[SOURCE_CYBERLEARN].setChecked(True)
        return True

    window.ask_add_subject = answer
    window.add_subject()
    subject = conn.execute("SELECT id FROM subjects WHERE name = 'Electronique'").fetchone()["id"]
    assert (tmp_path / "Etudes/Electronique").is_dir() and started == [[subject]]
    linked = [course for course in cyberlearn.courses(conn) if course.course == "ELN"][0]
    assert linked.confirmed and linked.subject_id == subject
    window.create_subject(SubjectChoice(SOURCE_CYBERLEARN, "Autre", "", 1, ""))   # no course: only a folder
    window.close()


def test_a_course_that_shows_one_section_per_page(tmp_path, course_site):
    url = course_site.url
    course_site.add("/course/view.php?id=8", moodle_page(
        '<ul><li id="section-0" class="section main"><h3 class="sectionname">Généralités</h3></li>'
        '<li id="section-1" class="section main"><h3 class="sectionname">'
        f'<a href="{url}/course/view.php?id=8&amp;section=1">Semaine 1</a></h3></li></ul>'))
    course_site.add("/course/view.php?id=8&section=1", moodle_page(
        '<ul><li id="section-1" class="section main"><h3 class="sectionname">Semaine 1</h3><ul class="section">'
        f'<li class="activity resource modtype_resource" id="module-201"><a href="{url}/mod/resource/view.php?id=201">'
        '<span class="instancename">Cours A</span></a></li></ul></li></ul>'))
    course_site.add("/mod/resource/view.php?id=201&redirect=1", b"", "", 303,
                    {"Location": url + "/pluginfile.php/70/mod_resource/content/1/a.pdf"})
    course_site.add("/pluginfile.php/70/mod_resource/content/1/a.pdf", "%PDF a", "application/pdf")
    report = moodle.download_course(tmp_path, reader_for(course_site), 8, "X", {}, set())
    assert [(result.rel_path, result.status) for result in report.results] == [("Cyberlearn/Semaine 1/a.pdf", "new")]
