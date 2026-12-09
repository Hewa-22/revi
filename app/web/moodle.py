"""
Reads your own Cyberlearn courses (HES-SO's Moodle) with the session of the login window, and
downloads their files (part 17c): only when you click "Download from Cyberlearn", one request at a
time with the website downloader's pause, and only what is new or changed.

What is taken from a course page:
  - "File" activities, the files of "Folder" activities, the files attached to an assignment's
    description, and the files linked in the course's texts (section summaries, labels, pages):
    every type (the app reads PDF, Word, PowerPoint and pictures; the others are only kept);
  - "Page" activities: the teacher's text, saved as a small web page;
  - documents on other sites (a "URL" activity, or a link in a text): only listed, like a
    website's "Files on other sites" (Stage 3).
Pictures shown inside a text (a course's banner) are part of that text: not downloaded.
Everything is saved in <subject>/Cyberlearn/<section>/. Part 17d also reads the "available from"
notes of what is not open yet (app/announced.py makes that day a required update).

Like crawler.py, this file knows nothing about windows or the database.
"""
import hashlib
import html
import logging
import re
import threading
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, quote, unquote, urlsplit

from bs4 import BeautifulSoup

from app import announced, extract
from app.config import number_in
from app.web import crawler
from app.web.crawler import Cancelled, CrawlReport, CrawlSettings, ExternalLink, PageResult

# C2f: requests is imported where it is used (about 0.13 s of the app's start); here only for the annotations.
if TYPE_CHECKING:
    import requests

logger = logging.getLogger(__name__)

FOLDER = "Cyberlearn"
MAX_REDIRECTS = 5
COURSE_LIST = "core_course_get_enrolled_courses_by_timeline_classification"
SESSKEY = re.compile(r'"sesskey"\s*:\s*"([^"]+)"')
MODULE = re.compile(r"/mod/(\w+)/view\.php$")
# Courses that ended longer ago than this are left out of your list (last year's courses).
ENDED_DAYS = 120
LOGIN_PATHS = ("/login/", "/auth/")
LOGIN_ERRORS = {"servicerequireslogin", "requireloginerror", "invalidsesskey", "sitepolicynotagreed"}
# A file's address that holds its revision: the same address is the same file.
REVISIONED = re.compile(r"/mod_(resource|folder)/content/\d+/")
FOLDER_FILE = re.compile(r"/mod_folder/content/\d+/(.+)$")
# The files of an assignment's own description (never your submissions or their feedback).
ASSIGNMENT_AREAS = ("/mod_assign/introattachment/", "/mod_assign/intro/", "/mod_assign/activityattachment/")
ITEM_KINDS = ("resource", "folder", "page", "assign", "url")
SECTION_PATHS = ("/course/view.php", "/course/section.php")
# P28: a redirection to another site is "log in first" only when it goes to a login site (SWITCH edu-ID, the
# school's login, an identity provider); another site's file is listed like the files on other sites.
IDENTITY = re.compile(r"(^|[./-])(login|logon|signin|sso|saml2?|shibboleth|idp|cas|oauth2?|authorize|wayf|adfs)"
                      r"([./?-]|$)")
# P28: the session's key in an address (the course list's request): never in an error text, the log or a message.
# 41e: nor the calendar's key (its address pasted as the platform's).
SECRET = re.compile(r"((?:sesskey|authtoken)=)[^&\s'\"]+", re.IGNORECASE)
# Q8c: the seconds between two requests to your school account (config.json's "cyberlearn" "delay_seconds"): your
# own session, only on your click; an answer that asks to slow down still makes it wait (Reader._send).
PAUSE_SECONDS = 1


def pause_of(section) -> float:
    """Q8c: the school account's pause from config.json's "cyberlearn" group, 1 to 60 seconds."""
    group = section if isinstance(section, dict) else {}
    return number_in(group.get("delay_seconds", PAUSE_SECONDS), PAUSE_SECONDS, 1, 60, float)


class LoginNeeded(Exception):
    """Cyberlearn sent us to its login page: the session ended."""


class SlowDown(Exception):
    """Cyberlearn asked twice to slow down: the download stops."""


class LimitReached(Exception):
    """P28: the course gave as many files and pages as one download takes (max_pages_per_site)."""


class PageError(Exception):
    """One address could not be read (its detail is shown in the report). `problem`: its kind in the report
    (O18): not_found, no_answer, no_access, outside or error."""

    def __init__(self, detail: str, problem: str = "error"):
        super().__init__(detail)
        self.problem = problem


class Elsewhere(PageError):
    """P28: Cyberlearn sends a file on to another site (not a login site)."""

    def __init__(self, url: str):
        super().__init__(url, "outside")
        self.url = url


def safe(error) -> str:
    """An error's text without the session's key (P28: a requests error names the address it asked for)."""
    return SECRET.sub(r"\1…", str(error))[:200]


def http_error(status: int) -> PageError:
    """An HTTP error of Cyberlearn, with its kind (a 401 or 403 there: your account has no access)."""
    problem = crawler.status_problem(status)
    return PageError(f"HTTP {status}", "no_access" if problem == "login" else problem)


def location(url: str, response: requests.Response) -> str:
    """Where a redirection sends to. P26: one written wrong is that address's problem, never the whole download's."""
    target = crawler.join_url(url, response.headers.get("Location", ""))
    if target is None:
        raise PageError("a redirection to an address written wrong")
    return target


@dataclass
class MoodleCourse:
    id: int
    shortname: str
    fullname: str


@dataclass
class KnownFile:
    """What the app remembers about one thing of a course from the last download."""

    key: str            # what it is on Cyberlearn: "resource:12", "folder:13:TP/tp1.zip", "page:14", "file:<path>"
    kind: str           # "document" or "page"
    url: str            # its own address last time
    rel_path: str       # where it is saved, inside the subject folder
    etag: str = ""
    last_modified: str = ""
    fingerprint: str = ""
    removed: bool = False   # it left the course last time (if it comes back, it keeps its place)
    deleted: bool = False   # you deleted its file with the app: not downloaded again


@dataclass
class FileResult(PageResult):
    key: str = ""
    # A file too big: what O18's "Download it anyway" needs to download it later.
    name: str = ""
    section: str = ""
    folder: str = ""


@dataclass
class CourseReport(CrawlReport):
    """A course's download, with the dates its "available from" notes announce (17d)."""

    announced: list = field(default_factory=list)
    course_id: int = 0


@dataclass
class Item:
    """One thing of a course to read."""

    key: str
    kind: str           # resource, folder, page, assign, url, file
    url: str
    name: str
    section: str
    folder: str = ""    # a folder inside the section's folder (a folder activity's, an assignment's)


@dataclass
class Page:
    url: str
    soup: BeautifulSoup
    text: str


def make_http(cookies, user_agent: str, host: str = "", secure: bool = False) -> requests.Session:
    """A connection that carries your session (Cyberlearn's cookies) and the login window's User-Agent.
    A cookie the browser gave without a domain belongs to `host` (Cyberlearn itself). `secure` (P28): the
    cookies go only by https."""
    import requests

    http = requests.Session()
    http.headers.update({"User-Agent": user_agent or crawler.USER_AGENT, "Accept-Language": "fr, en;q=0.8"})
    for name, value, domain, path in cookies:
        http.cookies.set(name, value, domain=domain or host, path=path or "/", secure=secure)
    return http


class Reader:
    """Polite requests to Cyberlearn: a pause between two requests (`settings.delay_seconds`: the school account's
    own, Q8c), Cancel, and redirections followed here, so that a turn to the login page is seen."""

    def __init__(self, site: str, http: requests.Session, settings: CrawlSettings, cancel=None):
        self.site = site.rstrip("/")
        self.netloc = urlsplit(crawler.normalize_url(self.site) or self.site).netloc
        self.secure = urlsplit(self.site).scheme == "https"
        self.http = http
        self.settings = settings
        self.cancel = cancel or threading.Event()
        self.requests_made = 0

    def same_site(self, url: str) -> bool:
        return urlsplit(crawler.normalize_url(url) or url).netloc == self.netloc

    def is_login(self, url: str) -> bool:
        """A redirection to this address means "log in first": Cyberlearn's own login pages, or a login site
        (P28: another site's file is not one)."""
        parts = urlsplit(url)
        if self.same_site(url):
            return parts.path.startswith(LOGIN_PATHS)
        return bool(IDENTITY.search(f"{parts.netloc}{parts.path}".lower())) or "samlrequest=" in parts.query.lower()

    def secured(self, url: str) -> str:
        """P28: with Cyberlearn on https, a course's "http://" link of Cyberlearn is asked by https: the session
        never travels unencrypted."""
        if self.secure and url.lower().startswith("http://") and self.same_site(url):
            return "https://" + url[len("http://"):]
        return url

    def _pause(self) -> None:
        # Event.wait(seconds) waits, but returns True at once if Cancel was clicked.
        if self.requests_made and self.cancel.wait(self.settings.delay_seconds):
            raise Cancelled
        if self.cancel.is_set():
            raise Cancelled
        self.requests_made += 1

    def _send(self, method: str, url: str, **options) -> requests.Response:
        """One request; when Cyberlearn says "too many requests", wait as long as it asks, once."""
        url = self.secured(url)
        if self.secure and not url.lower().startswith("https://"):
            raise PageError("not an https address")
        for attempt in range(2):
            self._pause()
            try:
                response = self.http.request(method, url, timeout=(10, self.settings.timeout_seconds),
                                             allow_redirects=False, stream=True, **options)
            except ValueError as error:
                # requests reads a redirection's address even when it does not follow it (P26).
                raise PageError("a redirection to an address written wrong") from error
            if response.status_code not in (429, 503):
                return response
            wait = crawler._retry_after_seconds(response.headers.get("Retry-After"))
            response.close()
            if attempt == 0 and self.cancel.wait(wait):
                raise Cancelled
        raise SlowDown

    def get(self, url: str, headers: dict | None = None, follow: bool = True) -> requests.Response:
        """A GET. `follow=False` gives back a redirection itself (the caller reads its Location)."""
        for _hop in range(MAX_REDIRECTS + 1):
            response = self._send("get", url, headers=headers or {})
            if not response.is_redirect or not follow:
                return response
            target = location(url, response)
            response.close()
            if self.is_login(target):
                raise LoginNeeded
            if not self.same_site(target):
                raise Elsewhere(target)
            url = target
        raise PageError("too many redirections")

    def post_json(self, url: str, payload) -> object:
        response = self._send("post", url, json=payload)
        with response:
            if response.is_redirect:
                if self.is_login(location(url, response)):
                    raise LoginNeeded
                raise PageError("redirection")
            if response.status_code >= 400:
                raise http_error(response.status_code)
            return response.json()

    def page(self, url: str) -> Page:
        """A Cyberlearn page, read. A page for visitors who are not logged in: the session ended."""
        response = self.get(url)
        with response:
            if response.status_code >= 400:
                raise http_error(response.status_code)
            data = crawler._read_limited(response, self.settings.max_file_bytes, self.cancel)
            final = response.url
        if data is None:
            raise PageError("too big")
        text = data.decode(response.encoding or "utf-8", errors="replace")
        soup = BeautifulSoup(text, "html.parser")
        if soup.body is not None and "notloggedin" in (soup.body.get("class") or []):
            raise LoginNeeded
        return Page(final, soup, text)


# ----- your courses -----

def read_courses(reader: Reader, now_timestamp: float) -> list[MoodleCourse]:
    """Your courses: the list Moodle's own dashboard asks for, else the one of your profile page.
    Courses that ended long ago, or that you hid on your dashboard, are left out."""
    import requests

    page = reader.page(f"{reader.site}/my/")
    match = SESSKEY.search(page.text)
    if match:
        try:
            return _service_courses(reader, match.group(1), now_timestamp)
        except (PageError, ValueError, KeyError, TypeError, IndexError, requests.RequestException) as error:
            logger.info("Cyberlearn's course list did not answer (%s): the profile page is read", safe(error)[:120])
    return _profile_courses(reader)


def _service_courses(reader: Reader, sesskey: str, now_timestamp: float) -> list[MoodleCourse]:
    url = f"{reader.site}/lib/ajax/service.php?sesskey={quote(sesskey)}&info={COURSE_LIST}"
    arguments = {"offset": 0, "limit": 0, "classification": "all", "sort": "fullname"}
    answer = reader.post_json(url, [{"index": 0, "methodname": COURSE_LIST, "args": arguments}])[0]
    if answer.get("error"):
        code = (answer.get("exception") or {}).get("errorcode", "")
        if code in LOGIN_ERRORS:
            raise LoginNeeded
        raise PageError(code or "error")
    oldest = now_timestamp - ENDED_DAYS * 86400
    found = []
    for course in answer["data"]["courses"]:
        if course.get("hidden") or 0 < (course.get("enddate") or 0) < oldest:
            continue
        fullname = _clean(course.get("fullname"))
        found.append(MoodleCourse(int(course["id"]), _clean(course.get("shortname")) or fullname, fullname))
    return found


def _profile_courses(reader: Reader) -> list[MoodleCourse]:
    page = reader.page(f"{reader.site}/user/profile.php?showallcourses=1")
    found, seen = [], set()
    for link in page.soup.select('a[href*="/user/view.php"]'):
        number = parse_qs(urlsplit(link["href"]).query).get("course", [""])[0]
        if number.isdigit() and int(number) > 1 and int(number) not in seen:
            seen.add(int(number))
            name = _clean(link.get_text(" "))
            found.append(MoodleCourse(int(number), name, name))
    return found


# ----- a course page -----

def read_course(reader: Reader, course_id: int, course_name: str,
                today: date | None = None) -> tuple[list[Item], list[ExternalLink], list]:
    """What a course offers: its items, the documents it links on other sites, and the dates its
    "available from" notes announce (17d). P28: a section shown without its content (a course with one
    section per page, the general section on the course page) is read on its own page."""
    today = today or date.today()
    page = reader.page(f"{reader.site}/course/view.php?id={course_id}")
    if not _main(page.soup).select_one('li[id^="section-"]'):
        # Not a course page (the course is hidden, or Moodle asks you to enrol): never read as
        # "everything left the course".
        raise PageError("no course content")
    items, external, notes = _items(page, reader, course_name, today)
    shape = _shape(page)
    section_pages = _section_links(page, reader, course_id)
    for url in section_pages:
        section_page = reader.page(url)
        more_items, more_external, more_notes = _items(section_page, reader, course_name, today)
        items += more_items
        external += more_external
        notes += more_notes
        shape = [mine + more for mine, more in zip(shape, _shape(section_page))]
    # For the check on the real Cyberlearn (P28): the shape of the course, never a name or a key.
    logger.info("Cyberlearn course %d: %d section(s), %d read on their own page, %d activities, %d folder(s) shown "
                "on the course page", course_id, shape[0], len(section_pages), shape[1], shape[2])
    unique, keys = [], set()
    for item in items:
        if item.key not in keys:
            keys.add(item.key)
            unique.append(item)
    for note in notes:
        note.key = f"{course_id}/{note.key}"   # the keys of one course (a subject can have two)
    return unique, external, list({note.key: note for note in notes}.values())


def _items(page: Page, reader: Reader, course_name: str, today: date) -> tuple[list[Item], list[ExternalLink], list]:
    items, external, notes = [], [], []
    main = _main(page.soup)
    sections = main.select('li[id^="section-"]') or [main]
    for number, section in enumerate(sections):
        name = _section_name(section, number)
        found_on = f"{course_name} › {name}"
        for note in section.select(".availabilityinfo"):
            if note.find_parent("li", class_="activity") is None:
                dates = announced.from_dates(note.get_text(" "), today)
                if dates:
                    notes.append(announced.Announcement(f"section:{section.get('id') or number}", name, *dates[0]))
        for activity in section.select("li.activity"):
            kind, cmid = _activity_kind(activity)
            note = activity.select_one(".availabilityinfo")
            if note is not None and cmid:
                dates = announced.from_dates(note.get_text(" "), today)
                if dates:
                    notes.append(announced.Announcement(f"{kind or 'module'}:{cmid}",
                                                        _activity_name(activity) or name, *dates[0]))
            link = _view_link(activity, kind)
            if kind in ITEM_KINDS and cmid and link is not None:
                address = f"{reader.site}/mod/{kind}/view.php?id={cmid}"
                if kind in ("resource", "url"):
                    address += "&redirect=1"
                items.append(Item(f"{kind}:{cmid}", kind, address, _activity_name(activity), name))
            elif kind == "folder" and cmid:
                # P28: a folder shown on the course page itself (Moodle's "display inline"): its files are here.
                items += folder_files(activity, page.url, f"folder:{cmid}", _activity_name(activity) or "Folder",
                                      name)
            if kind != "folder":   # a folder's files: on its own page, or read just above
                _linked(activity, page.url, reader, name, "", found_on, items, external)
        outside = [link for link in section.find_all("a", href=True)
                   if link.find_parent("li", class_="activity") is None]
        _linked(outside, page.url, reader, name, "", found_on, items, external)
    return items, external, notes


def _linked(container, base: str, reader: Reader, section: str, folder: str, found_on: str,
            items: list, external: list) -> None:
    """The files a text links: Cyberlearn's own files to download, documents on other sites to list."""
    links = container if isinstance(container, list) else container.find_all("a", href=True)
    for link in links:
        href = link["href"].strip()
        if not href or href.lower().startswith(("mailto:", "javascript:", "#")):
            continue
        url = _absolute(base, href)
        if url is None:
            continue
        path = urlsplit(url).path
        if reader.same_site(url):
            if "/pluginfile.php/" in path:
                key = "file:" + unquote(path.split("/pluginfile.php/", 1)[1])
                items.append(Item(key, "file", url, _clean(link.get_text(" ")), section, folder))
        elif PurePosixPath(path).suffix.lower() in crawler.DOCUMENT_EXTENSIONS:
            external.append(ExternalLink(url, found_on))


def _section_links(page: Page, reader: Reader, course_id: int) -> list[str]:
    """The pages of the sections the course page shows without their content (no activity in them) (P28)."""
    found = []
    for section in _main(page.soup).select('li[id^="section-"]'):
        if section.select_one("li.activity") is not None:
            continue   # its content is on this page
        for link in section.find_all("a", href=True):
            url = _absolute(page.url, link["href"])
            if url is None or not reader.same_site(url):
                continue
            parts = urlsplit(url)
            query = parse_qs(parts.query)
            if (parts.path == SECTION_PATHS[0] and query.get("id") == [str(course_id)]
                    and query.get("section", ["0"])[0] != "0"):
                found.append(url)
            elif parts.path == SECTION_PATHS[1] and query.get("id"):
                found.append(url)
    return list(dict.fromkeys(found))


def _view_link(activity, kind: str):
    """An activity's link to its own page, or None (a folder shown on the course page has none)."""
    return activity.find("a", href=lambda href: bool(href) and f"/mod/{kind}/view.php" in href)


def folder_files(container, base: str, key: str, folder_name: str, section: str) -> list[Item]:
    """The files of a folder activity, read on its own page or on the course page (shown inline), each in a
    folder of the folder's name. Their keys are the same either way: "folder:<number>:<path inside>"."""
    found = []
    for link in container.select('a[href*="/pluginfile.php/"]'):
        url = crawler.join_url(base, link["href"])
        match = FOLDER_FILE.search(unquote(urlsplit(url).path)) if url else None
        if match:
            inside = PurePosixPath(match.group(1))
            folder = "/".join(part for part in [folder_name, str(inside.parent)] if part and part != ".")
            found.append(Item(f"{key}:{inside}", "file", url, inside.name, section, folder))
    return found


def _shape(page: Page) -> list[int]:
    """How a course page shows its course: sections, activities, folders shown on the page (for the log)."""
    main = _main(page.soup)
    activities = main.select("li.activity")
    inline = sum(1 for activity in activities if "modtype_folder" in (activity.get("class") or [])
                 and _view_link(activity, "folder") is None)
    return [len(main.select('li[id^="section-"]')), len(activities), inline]


def _absolute(base: str, href: str) -> str | None:
    """A link of a page made absolute, or None when it is written wrong (P26: skipped, never a stop)."""
    joined = crawler.join_url(base, href)
    return crawler.normalize_url(joined) if joined else None


def _main(soup: BeautifulSoup):
    return soup.select_one('[role="main"]') or soup.select_one("#region-main") or soup.body or soup


def _section_name(section, number: int) -> str:
    title = section.select_one(".sectionname")
    text = _clean(title.get_text(" ")) if title is not None else ""
    return text or _clean(section.get("aria-label") or section.get("data-sectionname")) or f"Section {number}"


def _activity_kind(activity) -> tuple[str, str]:
    kind = next((name[len("modtype_"):] for name in activity.get("class") or [] if name.startswith("modtype_")), "")
    cmid = str(activity.get("data-id") or "")
    if not cmid.isdigit():
        cmid = str(activity.get("id") or "").removeprefix("module-")
    if not kind or not cmid.isdigit():
        for link in activity.find_all("a", href=True):
            parts = urlsplit(link["href"])
            match = MODULE.search(parts.path)
            number = parse_qs(parts.query).get("id", [""])[0]
            if match and number.isdigit():
                return kind or match.group(1), number
    return kind, cmid if cmid.isdigit() else ""


def _activity_name(activity) -> str:
    tagged = activity.select_one("[data-activityname]")
    if tagged is not None and tagged.get("data-activityname"):
        return _clean(tagged["data-activityname"])
    instance = activity.select_one(".instancename")
    if instance is None:
        return ""
    copy = BeautifulSoup(str(instance), "html.parser")
    for hidden in copy.select(".accesshide, .sr-only"):
        hidden.decompose()
    return _clean(copy.get_text(" "))


def _clean(text) -> str:
    return " ".join(html.unescape(str(text or "")).split())


# ----- downloading one course -----

def download_course(subject_folder: Path, reader: Reader, course_id: int, course_name: str,
                    known: dict[str, KnownFile], used_paths: set[str], progress=None,
                    today: date | None = None) -> CourseReport:
    """Download (or update) one course's files into the subject folder. `known`: what was downloaded
    last time; `used_paths`: the paths already taken in this subject's Cyberlearn folder.
    `progress(count, name)` is called before each item."""
    return CourseDownload(subject_folder, reader, course_id, course_name, known, used_paths, progress, today).run()


def download_anyway(subject_folder: Path, reader: Reader, course_id: int, course_name: str,
                    known: dict[str, KnownFile], used_paths: set[str], results: list[FileResult]) -> CourseReport:
    """O18's "Download it anyway": the files of a course's download that were too big, once, up to
    crawler.ANYWAY_MB (the course page is not read again)."""
    settings = reader.settings
    bigger = Reader(reader.site, reader.http, CrawlSettings(settings.delay_seconds, settings.max_pages,
                                                            max(settings.max_file_mb, crawler.ANYWAY_MB),
                                                            settings.timeout_seconds), reader.cancel)
    work = CourseDownload(subject_folder, bigger, course_id, course_name, known, used_paths)
    try:
        for result in results:
            work._item(Item(result.key, "file", result.url, result.name, result.section, result.folder))
    except Cancelled:
        work.report.stopped = "cancelled"
    except LoginNeeded:
        work.report.stopped = "login"
    except SlowDown:
        work.report.stopped = "slow_down"
    except LimitReached:
        work.report.stopped = "limit"
    return work.report


class CourseDownload:
    def __init__(self, subject_folder, reader, course_id, course_name, known, used_paths, progress=None, today=None):
        self.subject_folder = subject_folder
        self.reader = reader
        self.course_id = course_id
        self.course_name = course_name
        self.known = known
        self.used_paths = used_paths
        self.used = {path.casefold() for path in used_paths}
        self.progress = progress
        self.today = today
        self.report = CourseReport(f"{reader.site}/course/view.php?id={course_id}", course_id=course_id)
        self.seen: set[str] = set()
        self.count = 0
        self.unread = False   # 41i: a folder, an assignment or a page could not be read: what it holds is unknown

    def run(self) -> CrawlReport:
        import requests

        try:
            try:
                items, external, self.report.announced = read_course(self.reader, self.course_id,
                                                                     self.course_name, self.today)
            except requests.RequestException as error:
                self.report.stopped, self.report.detail = "unreachable", safe(error)
                return self.report
            except PageError as error:
                self.report.stopped, self.report.detail = "error", safe(error)
                return self.report
            self.report.external = list({link.url: link for link in external}.values())
            for item in items:
                self._item(item)
            if not self.report.stopped and not self.unread:
                self._removed()
        except Cancelled:
            self.report.stopped = "cancelled"
        except LoginNeeded:
            self.report.stopped = "login"
        except SlowDown:
            self.report.stopped = "slow_down"
        except LimitReached:
            self.report.stopped = "limit"
        return self.report

    def _item(self, item: Item) -> None:
        import requests

        try:
            getattr(self, "_" + item.kind)(item)
        except (requests.RequestException, PageError) as error:
            kind = "page" if item.kind == "page" else "document"
            problem = error.problem if isinstance(error, PageError) else crawler.error_problem(error)
            self.report.results.append(FileResult(item.url, kind, "error", problem=problem,
                                                  detail=safe(error), key=item.key))
            if item.kind in ("folder", "assign", "page"):
                self.unread = True
            else:
                self.seen.add(item.key)   # 41i: a dead link is still on the course: never "removed"

    def _count(self, item: Item) -> None:
        """P28: every file and page counts in the limit, also those inside folders, pages and assignments."""
        if self.count >= self.reader.settings.max_pages:
            raise LimitReached
        self.count += 1
        if self.progress:
            self.progress(self.count, item.name or item.section)

    def _elsewhere(self, item: Item, url: str) -> None:
        """P28: a file of the course that is on another site: listed like the files on other sites
        (downloaded only when you click), never "log in again"."""
        self.seen.add(item.key)
        url = crawler.normalize_url(url) or url
        if PurePosixPath(urlsplit(url).path).suffix.lower() in crawler.DOCUMENT_EXTENSIONS:
            self._add_external([ExternalLink(url, self._found_on(item))])

    def _resource(self, item: Item) -> None:
        """A "File" activity: Moodle sends us on to the file itself (its address holds its revision)."""
        response = self.reader.get(item.url, follow=False)
        with response:
            if response.is_redirect:
                target = location(item.url, response)
            elif response.status_code >= 400:
                raise http_error(response.status_code)
            else:
                # No redirection (a resource shown in a page): the page links its file.
                data = crawler._read_limited(response, self.reader.settings.max_file_bytes, self.reader.cancel) or b""
                soup = BeautifulSoup(data, "html.parser")
                link = _main(soup).select_one('a[href*="/mod_resource/content/"]')
                target = crawler.join_url(item.url, link["href"]) if link is not None else None
                if target is None:
                    raise PageError("no file")
        if self.reader.is_login(target):
            raise LoginNeeded
        if not self.reader.same_site(target):
            self._elsewhere(item, target)
            return
        self._file(Item(item.key, "file", target, item.name, item.section))

    def _folder(self, item: Item) -> None:
        page = self.reader.page(item.url)
        for found in folder_files(_main(page.soup), page.url, item.key, item.name, item.section):
            self._file(found)

    def _assign(self, item: Item) -> None:
        """An assignment: the files of its description (its statement), never your own submission."""
        page = self.reader.page(item.url)
        main = _main(page.soup)
        for link in main.select('a[href*="/pluginfile.php/"]'):
            url = crawler.join_url(page.url, link["href"])
            if url and any(area in unquote(urlsplit(url).path) for area in ASSIGNMENT_AREAS):
                path = unquote(urlsplit(url).path).split("/pluginfile.php/", 1)[1]
                self._file(Item("file:" + path, "file", url, _clean(link.get_text(" ")), item.section, item.name))
        intro = main.select_one("#intro, .activity-description")
        if intro is not None:
            external = []
            _linked(intro, page.url, self.reader, item.section, item.name, self._found_on(item), [], external)
            self._add_external(external)

    def _page(self, item: Item) -> None:
        """A "Page" activity: only the teacher's text is kept (not the menus, nor what changes on
        every visit), so that it is analyzed again only when that text changes."""
        self._count(item)
        page = self.reader.page(item.url)
        main = _main(page.soup)
        boxes = main.select(".generalbox") or [main]
        content = "\n".join(str(box) for box in boxes)
        title = html.escape(item.name)
        data = (f'<!DOCTYPE html>\n<html><head><meta charset="utf-8"><title>{title}</title></head>\n'
                f"<body>\n<h1>{title}</h1>\n{content}\n</body></html>\n").encode("utf-8")
        fingerprint = extract.html_to_text(data, "utf-8", "html").fingerprint
        known = self.known.get(item.key)
        self.seen.add(item.key)
        if known and known.deleted:
            return
        rel_path = known.rel_path if known else self._new_path(item, f"{item.name or 'page'}.html")
        target = self.subject_folder / rel_path
        if known and known.fingerprint == fingerprint and target.exists():
            status = "unchanged"
        elif self._write(item, "page", rel_path, data):
            status = "changed" if known else "new"
        else:
            status = ""
        if status:
            self.report.results.append(FileResult(item.url, "page", status, rel_path, fingerprint=fingerprint,
                                                  key=item.key))
        items, external = [], []
        for box in boxes:
            _linked(box, page.url, self.reader, item.section, item.name, self._found_on(item), items, external)
        self._add_external(external)
        for found in items:
            if found.key not in self.seen:
                self._file(found)

    def _url(self, item: Item) -> None:
        """A "URL" activity: a document on another site is listed (downloaded only when you click)."""
        response = self.reader.get(item.url, follow=False)
        with response:
            if response.is_redirect:
                target = location(item.url, response)
            elif response.status_code >= 400:
                raise http_error(response.status_code)
            else:
                data = crawler._read_limited(response, self.reader.settings.max_file_bytes, self.reader.cancel) or b""
                soup = BeautifulSoup(data, "html.parser")
                link = soup.select_one(".urlworkaround a[href]")
                target = crawler.join_url(item.url, link["href"]) if link is not None else None
                if target is None:
                    return
        self.seen.add(item.key)
        if self.reader.same_site(target):
            if urlsplit(target).path.startswith(LOGIN_PATHS):
                raise LoginNeeded
            if "/pluginfile.php/" in urlsplit(target).path:
                self._file(Item(item.key, "file", target, item.name, item.section))
        elif PurePosixPath(urlsplit(target).path).suffix.lower() in crawler.DOCUMENT_EXTENSIONS:
            self._add_external([ExternalLink(crawler.normalize_url(target) or target, self._found_on(item))])

    def _file(self, item: Item) -> None:
        """One file: downloaded only when it is new or changed."""
        if item.key in self.seen:
            return
        self.seen.add(item.key)
        known = self.known.get(item.key)
        if known and known.deleted:
            return  # you deleted it with the app: not downloaded again
        self._count(item)
        target = self.subject_folder / known.rel_path if known else None
        on_disk = target is not None and target.exists()
        if known and on_disk and known.url == item.url and REVISIONED.search(item.url):
            # Moodle puts a file's revision in its address: the same address is the same file.
            self.report.results.append(FileResult(item.url, "document", "unchanged", known.rel_path, known.etag,
                                                  known.last_modified, known.fingerprint, key=item.key))
            return
        headers = crawler.changed_since(known.etag, known.last_modified) if known and on_disk else {}
        try:
            response = self.reader.get(item.url, headers)
        except Elsewhere as elsewhere:
            self._elsewhere(item, elsewhere.url)
            return
        with response:
            if response.status_code == 304 and known:
                self.report.results.append(FileResult(item.url, "document", "unchanged", known.rel_path,
                                                      response.headers.get("ETag", known.etag),
                                                      response.headers.get("Last-Modified", known.last_modified),
                                                      known.fingerprint, key=item.key))
                return
            if response.status_code in (401, 403):
                self.report.results.append(FileResult(item.url, "document", "skipped", problem="no_access",
                                                      detail=f"HTTP {response.status_code}", key=item.key))
                return
            if response.status_code >= 400:
                raise http_error(response.status_code)
            name = _file_name(response, item)
            content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if content_type in crawler.PAGE_TYPES and PurePosixPath(name).suffix.lower() in crawler.DOCUMENT_EXTENSIONS:
                # P25: a document's address that gives a web page: it is never saved as the document (nor over it).
                self.report.results.append(FileResult(item.url, "document", "skipped", known.rel_path if known else "",
                                                      problem="not_document", detail=content_type, key=item.key))
                return
            data = crawler._read_limited(response, self.reader.settings.max_file_bytes, self.reader.cancel)
            validators = crawler._validators(response)
        if data is None:
            self.report.results.append(FileResult(item.url, "document", "skipped", problem="too_big", key=item.key,
                                                  name=item.name, section=item.section, folder=item.folder))
            return
        fingerprint = hashlib.sha256(data).hexdigest()
        same_type = known is not None and PurePosixPath(known.rel_path).suffix.lower() == PurePosixPath(name).suffix.lower()
        rel_path = known.rel_path if same_type else self._new_path(item, name)
        if known and same_type and on_disk and known.fingerprint == fingerprint:
            status = "unchanged"
        elif self._write(item, "document", rel_path, data, known.fingerprint if known and same_type else ""):
            status = "changed" if known else "new"
        else:
            return
        self.report.results.append(FileResult(item.url, "document", status, rel_path, *validators, fingerprint,
                                              key=item.key))

    def _write(self, item: Item, kind: str, rel_path: str, data: bytes, last: str = "") -> bool:
        """Write one saved file. P24: one another program holds open (the app's reader, Word), or one that
        cannot be written, is that file's problem (tried again at the next download); the rest goes on. 41b: `last`,
        the last download's sha256: a file you changed since is kept beside the new version (the report says so)."""
        problem, detail, kept = crawler.write_problem(self.subject_folder / rel_path, data, last)
        if problem:
            self.report.results.append(FileResult(item.url, kind, crawler.WRITE_STATUS[problem], rel_path,
                                                  problem=problem, detail=detail, key=item.key))
        if kept:
            self.report.kept_yours.append(str(PurePosixPath(rel_path).with_name(kept)))
        return not problem

    def _removed(self) -> None:
        """Known things that are not on the course any more: their saved files stay on your PC."""
        for key, known in self.known.items():
            if key not in self.seen and not known.removed and not known.deleted:
                self.report.results.append(FileResult(known.url, known.kind, "removed", known.rel_path,
                                                      fingerprint=known.fingerprint, key=key))

    def _add_external(self, links: list[ExternalLink]) -> None:
        listed = {link.url for link in self.report.external}
        for link in links:
            if link.url not in listed:
                listed.add(link.url)
                self.report.external.append(link)

    def _found_on(self, item: Item) -> str:
        return f"{self.course_name} › {item.section}"

    def _new_path(self, item: Item, name: str) -> str:
        segments = [FOLDER, item.section or "Section"] + [part for part in item.folder.split("/") if part] + [name]
        rel_path = "/".join(crawler.safe_name(segment) for segment in segments)
        # P23: two files of one name get "name (2).pdf"; compared without case (one file on Windows).
        candidate = crawler.free_path(rel_path, lambda path: path.casefold() in self.used)
        candidate = crawler.shortened(self.subject_folder, candidate, FOLDER, item.key)
        self.used_paths.add(candidate)
        self.used.add(candidate.casefold())
        return candidate


def _file_name(response: requests.Response, item: Item) -> str:
    """The file's own name: the last part of its address (Moodle ends it with the name), else the
    name the server gives, else the item's."""
    name = unquote(PurePosixPath(urlsplit(response.url).path).name)
    if PurePosixPath(name).suffix:
        return name
    disposition = response.headers.get("Content-Disposition", "")
    match = re.search(r"filename\*=UTF-8''([^;]+)", disposition, re.IGNORECASE) or re.search(
        r'filename="?([^";]+)"?', disposition, re.IGNORECASE)
    if match:
        given = unquote(match.group(1))
        try:
            given = given.encode("latin-1").decode("utf-8")   # UTF-8 read as Latin-1 by requests
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
        if PurePosixPath(given).suffix:
            return given
    return name or item.name or "file"
