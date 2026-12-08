"""
Downloads course websites in the background, so the window stays usable. The progress shows on
the "Check for updates now" button (a `Work`, app/ui/work_progress.py), with Cancel in its details.

A "thread" is a second line of work running at the same time as the window.
The download runs there; the window only receives messages ("signals") from it.
The database is only used by the window, never by the background thread.
"""
import logging
import threading
import time
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from app.i18n import t
from app.ui.background import Job
from app.ui.work_progress import Work
from app.web import crawler, sites

logger = logging.getLogger(__name__)

# Q9: app.log says what a map without dates is worth.
MAP_KINDS = {"tag": ", no dates, the site's own tag", "plain": ", no dates and a tag of its own: not used"}


def crawl_job(subject_folder: Path, start_url: str, known: dict, settings: crawler.CrawlSettings, external: list,
              deleted: set, taken: dict, light: bool, site_map: crawler.SiteMap | None) -> Job:
    """One website download in the background: `progress` gives the addresses visited and the current address,
    `done` the CrawlReport. `external`: the files already downloaded from other sites, as (id, address, ETag,
    Last-Modified): only asked whether they changed (Stage 6). `taken`: the paths in use (P23). `light`: Q8's light
    check (the site's map first; what rarely changes is not asked)."""
    cancel = threading.Event()

    def work(progress) -> crawler.CrawlReport:
        report = crawler.crawl(subject_folder, start_url, known, settings, cancel=cancel, progress=progress,
                               deleted=deleted, taken=taken, light=light, site_map=site_map)
        if report.stopped != "unreachable":
            report.external_updates = crawler.check_external_files(external, settings, cancel)
        return report

    return Job(work, failed=partial(_failed_report, "Website download failed", start_url), cancel_event=cancel)


def download_job(subject_folder: Path, url: str, settings: crawler.CrawlSettings, tag, folder: str,
                 anyway: bool = False, paths: tuple = ("", frozenset())) -> Job:
    """One file from another site downloaded in the background (after you clicked Download). `done` gives (tag,
    outcome): outcome = (rel_path, etag, last_modified) or a DownloadError; `tag` tells the window which row it was.
    `paths`: this file's own path last time and the other files' paths (sites.external_paths, P23)."""
    own_path, taken = paths
    return Job(lambda _progress: (tag, crawler.download_external(subject_folder, url, settings, folder=folder,
                                                                 anyway=anyway, taken=taken, own_path=own_path)),
               failed=partial(_failed_download, tag, url))


def _failed_report(what: str, start_url: str, error: Exception) -> crawler.CrawlReport:
    """A website's download that failed (the Job's `failed`): logged, and a report that says so."""
    logger.exception(what)
    return crawler.CrawlReport(start_url, stopped="error", detail=str(error)[:200])


def _failed_download(tag, url: str, error: Exception) -> tuple:
    """A file of another site that could not be downloaded (the Job's `failed`): (tag, its DownloadError); another
    error is logged and becomes one."""
    if not isinstance(error, crawler.DownloadError):
        logger.exception("Download of %s failed", url)
        error = crawler.DownloadError("error", str(error)[:200])
    return tag, error


class SiteDownloader(QObject):
    """Downloads the websites of one or more subjects, one after the other. When everything is done,
    `finished` gives a list of (subject row, report)."""

    finished = Signal(list)

    def __init__(self, conn, etudes: Path, settings: crawler.CrawlSettings, subjects: list, parent_window,
                 quiet: bool = False, work: Work | None = None):
        """`quiet=True`: an automatic check in the background, with no result window at the end.
        `work`: where the progress shows (the main window's, under "Check for updates now")."""
        super().__init__(parent_window)
        self.quiet = quiet
        self.conn = conn
        self.etudes = etudes
        self.settings = settings
        self.waiting = list(subjects)
        self.results: list = []
        self.subject = None
        self.thread: Job | None = None
        self.external_count = 0   # the files of other sites the check asks about (for the log)
        self.started = 0.0
        self.cancelled = False
        self.work = work if work is not None else Work(t("crawl_title"), self)
        # If the app closes during a download, stop it cleanly first.
        QApplication.instance().aboutToQuit.connect(self.stop_now)

    def start(self) -> None:
        self._next()

    def make_visible(self, subjects: list) -> None:
        """You asked for a check while this one ran quietly in the background: add the subjects it
        did not have, and show the result window at the end."""
        self.quiet = False
        planned = {subject["id"] for subject in self.waiting} | {subject["id"] for subject, _report in self.results}
        if self.subject is not None:
            planned.add(self.subject["id"])
        self.waiting += [subject for subject in subjects if subject["id"] not in planned]

    def _next(self) -> None:
        if self.cancelled or not self.waiting:
            self.work.end()
            self.finished.emit(self.results)
            return
        self.subject = self.waiting.pop(0)
        known = sites.known_pages(self.conn, self.subject["id"])
        external = sites.downloaded_external(self.conn, self.subject["id"])
        # Q8a: a check you asked for is full; an automatic one is light, except once a week and on announced days.
        light = self.quiet and sites.light_check(self.conn, self.subject["id"])
        self.thread = crawl_job(self.etudes / self.subject["name"], self.subject["start_url"], known,
                                self.settings, external, sites.deleted_urls(self.conn, self.subject["id"]),
                                sites.taken_paths(self.conn, self.subject["id"]), light,
                                sites.site_map(self.conn, self.subject["id"]))
        self.external_count = len(external)
        self.started = time.monotonic()
        self.thread.progress.connect(self._show_progress)
        self.thread.done.connect(self._done)
        self.work.begin_or_show(self.cancel, t("crawl_starting", subject=self.subject["name"]))
        self.thread.start()

    def _show_progress(self, visited: int, url: str) -> None:
        self.work.show(t("crawl_progress", subject=self.subject["name"], count=visited, url=_shorten(url)))

    def _done(self, report: crawler.CrawlReport) -> None:
        self.thread.wait()
        # Q8: what each check asked (its kind, the map's answer, its requests, how long), for a look at app.log. Q9: a
        # map without dates says whether it counts (the site's own tag) or not.
        found = report.site_map.url if report.site_map is not None else ""
        kind = MAP_KINDS.get(report.site_map.kind, "") if found else ""
        logger.info("Website check of %s: %s, the map %s%s, %d request(s) in %d s, %d new, %d changed, %d not asked "
                    "(they rarely change), %d file(s) on other sites asked%s", self.subject["name"], report.mode,
                    report.map or "not asked", f" ({urlsplit(found).path}{kind})" if found else "", report.requests,
                    time.monotonic() - self.started,
                    sum(1 for result in report.results if result.status == "new"),
                    sum(1 for result in report.results if result.status == "changed"), report.kept,
                    self.external_count, f", stopped: {report.stopped}" if report.stopped else "")
        self.results.append((self.subject, report))
        self._next()

    def cancel(self) -> None:
        """You clicked Cancel: the download stops at the next address (what is saved stays)."""
        self.cancelled = True
        if self.thread is not None:
            self.thread.cancel()

    def stop_now(self) -> None:
        """The app is closing: stop the download and wait for it (5 seconds at most)."""
        self.cancelled = True
        if self.thread is not None and self.thread.isRunning():
            self.thread.cancel()
            self.thread.wait(5000)


class AnywayDownload(QObject):
    """Downloads one subject's too big website files anyway, then saves them (only this window's thread
    uses the database). `finished(text)`: the small message to show."""

    finished = Signal(str)

    def __init__(self, conn, etudes: Path, settings: crawler.CrawlSettings, subject, urls: list[str], parent=None):
        super().__init__(parent)
        self.conn = conn
        self.subject = subject
        folder, start_url, cancel = etudes / subject["name"], subject["start_url"], threading.Event()
        known, deleted, taken = (sites.known_pages(conn, subject["id"]), sites.deleted_urls(conn, subject["id"]),
                                 sites.taken_paths(conn, subject["id"]))
        # O18: those addresses, once, in the background; `done` gives their CrawlReport.
        self.thread = Job(lambda _progress: crawler.fetch_anyway(folder, start_url, urls, known, settings, cancel,
                                                                 deleted, taken),
                          failed=partial(_failed_report, "Download it anyway failed", start_url), cancel_event=cancel)
        self.thread.done.connect(self._done)
        QApplication.instance().aboutToQuit.connect(self.stop_now)

    def start(self) -> None:
        self.thread.start()

    def _done(self, report: crawler.CrawlReport) -> None:
        self.thread.wait()
        sites.save_report(self.conn, self.subject["id"], report, partial=True)
        self.finished.emit(anyway_text(self.subject["name"], report))

    def stop_now(self) -> None:
        if self.thread.isRunning():
            self.thread.cancel_event.set()
            self.thread.wait(5000)


# The reasons "Download it anyway" says in plain words (texts "reason_<kind>").
ANYWAY_REASONS = ("not_found", "no_answer", "login", "too_big", "unreachable", "cancelled", "in_use",
                  "not_document")


def anyway_text(subject: str, report: crawler.CrawlReport) -> str:
    """What "Download it anyway" did (a website's or Cyberlearn's): the files saved, else why none was."""
    saved = sum(1 for result in report.results if result.status in ("new", "changed", "unchanged"))
    if saved:
        return t("anyway_done", subject=subject, count=saved)
    reason = next((result.problem for result in report.results if result.problem), report.stopped)
    return t("anyway_failed", subject=subject,
             reason=t("download_reason_" + reason) if reason in ANYWAY_REASONS else reason or "?")


def _shorten(url: str, limit: int = 80) -> str:
    return url if len(url) <= limit else url[: limit - 1] + "…"
