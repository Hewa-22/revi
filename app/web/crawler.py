"""
Downloads a public course website politely, with no AI and no login.

The rules:
  - pages: only on the same site, and only under the start folder
      start https://site.ch/cours/analyse/ -> yes: .../cours/analyse/chap1.html, no: .../cours/physique/
  - documents (PDF, Word, PowerPoint) linked from those pages: anywhere on the same site
  - documents on OTHER sites: never downloaded here, only listed (you click "Download" yourself)
  - polite: follows the site's robots.txt, waits between requests (3 s by default),
    and asks "changed since last time?" so unchanged pages are not downloaded again
  - Q8: a light check (most automatic ones) first asks the site's map (sitemap.xml): not published again since
    the last check, nothing else is asked; else it does not ask the known addresses that rarely change. A full
    check (by hand, and once a week) asks every one
  - files are saved in <subject>/Site web/, written as ".part" first and renamed when complete
  - a saved page is only replaced when its LESSON changed. Two things are not a change:
      - the site's frame, which a page names itself: its menus, its header and footer (they are
        not part of a page's text at all: see extract.html_to_text)
      - a change that appears on at least half of the site's pages in the same download (a menu
        or a notice shown on every page, on a site that does not name its frame)

This file knows nothing about windows or the database: it only uses the internet and files.
That way the tests can run it against a small web site on this PC.
"""
import hashlib
import logging
import math
import os
import re
import threading
from collections import Counter, deque
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup

from app import extract
from app.config import number_in

# C2f: requests is imported where it is used (about 0.13 s of the app's start); here only for the annotations.
if TYPE_CHECKING:
    import requests

logger = logging.getLogger(__name__)

# How the app introduces itself to web sites: a simple, honest name.
USER_AGENT = "StudyAssistant/1.0 (personal study tool)"
ROBOTS_NAME = "StudyAssistant"

# Folder names inside the subject folder.
SITE_FOLDER = "Site web"
OTHER_FOLDERS = "Autres dossiers"  # same site, outside the start folder
OTHER_SITES = "Autres sites"       # files you chose to download from other sites

# Course documents the app can read, by type and by file extension.
DOCUMENT_TYPES = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
}
DOCUMENT_EXTENSIONS = set(DOCUMENT_TYPES.values())
PAGE_TYPES = {"text/html", "application/xhtml+xml"}

# Links to these are never pages or course documents the app can read.
SKIPPED_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".ico", ".bmp",
    ".mp3", ".mp4", ".avi", ".mov", ".webm", ".zip", ".rar", ".7z", ".gz", ".tar",
    ".css", ".js", ".json", ".xml", ".rss", ".exe", ".msi", ".iso",
    ".doc", ".ppt", ".xls", ".xlsx", ".odt", ".odp", ".txt", ".csv",
}

# Under this many characters, a page has "almost no text" (it may need JavaScript).
MIN_PAGE_TEXT = 200

# P26: the longest wait a site's robots.txt may ask for between two requests (Crawl-delay), in seconds (the
# highest pause Settings allows), and how many redirections in a row are followed.
MAX_CRAWL_DELAY = 60
MAX_REDIRECTS = 5

# A change of the site's frame: the same line added (or removed) on at least half of the site's
# pages in one download, and on at least this many pages. On a small site every change counts as
# a real one: a notice on 3 of its 4 pages may well be news.
MIN_FRAME_PAGES = 5
FRAME_SHARE = 0.5

# The longest path we create: Windows has problems above about 260 characters.
MAX_PATH_LENGTH = 240

# Names that Windows does not allow for files.
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{n}" for n in range(1, 10)} | {f"LPT{n}" for n in range(1, 10)}


# How often websites are checked automatically ("check_every" in config.json), in hours.
# None = only when you click "Check for updates now".
CHECK_INTERVALS = {"6h": 6, "12h": 12, "daily": 24, "weekly": 24 * 7, "manual": None}

# O18: "Download it anyway" takes one file that was too big, once, up to this size.
ANYWAY_MB = 500

# Q8b: a site's map is an XML <urlset> that says when its pages changed (<lastmod>: MkDocs writes the day of each
# publication). A list of maps (<sitemapindex>) is not used; Q9: a map with no dates counts only by the site's own tag
# (SiteMap.kind). Where it may be: at most this many addresses are tried (the ones robots.txt names, then the start
# folder and each folder above it).
MAP_ROOT = re.compile(rb"<(?:[\w.-]+:)?urlset[\s>]")
MAP_DATES = re.compile(rb"<(?:[\w.-]+:)?lastmod[\s>]")
MAX_MAP_ADDRESSES = 4
# Q9 (point 35): the ending a server adds inside an ETag's quotes for a compressed answer (Apache and GitLab Pages
# "-gzip" and "-br", Jetty "--gzip", Caddy "-zstd"): GitLab Pages sends MkDocs's sitemap.xml.gz as "<tag>-gzip".
COMPRESSED_TAG = re.compile(r'-{1,2}(?:gzip|br|zstd|deflate)(?="?$)')


@dataclass
class CrawlSettings:
    """How politely and how much to download, and how often to check."""

    delay_seconds: float = 3
    max_pages: int = 300
    max_file_mb: float = 50
    timeout_seconds: float = 30
    check_every_hours: float | None = 24

    @classmethod
    def from_config(cls, section) -> "CrawlSettings":
        """Read the "websites" settings of config.json, keeping every value in a safe range."""
        section = section if isinstance(section, dict) else {}

        def number(key: str, default: float, lowest: float, highest: float) -> float:
            return number_in(section.get(key, default), default, lowest, highest, float)

        return cls(
            delay_seconds=number("delay_seconds", 3, 1, 60),  # never less than 1 s
            max_pages=int(number("max_pages_per_site", 300, 1, 5000)),
            max_file_mb=number("max_file_mb", 50, 1, 500),
            # An unknown value means "daily".
            check_every_hours=CHECK_INTERVALS.get(str(section.get("check_every", "daily")).strip().lower(), 24),
        )

    @property
    def max_file_bytes(self) -> int:
        return int(self.max_file_mb * 1024 * 1024)


@dataclass
class KnownPage:
    """What the app remembers about a page or document from the last download."""

    kind: str            # "page" or "document"
    rel_path: str        # where it is saved, inside the subject folder
    etag: str = ""
    last_modified: str = ""
    fingerprint: str = ""
    # O17: the addresses the page linked to when it was last read (None: not known yet).
    links: list[str] | None = None
    # Q8a: whether the page's lesson links to other pages or files of the course (None: not known yet), and
    # whether a light check asks this address (sites.known_pages decides: it changes often, or may).
    lists: bool | None = None
    often: bool = True


@dataclass
class SiteMap:
    """Q8b: a site's map as last read: the first question of a light check. `url` "": the site has none.
    Q9: `kind` "dates" (it says when its pages changed), "tag" (no dates, but its ETag is the site's own tag: every file
    of a publication has it, GitLab Pages) or "plain" (no dates, and its tag is its own: it says nothing)."""

    url: str = ""
    etag: str = ""
    last_modified: str = ""
    fingerprint: str = ""
    kind: str = ""

    @property
    def counts(self) -> bool:
        """The same map as last time then means that the site was not published again."""
        return self.kind in ("dates", "tag")

    def same_as(self, other: "SiteMap | None") -> bool:
        return other is not None and (self.url, self.etag, self.last_modified, self.fingerprint) == (
            other.url, other.etag, other.last_modified, other.fingerprint)


@dataclass
class PageResult:
    """What happened to one address during a download."""

    url: str
    kind: str                # "page" or "document"
    status: str              # new, changed, unchanged, removed, skipped, error
    rel_path: str = ""
    etag: str = ""
    last_modified: str = ""
    fingerprint: str = ""
    # robots, login, no_text, too_big, outside, not_found, no_answer, error (the kinds of O18's report)
    problem: str = ""
    detail: str = ""
    links: list[str] | None = None   # a page read now: the addresses it links to (O17)
    lists: bool | None = None        # a page read now: does its lesson link to other pages or files? (Q8a)


@dataclass
class PendingPage:
    """A known page whose text is not the saved one any more. Did its lesson really change, or
    only the site's frame around it (a menu on every page)? That is decided at the end of the
    download, when every page was seen (see SiteCrawler._settle_pending)."""

    url: str
    rel_path: str
    data: bytes               # the new page, not written yet
    etag: str
    last_modified: str
    fingerprint: str
    problem: str
    added: frozenset[str]     # lines that are new in the page
    removed: frozenset[str]   # lines that left the page
    chars: int                # the length of its new text
    links: list[str]
    lists: bool


@dataclass
class ExternalLink:
    """A document on another site, and the course page that links to it."""

    url: str
    found_on: str


@dataclass
class CrawlReport:
    """Everything one download did."""

    start_url: str
    results: list[PageResult] = field(default_factory=list)
    external: list[ExternalLink] = field(default_factory=list)
    stopped: str = ""        # "", limit, cancelled, slow_down, unreachable, error
    detail: str = ""
    delay_used: float = 0
    # Files on other sites that have a new version (their ids in external_files).
    external_updates: list[int] = field(default_factory=list)
    # Pages left as they were because only the site's frame changed around their lesson, and
    # the lines that are new in that frame (to show you: a notice may be among them).
    frame_pages: int = 0
    frame_lines: list[str] = field(default_factory=list)
    # 41b: your changed copies kept beside their new versions ("<name> (my version)<ext>"), to say in the report.
    kept_yours: list[str] = field(default_factory=list)
    # O22: when a check that did not go well is tried again: "hour", "next" (the next usual check), or "" (it
    # went well, or nothing tries it again by itself). Set by sites.save_report.
    retry: str = ""
    # Q8: "full" (every address asked), "light" (only what changes often: the others are `kept` as they were
    # saved) or "map" (a light check the site's map ended: not published again), and how many requests it made.
    mode: str = "full"
    kept: int = 0
    requests: int = 0
    # Q8b: what the site's map answered ("same", "new", "none": no map, "unknown": no answer; "": not asked), and
    # the map to save (None: the saved one stays).
    map: str = ""
    site_map: SiteMap | None = None

    def count(self, kind: str, status: str) -> int:
        """How many pages (or documents) got this status."""
        return sum(1 for result in self.results if result.kind == kind and result.status == status)

    @property
    def problems(self) -> list[PageResult]:
        return [result for result in self.results if result.problem]


class Cancelled(Exception):
    """You clicked Cancel."""


class StopCrawl(Exception):
    """The download must stop; the reason is already in the report."""


class FileInUse(Exception):
    """P24: a saved file could not be replaced: another program holds it open."""


class Redirected(Exception):
    """P26: a redirection the download does not follow (its problem, as in PageResult)."""

    def __init__(self, problem: str, detail: str = ""):
        super().__init__(detail or problem)
        self.problem = problem
        self.detail = detail


class DownloadError(Exception):
    """One file from another site could not be downloaded."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


def status_problem(status: int) -> str:
    """O18: the kind of problem an HTTP answer is (the report groups the problems by kind)."""
    if status in (404, 410):
        return "not_found"
    if status in (401, 403):
        return "login"
    if status == 429 or status >= 500:
        return "no_answer"
    return "error"


def error_problem(error: Exception) -> str:
    """O18: a request that got no answer in time, or whose connection was cut, is "no_answer"."""
    import requests

    no_answer = (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError)
    return "no_answer" if isinstance(error, no_answer) else "error"


def normalize_url(url: str) -> str | None:
    """'HTTPS://Site.ch:443/a/b.html#top' -> 'https://site.ch/a/b.html'. None if it is not a web address."""
    try:
        parts = urlsplit(url.strip())
        host = parts.hostname
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not host:
        return None
    netloc = parts.netloc.lower()
    # The default port is the same as no port.
    if (scheme == "http" and netloc.endswith(":80")) or (scheme == "https" and netloc.endswith(":443")):
        netloc = netloc.rsplit(":", 1)[0]
    # The "#..." part only points inside a page: it is dropped.
    return urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))


class Scope:
    """Which addresses belong to the course: the same site, and (for pages) the start folder."""

    def __init__(self, start_url: str):
        parts = urlsplit(start_url)
        self.scheme = parts.scheme
        self.netloc = parts.netloc
        path = parts.path or "/"
        if not path.endswith("/"):
            head, _slash, last = path.rpartition("/")
            # "/cours/analyse/index.html" -> "/cours/analyse/"; "/cours/analyse" -> "/cours/analyse/"
            path = head + "/" if "." in last else path + "/"
        self.folder = path

    def same_site(self, url: str) -> bool:
        return urlsplit(url).netloc == self.netloc

    def inside(self, url: str) -> bool:
        """True if the address is on the same site AND under the start folder."""
        path = urlsplit(url).path or "/"
        return self.same_site(url) and (path.startswith(self.folder) or path + "/" == self.folder)

    def with_start_scheme(self, url: str) -> str:
        """http:// and https:// links to the same site are the same page: use the start's one."""
        parts = urlsplit(url)
        return urlunsplit((self.scheme, parts.netloc, parts.path, parts.query, ""))


def safe_name(name: str) -> str:
    """Make one file or folder name allowed on Windows."""
    name = "".join("_" if character in '<>:"/\\|?*' or ord(character) < 32 else character for character in name)
    name = name.strip().rstrip(". ")
    if not name:
        name = "_"
    if name.split(".")[0].upper() in WINDOWS_RESERVED:
        name = "_" + name
    if len(name) > 80:
        # Too long: keep the start, add a short code so it stays unique.
        suffix = PurePosixPath(name).suffix if len(PurePosixPath(name).suffix) <= 6 else ""
        short_code = hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]
        name = name[: 60].rstrip(". ") + "_" + short_code + suffix
    return name


def url_to_rel_path(url: str, scope: Scope, kind: str, content_type: str = "") -> str:
    """Where a page or document is saved, inside the subject folder.

    'https://site.ch/cours/analyse/td/serie1.pdf' -> 'Site web/td/serie1.pdf'
    'https://site.ch/cours/analyse/'              -> 'Site web/index.html'
    'https://site.ch/docs/annexe.pdf'             -> 'Site web/Autres dossiers/docs/annexe.pdf'"""
    parts = urlsplit(url)
    path = unquote(parts.path or "/")
    if scope.inside(url):
        rel = path[len(scope.folder):] if path.startswith(scope.folder) else ""
        segments = [SITE_FOLDER]
    else:
        rel = path.lstrip("/")
        segments = [SITE_FOLDER, OTHER_FOLDERS]
    if rel == "" or rel.endswith("/"):
        rel += "index.html"  # a folder address

    folders, _slash, name = rel.rpartition("/")
    if parts.query:
        # "page.php?id=3" -> "page_id=3.php": each address keeps its own file.
        stem, dot, extension = name.rpartition(".")
        query = unquote(parts.query)
        name = f"{stem}_{query}.{extension}" if dot else f"{name}_{query}"
    suffix = PurePosixPath(name).suffix.lower()
    if kind == "page" and suffix not in (".html", ".htm"):
        name += ".html"
    elif kind == "document" and suffix not in DOCUMENT_EXTENSIONS:
        name += DOCUMENT_TYPES.get(content_type, ".pdf")

    segments += [segment for segment in folders.split("/") if segment] + [name]
    return "/".join(safe_name(segment) for segment in segments)


def write_file(target: Path, data: bytes) -> None:
    """Write a file safely: first as "name.part", then renamed. The scanner ignores ".part"
    files, so it never sees half a file. P24: a file another program holds open (the app's reader,
    Word) cannot be replaced: FileInUse, and the old file stays as it was."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".part")
    temporary.write_bytes(data)
    try:
        os.replace(temporary, target)
    except PermissionError as error:
        temporary.unlink(missing_ok=True)
        raise FileInUse(target.name) from error


# A download's status for each problem of write_problem(): a file in use is "skipped" (tried again next time).
WRITE_STATUS = {"in_use": "skipped", "error": "error"}


MY_VERSION = "my version"   # 41b: your changed copy, kept beside the new version: "<name> (my version)<ext>"


def keep_yours(target: Path, last: str) -> str:
    """41b: before a new version replaces `target`, a file changed on this PC since the last download (`last`: that
    download's sha256) is kept beside it as "<name> (my version)<ext>" (then "(my version 2)"…). Returns its name,
    or "" when the file is the last download as it came (or is not there). OSError: it could not be moved."""
    if not last or not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() == last:
        return ""
    mine, number = target.with_name(f"{target.stem} ({MY_VERSION}){target.suffix}"), 2
    while mine.exists():
        mine = target.with_name(f"{target.stem} ({MY_VERSION} {number}){target.suffix}")
        number += 1
    os.rename(target, mine)
    return mine.name


def write_problem(target: Path, data: bytes, last: str = "") -> tuple[str, str, str]:
    """write_file(), and its problem when it failed: ("", "", kept) written, ("in_use", "", "") a file another program
    holds open, ("error", what failed, "") one that cannot be written. P24: that file's problem only, tried again next
    time. 41b: `last` (the last download's sha256): a file you changed since is kept first (`kept`: its new name)."""
    try:
        kept = keep_yours(target, last)
        write_file(target, data)
    except (FileInUse, PermissionError):
        return "in_use", "", ""
    except OSError as error:
        return "error", _short(error), ""
    return "", "", kept


def free_path(rel_path: str, taken) -> str:
    """P23: `rel_path`, or "name (2).pdf", "name (3).pdf"… when another file has it. `taken(candidate)` says whether a
    path is someone else's; Windows does not tell "TP1.pdf" from "tp1.pdf", so the callers compare without case."""
    candidate, number, path = rel_path, 2, PurePosixPath(rel_path)
    while taken(candidate):
        candidate = str(path.with_name(f"{path.stem} ({number}){path.suffix}"))
        number += 1
    return candidate


def shortened(subject_folder: Path, rel_path: str, folder: str, key: str) -> str:
    """`rel_path`, or a short name made from `key` in `folder`/_longs when the whole path would be very long: such a
    path causes problems on Windows."""
    if len(str(subject_folder / rel_path)) <= MAX_PATH_LENGTH:
        return rel_path
    short_code = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
    return f"{folder}/_longs/{short_code}{PurePosixPath(rel_path).suffix}"


def join_url(base: str, link: str) -> str | None:
    """A link made absolute, or None when it is written wrong ("http://host]/x"): P26, one bad link of a page
    never stops a whole download."""
    try:
        return urljoin(base, link)
    except ValueError:
        return None


def new_session() -> requests.Session:
    """A connection to the internet that introduces the app with its honest name."""
    import requests

    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "fr, en;q=0.8"})
    return session


def crawl(
    subject_folder: Path,
    start_url: str,
    known: dict[str, KnownPage],
    settings: CrawlSettings,
    cancel: threading.Event | None = None,
    progress=None,
    session: requests.Session | None = None,
    deleted: set[str] | None = None,
    taken: dict[str, str] | None = None,
    light: bool = False,
    site_map: SiteMap | None = None,
) -> CrawlReport:
    """Download (or update) one course website. See the rules at the top of this file.
    `known`: what was downloaded last time (empty the first time). `deleted`: the addresses whose file
    you deleted with the app: a document is not asked for, a page is read only for its links.
    `taken`: every path of the subject's site files and its address (also removed ones: P23).
    `light` (Q8a): a known address that rarely changes (`KnownPage.often` False) is not asked; and (Q8b) when the
    site's map is the one of the last check (`site_map`: None never looked for), nothing else is asked.
    `progress(count, url)` is called before each address; setting `cancel` stops the download."""
    return SiteCrawler(subject_folder, start_url, known, settings, cancel, progress, session, deleted,
                       taken=taken, light=light, site_map=site_map).run()


def fetch_anyway(subject_folder: Path, start_url: str, urls: list[str], known: dict[str, KnownPage],
                 settings: CrawlSettings, cancel: threading.Event | None = None,
                 deleted: set[str] | None = None, taken: dict[str, str] | None = None) -> CrawlReport:
    """O18's "Download it anyway": only these addresses (pages or documents that were too big), once, up to
    ANYWAY_MB, with the usual rules (robots.txt, the pause). Their links are not followed."""
    bigger = CrawlSettings(settings.delay_seconds, len(urls), max(settings.max_file_mb, ANYWAY_MB),
                           settings.timeout_seconds, settings.check_every_hours)
    return SiteCrawler(subject_folder, start_url, known, bigger, cancel, deleted=deleted, only=urls,
                       taken=taken).run()


class SiteCrawler:
    """One download of one course website."""

    def __init__(self, subject_folder, start_url, known, settings, cancel=None, progress=None, session=None,
                 deleted=None, only=None, taken=None, light=False, site_map=None):
        self.subject_folder = subject_folder
        self.deleted = deleted or set()
        self.start_url = normalize_url(start_url) or start_url
        self.scope = Scope(self.start_url)
        self.known = known
        self.settings = settings
        self.cancel = cancel or threading.Event()
        self.progress = progress
        self.session = session or new_session()
        self.report = CrawlReport(self.start_url)
        self.only = only                # fetch_anyway: only these addresses
        self.queue = deque()            # addresses waiting to be visited
        self.seen = set()               # addresses already put in the queue
        # O17: the addresses found in a page read now (or remembered with it), not only in an old saved copy.
        self.live = set()
        self.done = set()               # addresses already visited
        self.external_seen = set()
        # Known pages whose text changed: decided at the end of the download (_settle_pending).
        self.pending: list[PendingPage] = []
        # Which path belongs to which address, so two addresses never share one file. P23: without case (one
        # file on Windows), and also the paths of pages that left the site (their files stay).
        self.used_paths = {path.casefold(): url for path, url in (taken or {}).items()}
        self.used_paths.update({page.rel_path.casefold(): url for url, page in known.items()})
        self.requests_made = 0
        self.visited = 0
        self.delay = settings.delay_seconds
        self.robots: RobotFileParser | None = None
        self.light = light and only is None
        self.report.mode = "light" if self.light else "full"
        self.asked_pages = set()        # Q8a: the known pages asked now (_settle_pending's share in a light check)
        self.site_map = site_map        # Q8b: the map as the last check left it

    def run(self) -> CrawlReport:
        try:
            self.robots = self._load_robots()
            if self.robots is not None:
                # The site may ask for a longer wait (Crawl-delay): we respect it, up to MAX_CRAWL_DELAY (P26).
                asked = self.robots.crawl_delay(ROBOTS_NAME) or 0
                self.delay = max(self.settings.delay_seconds, min(asked, MAX_CRAWL_DELAY))
                self.report.delay_used = self.delay
                # Q8b: the map first; a full check reads it too, so that the next light check can compare.
                same = self.only is None and self._ask_map()
                if same and self.light:
                    self.report.mode = "map"    # not published again since the last check: nothing else is asked
                else:
                    self._visit_all()
        except Cancelled:
            self.report.stopped = "cancelled"
        except StopCrawl:
            pass
        self._settle_pending()
        self._learn_map_tag()
        self.report.requests = self.requests_made
        return self.report

    def _visit_all(self) -> None:
        for url in self.only if self.only is not None else [self.start_url]:
            self._add(url)
        self._visit_queue()
        if self.only is None:
            # Pages known from last time but not linked any more: check them too (removed? changed?).
            for url in self.known:
                self._add(url)
            self._visit_queue()

    # ----- the site's map (Q8b) -----

    def _ask_map(self) -> bool:
        """The site's map first. True when it says the site was not published again since the last check.
        `report.map` says what it answered, `report.site_map` what is saved now (None: the saved one stays)."""
        saved = self.site_map
        if saved is not None and saved.url:
            urls = [saved.url]
        elif saved is None or not self.light:
            urls = self._map_candidates()   # never looked for, or a full check: where is it?
        else:
            self.report.map = "none"        # the site has no map: only Q8a's rule
            return False
        for url in urls:
            answer, found = self._read_map(url, saved if saved is not None and saved.url == url else None)
            if answer == "unknown":
                self.report.map = answer
                return False
            if found is not None:
                self.report.map, self.report.site_map = answer, found
                return answer == "same" and found.counts
        self.report.map, self.report.site_map = "none", SiteMap()
        return False

    def _learn_map_tag(self) -> None:
        """Q9: a map without dates counts ("tag") when its ETag is the site's own tag: every page and document read in
        this check has that same ETag (GitLab Pages gives one to every file of a publication). Else it says nothing
        ("plain"). Learnt only from a check that read pages (the same map, ending a light check, keeps its kind)."""
        found = self.report.site_map
        if found is None or not found.url or found.kind == "dates":
            return
        tags = {_tag(result.etag) for result in self.report.results if result.status in ("new", "changed", "unchanged")}
        if tags:
            found.kind = "tag" if found.etag and tags == {_tag(found.etag)} else "plain"

    def _map_candidates(self) -> list[str]:
        """Where the site's map may be: the maps robots.txt names on this site, then sitemap.xml in the start folder
        and in each folder above it (MkDocs puts it at the site's root)."""
        found = []
        for url in self.robots.site_maps() or []:
            url = normalize_url(url)
            if url and self.scope.same_site(url):
                found.append(self.scope.with_start_scheme(url))
        folder = self.scope.folder
        while True:
            found.append(f"{self.scope.scheme}://{self.scope.netloc}{folder}sitemap.xml")
            if folder == "/":
                break
            folder = folder[:folder.rstrip("/").rfind("/") + 1]
        return list(dict.fromkeys(found))[:MAX_MAP_ADDRESSES]

    def _read_map(self, url: str, saved: SiteMap | None) -> tuple[str, SiteMap | None]:
        """One address of a map: ("same" or "new", the map), ("none", None) when no map is there, ("unknown", None)
        when the site gave no answer. The same map: the site says "not changed" (304), or sends it again with the
        same content, ETag and date. A new ETag is a new publication (GitLab Pages gives every file a new one). Q9: a
        map without dates is read too; the same one keeps what the last check learnt of its tag."""
        import requests

        if not self.robots.can_fetch(ROBOTS_NAME, url):
            return "none", None
        headers = changed_since(saved.etag, saved.last_modified) if saved is not None else {}
        try:
            response = self._open(url, headers)
        except Redirected:
            return "none", None
        except requests.RequestException:
            return "unknown", None
        with response:
            status = response.status_code
            etag, last_modified = _validators(response)
            if status == 304 and saved is not None:
                return "same", SiteMap(url, etag or saved.etag, last_modified or saved.last_modified,
                                       saved.fingerprint, saved.kind)
            if status == 429 or status >= 500:
                return "unknown", None
            data = _read_limited(response, self.settings.max_file_bytes, self.cancel) if status == 200 else None
        if data is None or not is_site_map(data):
            return "none", None
        found = SiteMap(url, etag, last_modified, hashlib.sha256(data).hexdigest(),
                        "dates" if MAP_DATES.search(data) else "plain")
        if found.same_as(saved):
            found.kind = saved.kind if found.kind == "plain" else found.kind
            return "same", found
        return "new", found

    # ----- visiting -----

    def _add(self, url: str, stale: bool = False) -> None:
        """Visit this address later. `stale`: it was found only in an old saved copy of a page (O17)."""
        if not stale:
            self.live.add(url)
        if url not in self.seen:
            self.seen.add(url)
            self.queue.append(url)

    def _visit_queue(self) -> None:
        while self.queue:
            self._visit(self.queue.popleft())

    def _visit(self, url: str) -> None:
        import requests

        if url in self.done:
            return
        self.done.add(url)
        known = self.known.get(url)
        if not self.robots.can_fetch(ROBOTS_NAME, url):
            self._result(url, _kind_from_url(url, known), "skipped", problem="robots")
            return
        if url in self.deleted and _kind_from_url(url, known) == "document":
            return  # you deleted its file: not downloaded again
        if self._kept(url, known):
            # Q8a: it rarely changes: not asked today; its links from the last reading are followed (as on a 304).
            self.report.kept += 1
            if known.kind == "page" and known.links is not None:
                self._follow(known.links, url)
            return
        if self.visited >= self.settings.max_pages:
            self.report.stopped = "limit"
            raise StopCrawl
        self.visited += 1
        if known is not None and known.kind == "page":
            self.asked_pages.add(url)
        if self.progress:
            self.progress(self.visited, url)

        try:
            response = self._open(url, self._conditional_headers(known))
            with response:
                self._handle(url, known, response)
        except Redirected as redirection:
            self._result(url, _kind_from_url(url, known), "skipped" if redirection.problem != "error" else "error",
                         problem=redirection.problem, detail=redirection.detail)
        except requests.RequestException as error:
            if url == self.start_url and not self.report.results:
                self.report.stopped, self.report.detail = "unreachable", _short(error)
                raise StopCrawl
            self._result(url, _kind_from_url(url, known), "error", problem=error_problem(error), detail=_short(error))

    def _handle(self, url: str, known: KnownPage | None, response: requests.Response) -> None:
        status = response.status_code
        kind_guess = _kind_from_url(url, known)
        if status == 304 and known:
            self._unchanged(url, known, response)
            return
        if status in (404, 410) and known:
            # Gone from the site: the saved file stays on your PC.
            self._result(url, known.kind, "removed", known.rel_path, fingerprint=known.fingerprint)
            return
        if status >= 500 and url == self.start_url and not self.report.results:
            # P22: the start page answers with an error of the server: nothing was read, so the check did not
            # go well (tried again soon, like a site that cannot be reached).
            self.report.stopped, self.report.detail = "unreachable", f"HTTP {status}"
            raise StopCrawl
        if status >= 400:
            problem = status_problem(status)
            self._result(url, kind_guess, "skipped" if problem == "login" else "error", problem=problem,
                         detail=f"HTTP {status}")
            return

        # The server may have sent us to another address (a "redirection").
        final_url = normalize_url(response.url) or url
        if final_url != url:
            if final_url in self.done:
                return
            self.done.add(final_url)
            self.seen.add(final_url)
            if url in self.live:
                self.live.add(final_url)
            known = self.known.get(final_url, known)

        content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
        kind = _kind(final_url, content_type)
        if kind is None:
            return  # an image, a video...: not a course page or document
        if kind == "page" and known is not None and known.kind == "document":
            # P25: a document's address now gives a web page (often a "not found" or login page sent as a normal
            # answer): it never takes the document's place; the saved file stays.
            self._result(url, "document", "skipped", known.rel_path, problem="not_document",
                         detail=content_type or "text/html")
            return
        if (kind == "page" and not self.scope.inside(final_url)) or not self.scope.same_site(final_url):
            self._result(final_url, kind, "skipped", problem="outside")
            return

        data = _read_limited(response, self.settings.max_file_bytes, self.cancel)
        if data is None:
            self._result(final_url, kind, "skipped", problem="too_big")
        elif kind == "page":
            self._save_page(final_url, known, response, data)
        else:
            self._save_document(final_url, known, response, data, content_type)

    def _unchanged(self, url: str, known: KnownPage, response: requests.Response) -> None:
        """The server said "not changed" (304): nothing is downloaded, the saved file stays."""
        self._result(
            url, known.kind, "unchanged", known.rel_path,
            response.headers.get("ETag", known.etag), response.headers.get("Last-Modified", known.last_modified),
            known.fingerprint,
        )
        if known.kind != "page":
            return
        if known.links is not None:
            # O17: keep exploring with the links the page had when it was read (the same page: "not changed").
            self._follow(known.links, url)
            return
        # Never the case after a first full read (_conditional_headers): the links of the saved copy, which
        # may be old. One of them that leads nowhere is no problem of yours (see _result).
        try:
            data = (self.subject_folder / known.rel_path).read_bytes()
        except OSError:
            return
        self._follow(self._page_links(data, None, url), url, stale=True)

    def _kept(self, url: str, known: KnownPage | None) -> bool:
        """Q8a: in a light check, a known address that rarely changes is not asked (the weekly full check asks it),
        never the start page or an address whose saved file is gone."""
        return (self.light and known is not None and not known.often and url != self.start_url
                and (self.subject_folder / known.rel_path).exists())

    def _save_page(self, url: str, known: KnownPage | None, response: requests.Response, data: bytes) -> None:
        charset = _charset(response.headers.get("Content-Type", ""))
        links, lists = self._links_and_lists(data, charset, url)
        self._follow(links, url)
        if url in self.deleted:
            return  # you deleted this page's file: only its links are followed
        text = extract.html_to_text(data, charset, "html")
        if text.title.lower().startswith("index of"):
            # A list of files made by the server: useful to find files, not worth saving.
            return

        fingerprint = text.fingerprint
        rel_path = known.rel_path if known else self._new_path(url, "page", "")
        target = self.subject_folder / rel_path
        # "Almost no text" looks at the whole page, its menus too: a short lesson is no problem.
        problem = "no_text" if text.page_chars < MIN_PAGE_TEXT else ""
        validators = _validators(response)
        if known is None or not target.exists():
            if self._write(url, "page", rel_path, data):
                self._result(url, "page", "changed" if known else "new", rel_path, *validators, fingerprint,
                             problem, links=links, lists=lists)
            return

        # A known page. Its lesson is the same when its fingerprint is the remembered one, or the
        # one of the saved file itself (fingerprints remembered before 2026-11-11 counted the
        # site's menu too: comparing with the saved file never calls a page "changed" for that).
        saved = None if known.fingerprint == fingerprint else _saved_text(target)
        if known.fingerprint == fingerprint or (saved is not None and saved.fingerprint == fingerprint):
            # The same lesson: the saved file is not touched (but its new links are remembered: O17).
            self._result(url, "page", "unchanged", rel_path, *validators, fingerprint, problem, links=links,
                         lists=lists)
        elif saved is None:
            # The saved file cannot be read any more: it is replaced.
            if self._write(url, "page", rel_path, data):
                self._result(url, "page", "changed", rel_path, *validators, fingerprint, problem, links=links,
                             lists=lists)
        else:
            # The text changed. The lesson, or only something shown on every page of the site?
            # We know at the end, when all the pages were seen: the page waits, not written yet.
            old_lines, new_lines = set(saved.text.splitlines()), set(text.text.splitlines())
            self.pending.append(PendingPage(
                url, rel_path, data, *validators, fingerprint, problem,
                frozenset(new_lines - old_lines), frozenset(old_lines - new_lines), len(text.text), links, lists))

    def _settle_pending(self) -> None:
        """The end of a download: decide about the known pages whose text changed.
        A line added (or removed) on at least half of the site's pages is a change of the site's
        frame: a menu, a header or a notice shown everywhere, on a site that does not name them
        as such. A page with only such changes is left as it is: its lesson did not change, so
        it is not analyzed again. A page with a change of its own is replaced."""
        pending, self.pending = self.pending, []
        if not pending or self.report.stopped in ("cancelled", "slow_down"):
            # Not every page was seen: nothing is decided. The pages stay as they were and are
            # asked for again at the next download.
            return
        counts: Counter = Counter()
        for page in pending:
            counts.update(("+", line) for line in page.added)
            counts.update(("-", line) for line in page.removed)
        # Q8a: a light check saw only the pages it asked: the share is of those.
        site_pages = sum(1 for url, page in self.known.items()
                         if page.kind == "page" and (not self.light or url in self.asked_pages))
        needed = max(MIN_FRAME_PAGES, math.ceil(site_pages * FRAME_SHARE))
        frame = {change for change, count in counts.items() if count >= needed}
        frame_only = [page for page in pending
                      if all(("+", line) in frame for line in page.added)
                      and all(("-", line) in frame for line in page.removed)]
        news = sorted(line for sign, line in frame if sign == "+")

        # What is new in the frame may be news (a notice on every page): the AI must still read
        # it once. It does, in a new page or in a page that really changed. When there is none,
        # one page is replaced anyway: the start page, else the shortest one.
        read_anyway = len(frame_only) < len(pending) or any(
            result.kind == "page" and result.status in ("new", "changed") for result in self.report.results)
        if frame_only and news and not read_anyway:
            chosen = next((page for page in frame_only if page.url == self.start_url), None)
            frame_only.remove(chosen or min(frame_only, key=lambda page: page.chars))

        left_alone = {id(page) for page in frame_only}
        for page in pending:
            if id(page) in left_alone:
                # Its new fingerprint is remembered, so the next download finds it unchanged.
                status = "unchanged"
            elif self._write(page.url, "page", page.rel_path, page.data):
                status = "changed"
            else:
                continue   # P24: in use now: its old fingerprint stays, so the next download replaces it
            self._result(page.url, "page", status, page.rel_path, page.etag, page.last_modified,
                         page.fingerprint, page.problem, links=page.links, lists=page.lists)
        if frame_only:
            self.report.frame_pages = len(frame_only)
            self.report.frame_lines = news
            logger.info("Only the site's frame changed on %d page(s): left as they are", len(frame_only))

    def _save_document(self, url, known, response, data: bytes, content_type: str) -> None:
        if url in self.deleted:
            return  # reached through a redirection: you deleted its file
        if known is not None and known.kind != "document":
            known = None   # a page's address now gives a document: saved beside the page, never over it
        fingerprint = hashlib.sha256(data).hexdigest()
        rel_path = known.rel_path if known else self._new_path(url, "document", content_type)
        target = self.subject_folder / rel_path
        if known and known.fingerprint == fingerprint and target.exists():
            status = "unchanged"
        elif self._write(url, "document", rel_path, data, known.fingerprint if known else ""):
            status = "changed" if known else "new"
        else:
            return
        self._result(url, "document", status, rel_path, *_validators(response), fingerprint)

    def _write(self, url: str, kind: str, rel_path: str, data: bytes, last: str = "") -> bool:
        """Write one saved file. P24: a file another program holds open, or one that cannot be written, is that
        file's problem (tried again at the next download); the rest of the download goes on. 41b: `last`, the last
        download's sha256: a file you changed since is kept beside the new version (the report says so)."""
        problem, detail, kept = write_problem(self.subject_folder / rel_path, data, last)
        if problem:
            self._result(url, kind, WRITE_STATUS[problem], rel_path, problem=problem, detail=detail)
        if kept:
            self.report.kept_yours.append(str(PurePosixPath(rel_path).with_name(kept)))
        return not problem

    # ----- links -----

    def _page_links(self, data: bytes, charset: str | None, page_url: str) -> list[str]:
        """The addresses a page links to that the download cares about (pages, documents), in their order.
        They are remembered with the page (O17) and followed by _follow."""
        return self._links(BeautifulSoup(data, "html.parser", from_encoding=charset), page_url)

    def _links_and_lists(self, data: bytes, charset: str | None, page_url: str) -> tuple[list[str], bool]:
        """A page read now: its links (O17), and whether its lesson lists other pages or files of the course (Q8a).
        The lesson is html_to_text's: not the site's menus (on MkDocs, every page's menu lists every page), nor what
        you never see (a link inside a drawing: TeleInfo's slides, several MB each, would be asked every day)."""
        soup = BeautifulSoup(data, "html.parser", from_encoding=charset)
        links = self._links(soup, page_url)
        base = self._base(soup, page_url)
        for tag in soup(extract.HIDDEN_TAGS):
            tag.decompose()
        extract.remove_site_frame(soup)
        return links, any(url != page_url for url in self._links(soup, page_url, base))

    @staticmethod
    def _base(soup: BeautifulSoup, page_url: str) -> str:
        base_tag = soup.find("base", href=True)
        return (join_url(page_url, base_tag["href"]) if base_tag else None) or page_url

    def _links(self, soup: BeautifulSoup, page_url: str, base: str | None = None) -> list[str]:
        base = base or self._base(soup, page_url)
        found = []
        for tag in soup.find_all(["a", "area", "frame", "iframe"]):
            link = (tag.get("href") or tag.get("src") or "").strip()
            if not link or link.lower().startswith(("mailto:", "javascript:", "tel:", "data:", "#")):
                continue
            joined = join_url(base, link)
            url = normalize_url(joined) if joined else None
            if url is None:
                continue
            if self.scope.same_site(url):
                url = self.scope.with_start_scheme(url)
            if self._wanted(url) and url not in found:
                found.append(url)
        return found

    def _wanted(self, url: str) -> str:
        """What a link is for the download: "document" (anywhere on the site), "page" (under the start
        folder), "external" (a document on another site: only listed), or "" (nothing to do)."""
        suffix = PurePosixPath(urlsplit(url).path).suffix.lower()
        if self.scope.same_site(url):
            if suffix in DOCUMENT_EXTENSIONS:
                return "document"
            if self.scope.inside(url) and suffix not in SKIPPED_EXTENSIONS and not _is_sort_link(url):
                return "page"
            return ""
        return "external" if suffix in DOCUMENT_EXTENSIONS else ""

    def _follow(self, urls: list[str], page_url: str, stale: bool = False) -> None:
        """Visit a page's links later; list its documents on other sites (never downloaded here)."""
        for url in urls:
            wanted = self._wanted(url)
            if wanted == "external":
                if url not in self.external_seen:
                    self.external_seen.add(url)
                    self.report.external.append(ExternalLink(url, page_url))
            elif wanted and self.only is None:
                self._add(url, stale)

    # ----- polite requests -----

    def _load_robots(self) -> RobotFileParser | None:
        """Read the site's rules for programs (robots.txt). None if the site cannot be reached."""
        import requests

        robots_url = f"{self.scope.scheme}://{self.scope.netloc}/robots.txt"
        parser = RobotFileParser(robots_url)
        try:
            response = self._open(robots_url, {}, rules=False)
            with response:
                status = response.status_code
                if status in (401, 403):
                    parser.disallow_all = True
                elif status == 429 or status >= 500:
                    # P26 (RFC 9309): the rules cannot be read now, so nothing may be read: tried again soon (O22).
                    self.report.stopped, self.report.detail = "unreachable", f"robots.txt: HTTP {status}"
                    return None
                elif status >= 300:
                    parser.allow_all = True  # no rules file: everything is allowed
                else:
                    parser.parse(response.text.splitlines())
        except (requests.RequestException, Redirected) as error:
            self.report.stopped, self.report.detail = "unreachable", _short(error)
            return None
        return parser

    def _get(self, url: str, headers: dict | None = None) -> requests.Response:
        """One polite request: wait between requests, and stop if you clicked Cancel. Its redirections are
        followed by _open."""
        # Event.wait(seconds) waits, but returns True at once if Cancel was clicked.
        if self.requests_made and self.cancel.wait(self.delay):
            raise Cancelled
        if self.cancel.is_set():
            raise Cancelled
        self.requests_made += 1
        try:
            return self.session.get(
                url, headers=headers or {}, timeout=(10, self.settings.timeout_seconds), stream=True,
                allow_redirects=False,
            )
        except ValueError as error:
            # requests reads a redirection's address even when it does not follow it (P26).
            raise Redirected("error", "a redirection to an address written wrong") from error

    def _open(self, url: str, headers: dict, rules: bool = True) -> requests.Response:
        """A polite request whose redirections are followed here (P26): each one waits like any request, at
        most MAX_REDIRECTS in a row, and (`rules`) only to the same site and where robots.txt allows."""
        response = self._get_patiently(url, headers)
        for _hop in range(MAX_REDIRECTS):
            if not response.is_redirect:
                return response
            joined = join_url(response.url, response.headers.get("Location", ""))
            response.close()
            target = normalize_url(joined) if joined else None
            if target is None:
                raise Redirected("error", "a redirection to an address written wrong")
            if rules and not self.scope.same_site(target):
                raise Redirected("outside", target)
            if rules and not self.robots.can_fetch(ROBOTS_NAME, target):
                raise Redirected("robots", target)
            response = self._get_patiently(target, headers)
        if not response.is_redirect:
            return response
        response.close()
        raise Redirected("error", "too many redirections")

    def _get_patiently(self, url: str, headers: dict) -> requests.Response:
        """Like _get, but if the site says "too many requests" (429), wait as long as it asks, once."""
        response = self._get(url, headers)
        if response.status_code not in (429, 503):
            return response
        wait = _retry_after_seconds(response.headers.get("Retry-After"))
        response.close()
        if self.cancel.wait(wait):
            raise Cancelled
        response = self._get(url, headers)
        if response.status_code in (429, 503):
            response.close()
            self.report.stopped = "slow_down"
            raise StopCrawl
        return response

    def _conditional_headers(self, known: KnownPage | None) -> dict:
        """Ask "changed since last time?": the server answers 304 if not, and sends nothing. A page whose
        links are not known yet is read whole once (O17): its saved copy may hold old links; so is a page not
        read since Q8 (does its lesson list other pages or files?)."""
        if known is None or not (self.subject_folder / known.rel_path).exists():
            return {}
        if known.kind == "page" and (known.links is None or known.lists is None):
            return {}
        return changed_since(known.etag, known.last_modified)

    def _new_path(self, url: str, kind: str, content_type: str) -> str:
        rel_path = url_to_rel_path(url, self.scope, kind, content_type)
        # Two addresses can give the same name ("a/" and "a/index.html", "TP1.pdf" and "tp1.pdf"): a number.
        candidate = free_path(rel_path, lambda path: self.used_paths.get(path.casefold(), url) != url)
        candidate = shortened(self.subject_folder, candidate, SITE_FOLDER, url)
        self.used_paths[candidate.casefold()] = url
        return candidate

    def _result(self, url, kind, status, rel_path="", etag="", last_modified="", fingerprint="", problem="", detail="",
                links=None, lists=None):
        if problem and url not in self.live and url not in self.known:
            # O17: a link found only in an old saved copy of a page (the site renamed its files since): it
            # leading nowhere is not a problem of yours.
            logger.info("An old link of a saved page: %s (%s)", problem, detail or url)
            return
        self.report.results.append(
            PageResult(url, kind, status, rel_path, etag, last_modified, fingerprint, problem, detail, links, lists)
        )


def download_external(
    subject_folder: Path, url: str, settings: CrawlSettings,
    folder: str = SITE_FOLDER, anyway: bool = False, taken: frozenset[str] = frozenset(), own_path: str = "",
) -> tuple[str, str, str]:
    """Download ONE file from another site, only because you clicked its Download button.
    It is saved in '<folder>/Autres sites/<site>/' (folder: "Site web", or "Cyberlearn" for a file
    that a Cyberlearn page links). Returns (path inside the subject folder, ETag, Last-Modified).
    `anyway`: O18's "Download it anyway" for a file that was too big (up to ANYWAY_MB). `taken`: the paths
    of the subject's other files on other sites, without case (P23); `own_path`: this file's path last time."""
    import requests

    session = new_session()
    largest = int(max(settings.max_file_mb, ANYWAY_MB) * 1024 * 1024) if anyway else settings.max_file_bytes
    try:
        response = session.get(url, timeout=(10, settings.timeout_seconds), stream=True)
        with response:
            if response.status_code >= 400:
                raise DownloadError(status_problem(response.status_code), f"HTTP {response.status_code}")
            data = _read_limited(response, largest)
            content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
            validators = _validators(response)
    except requests.RequestException as error:
        raise DownloadError(error_problem(error), _short(error)) from error
    if data is None:
        raise DownloadError("too_big")
    parts = urlsplit(normalize_url(url) or url)
    name = unquote(PurePosixPath(parts.path).name) or "document"
    if PurePosixPath(name).suffix.lower() not in DOCUMENT_EXTENSIONS:
        name += DOCUMENT_TYPES.get(content_type, ".pdf")
    rel_path = "/".join([folder or SITE_FOLDER, OTHER_SITES, safe_name(parts.netloc), safe_name(name)])
    if own_path and PurePosixPath(own_path).suffix.lower() == PurePosixPath(rel_path).suffix.lower():
        rel_path = own_path   # a new version takes the place of the one downloaded before
    else:
        # P23: "a/slides.pdf" and "b/slides.pdf" of one site are two files: "slides (2).pdf".
        rel_path = free_path(rel_path, lambda path: path.casefold() in taken)
    problem, detail, _kept = write_problem(subject_folder / rel_path, data)
    if problem:
        raise DownloadError(problem, detail)
    return rel_path, *validators


def external_changed(url: str, etag: str, last_modified: str, settings: CrawlSettings,
                     session: requests.Session | None = None) -> bool | None:
    """Ask another site whether a file you downloaded changed, WITHOUT downloading it again:
    we send "changed since?" (ETag / Last-Modified) and close the answer before reading it.
    True = changed, False = not changed, None = cannot tell (site down, or no ETag/Last-Modified)."""
    import requests

    headers = changed_since(etag, last_modified)
    if not headers:
        return None
    session = session or new_session()
    try:
        response = session.get(url, headers=headers, timeout=(10, settings.timeout_seconds), stream=True)
    except requests.RequestException:
        return None
    with response:  # the body is never read
        if response.status_code == 304:
            return False
        if response.status_code >= 400:
            return None
        new_etag, new_last_modified = _validators(response)
        if etag and new_etag:
            return new_etag != etag
        if last_modified and new_last_modified:
            return new_last_modified != last_modified
        return None


def check_external_files(files: list[tuple[int, str, str, str]], settings: CrawlSettings,
                         cancel: threading.Event | None = None) -> list[int]:
    """Check downloaded files on other sites, politely (a pause between two questions).
    `files`: (id, address, ETag, Last-Modified). Returns the ids that have a new version."""
    changed = []
    session = new_session()
    for number, (file_id, url, etag, last_modified) in enumerate(files):
        if cancel is not None and cancel.is_set():
            break
        if number:
            # The polite pause, always (a cancel ends it at once).
            (cancel or threading.Event()).wait(settings.delay_seconds)
        if external_changed(url, etag, last_modified, settings, session):
            changed.append(file_id)
    return changed


# ----- small helpers -----

def is_site_map(data: bytes) -> bool:
    """Q8b: a site's map (see MAP_ROOT); Q9: also one without dates (its `SiteMap.kind` says whether it counts)."""
    return MAP_ROOT.search(data[:8192]) is not None


def _tag(etag: str) -> str:
    """Q9: an ETag as the site's own tag, the same for a compressed answer: without its "weak" mark (W/) and without
    a compression ending (COMPRESSED_TAG)."""
    return COMPRESSED_TAG.sub("", etag[2:] if etag.startswith("W/") else etag)


def _kind(url: str, content_type: str) -> str | None:
    """'page', 'document', or None (something else: an image, a video...)."""
    if content_type in DOCUMENT_TYPES:
        return "document"
    suffix = PurePosixPath(urlsplit(url).path).suffix.lower()
    if suffix in DOCUMENT_EXTENSIONS and content_type in ("", "application/octet-stream", "binary/octet-stream"):
        return "document"
    if content_type in PAGE_TYPES or (content_type == "" and suffix in ("", ".html", ".htm")):
        return "page"
    return None


def _kind_from_url(url: str, known: KnownPage | None) -> str:
    if known:
        return known.kind
    return "document" if PurePosixPath(urlsplit(url).path).suffix.lower() in DOCUMENT_EXTENSIONS else "page"


def _is_sort_link(url: str) -> bool:
    """Server file lists have links like '?C=M;O=A' that only change the sorting: skip them."""
    return re.fullmatch(r"C=[NMSD][;&]O=[AD]", urlsplit(url).query) is not None


def _read_limited(response: requests.Response, max_bytes: int, cancel: threading.Event | None = None) -> bytes | None:
    """Read the answer, but stop (None) if it is bigger than max_bytes."""
    length = response.headers.get("Content-Length", "")
    if length.isdigit() and int(length) > max_bytes:
        return None
    chunks, total = [], 0
    for chunk in response.iter_content(64 * 1024):
        if cancel is not None and cancel.is_set():
            raise Cancelled
        total += len(chunk)
        if total > max_bytes:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _saved_text(target: Path) -> extract.ExtractedText | None:
    """The lesson of the page saved on this PC, or None when the file cannot be read."""
    try:
        return extract.html_to_text(target.read_bytes())
    except OSError:
        return None


def _validators(response: requests.Response) -> tuple[str, str]:
    """(ETag, Last-Modified): what we send back next time to ask "changed since?"."""
    return response.headers.get("ETag", ""), response.headers.get("Last-Modified", "")


def changed_since(etag: str, last_modified: str) -> dict:
    """The headers that ask "changed since last time?" (none without an ETag or a date): the server answers 304 if
    not, and sends nothing."""
    headers = {}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    return headers


def _charset(content_type_header: str) -> str | None:
    match = re.search(r"charset=([\w.-]+)", content_type_header, re.IGNORECASE)
    return match.group(1) if match else None


def _retry_after_seconds(value: str | None) -> float:
    """How long the site asks us to wait (between 1 and 60 seconds; 30 when it does not say)."""
    return number_in(value, 30, 1, 60, float)


def _short(error) -> str:
    return str(error)[:200]
