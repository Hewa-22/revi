"""
"Download from Cyberlearn" (part 17c). With the login's session (17b) the app reads your course
list, then downloads the files of the courses linked to a subject, one course after the other, in
a background thread (app/web/moodle.py reads; it never uses the database). Not logged in, or the
session ended: the login window opens first, and the download starts again once you are logged in.
At the end the main window shows the result and the usual ask-first analysis.
"""
import logging
import traceback
from dataclasses import replace
from datetime import datetime
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from app import announced, cyberlearn, i18n
from app.i18n import t
from app.ui.background import Job
from app.ui.site_download import anyway_text
from app.ui.work_progress import Work
from app.web import crawler, moodle, sites

logger = logging.getLogger(__name__)


def failed_work(error: Exception) -> Exception:
    """A piece of Cyberlearn work that failed gives its error back as its result (Job's `failed`)."""
    if not isinstance(error, (moodle.LoginNeeded, crawler.Cancelled)):
        # P28: the traceback without the session's key (an error may name the address it asked for).
        logger.error("Cyberlearn work failed\n%s", moodle.SECRET.sub(
            r"\1…", "".join(traceback.format_exception(error))))
    return error


class CyberlearnControl(QObject):
    finished = Signal(list)          # [(subject, CrawlReport)]: the main window shows the result
    message = Signal(str)            # the small "done" message
    courses_changed = Signal()       # your course list was read: Settings and Add subject follow
    courses_ended = Signal()         # 41c: no list came (login closed, failed, busy): Add subject's button is back
    settings_requested = Signal()    # no course is linked to a subject yet: Settings opens
    anyway_finished = Signal(str)    # O18's "Download it anyway" ended: its small message (files were saved)

    def __init__(self, conn, etudes, settings: crawler.CrawlSettings, login, parent=None,
                 pause: float = moodle.PAUSE_SECONDS):
        super().__init__(parent)
        self.conn = conn
        self.etudes = etudes
        self.settings = settings     # the website downloader's: the largest file, the pause for other sites' files
        self.pause = pause           # Q8c: the school account's own pause between two requests
        self.login = login
        self.parent_window = parent
        self.clock = datetime.now
        self.job: Job | None = None
        self.reader: moodle.Reader | None = None
        self.after_login = None      # (mode, subject ids): what starts once you are logged in
        self.mode = ""
        self.subject_ids = None
        self.queue: list = []
        self.results: list = []
        self.current = None
        self.cancelled = False
        # The progress shows on the "Download from Cyberlearn" buttons (the fix round, F2).
        self.work = Work(t("cyberlearn_title"), self)
        login.changed.connect(self._login_changed)
        login.closed.connect(self._login_closed)
        QApplication.instance().aboutToQuit.connect(self.stop_now)

    def busy(self) -> bool:
        return self.job is not None

    def download(self, subject_ids=None) -> None:
        """"Download from Cyberlearn": every linked course, or only those of these subjects."""
        self._begin("download", subject_ids)

    def read_courses(self) -> None:
        """Only read your course list (for the Add subject window)."""
        if self.job is not None:
            self.courses_ended.emit()   # a download runs (its button shows it): try again after it
            return
        self._begin("courses", None)

    def download_anyway(self, subject_id: int, course_id: int, results: list) -> None:
        """O18's "Download it anyway": a course's files that were too big, once (the login first if needed)."""
        self._begin("anyway", (subject_id, course_id, results))

    def _begin(self, mode: str, subject_ids) -> None:
        if self.job is not None:
            return    # it runs already: its button shows it
        session = self.login.session
        if session is None:
            self.after_login = (mode, subject_ids)
            self.message.emit(t("cyberlearn_login_first"))
            self.login.login()
            return
        self.mode, self.subject_ids = mode, subject_ids
        self.queue, self.results, self.cancelled = [], [], False
        site = self.login.site()
        http = moodle.make_http(session.cookies, session.user_agent, session.host,
                                secure=urlsplit(site).scheme == "https")   # P28: the session only by https
        self.reader = moodle.Reader(site, http, replace(self.settings, delay_seconds=self.pause))
        if mode == "anyway":
            self._anyway(*subject_ids)
            return
        self.work.begin_or_show(self.cancel, t("cyberlearn_reading_courses"))
        reader, now = self.reader, self.clock().timestamp()
        self._run(lambda progress: moodle.read_courses(reader, now), self._courses_read)

    def _anyway(self, subject_id: int, course_id: int, results: list) -> None:
        course = next((row for row in cyberlearn.to_download(self.conn, [subject_id]) if row["moodle_id"] == course_id),
                      None)
        if course is None:
            self.reader = None
            return
        self.current = course
        folder, title, reader = self.etudes / course["subject"], course["title"], self.reader
        known = cyberlearn.known_files(self.conn, subject_id, course_id)
        used = cyberlearn.used_paths(self.conn, subject_id)
        self.work.begin_or_show(self.cancel, t("cyberlearn_starting", subject=course["subject"], course=title))
        self._run(lambda progress: moodle.download_anyway(folder, reader, course_id, title, known, used, results),
                  self._anyway_done)

    def _anyway_done(self, report) -> None:
        self._end_job()
        course, self.current = self.current, None
        if isinstance(report, moodle.LoginNeeded) or getattr(report, "stopped", "") == "login":
            self._session_ended()
            return
        self._close_progress()
        self.reader = None
        if isinstance(report, Exception):
            self.message.emit(t("cyberlearn_failed", error=moodle.safe(report)[:120]))
            return
        cyberlearn.save_files(self.conn, course["subject_id"], course["moodle_id"], report, self.clock())
        self.anyway_finished.emit(anyway_text(course["subject"], report))

    def _run(self, work, finished) -> None:
        self.job = Job(work, failed=failed_work)
        self.reader.cancel = self.job.cancel_event
        self.job.progress.connect(self._progress)
        self.job.done.connect(finished)
        self.job.start()

    def _end_job(self) -> None:
        if self.job is not None:
            self.job.wait()
            self.job = None

    def _courses_read(self, result) -> None:
        self._end_job()
        if self._failed(result):
            return
        new = cyberlearn.save_courses(self.conn, result, self.clock())
        logger.info("Cyberlearn: %d course(s) read, %d new", len(result), len(new))
        self.courses_changed.emit()
        if self.mode == "courses":
            self._close_progress()
            self.message.emit(t("cyberlearn_courses_read", count=len(result)))
            return
        self.queue = list(cyberlearn.to_download(self.conn, self.subject_ids))
        if not self.queue:
            self._close_progress()
            self.message.emit(t("cyberlearn_link_first"))
            self.settings_requested.emit()
            return
        self._next()

    def _next(self) -> None:
        if self.cancelled or not self.queue:
            self._finish()
            return
        course = self.current = self.queue.pop(0)
        subject_id, course_id, title = course["subject_id"], course["moodle_id"], course["title"]
        folder = self.etudes / course["subject"]
        known = cyberlearn.known_files(self.conn, subject_id, course_id)
        used = cyberlearn.used_paths(self.conn, subject_id)
        first = all(subject["id"] != subject_id for subject, _report in self.results)
        external = sites.downloaded_external(self.conn, subject_id, moodle.FOLDER) if first else []
        reader, settings = self.reader, self.settings
        self.work.begin_or_show(self.cancel, t("cyberlearn_starting", subject=course["subject"], course=title))

        today = self.clock().date()

        def work(progress):
            report = moodle.download_course(folder, reader, course_id, title, known, used, progress, today)
            if external and report.stopped in ("", "limit"):
                # Files on other sites you downloaded: only asked whether they changed (Stage 6).
                report.external_updates = crawler.check_external_files(external, settings, reader.cancel)
            return report

        self._run(work, self._course_done)

    def _course_done(self, report) -> None:
        self._end_job()
        course = self.current
        if isinstance(report, moodle.LoginNeeded):
            self._session_ended()
            return
        if isinstance(report, Exception):
            report = crawler.CrawlReport(course["title"], stopped="error", detail=moodle.safe(report))
        now = self.clock()
        cyberlearn.save_files(self.conn, course["subject_id"], course["moodle_id"], report, now)
        if report.stopped in ("", "limit"):
            # The course page was read: its "available from" notes, and the update of an announced day (17d).
            announced.save_cyberlearn(self.conn, course["subject_id"], course["moodle_id"],
                                      getattr(report, "announced", []), now)
            announced.mark_done(self.conn, course["subject_id"], "cyberlearn", now)
        if report.stopped == "login":
            self._session_ended()
            return
        subject = {"id": course["subject_id"], "name": i18n.facts(course["subject"], course["title"])}
        self.results.append((subject, report))
        if report.stopped == "cancelled":
            self.cancelled = True
        self._next()

    def _failed(self, result) -> bool:
        """The course list could not be read: say why (a session that ended: log in again)."""
        if isinstance(result, moodle.LoginNeeded):
            self._session_ended()
        elif isinstance(result, crawler.Cancelled):
            self._close_progress()
            self.courses_ended.emit()
        elif isinstance(result, Exception):
            self._close_progress()
            self.message.emit(t("cyberlearn_failed", error=moodle.safe(result)[:120]))
            self.courses_ended.emit()
        else:
            return False
        return True

    def _session_ended(self) -> None:
        """Cyberlearn showed its login page: log in again, and the same work starts again (what was
        already downloaded is known, so it goes fast)."""
        self._close_progress()
        self.after_login = (self.mode, self.subject_ids)
        self.reader = None
        self.login.expire()
        self.message.emit(t("cyberlearn_session_ended"))
        self.login.login()

    def _finish(self) -> None:
        self._close_progress()
        results, self.results = self.results, []
        self.reader = None
        if results:
            self.finished.emit(results)

    def _login_changed(self) -> None:
        if self.login.session is not None and self.after_login is not None:
            mode, subject_ids = self.after_login
            self.after_login = None
            self._begin(mode, subject_ids)

    def _login_closed(self) -> None:
        if self.login.session is None:
            self.after_login = None   # you closed the login window: nothing starts later by surprise
            self.courses_ended.emit()

    # ----- the progress -----

    def _progress(self, count: int, name: str) -> None:
        if self.current is not None:
            self.work.show(t("cyberlearn_progress", subject=self.current["subject"], course=self.current["title"],
                             count=count, name=name))

    def _close_progress(self) -> None:
        self.work.end()

    def cancel(self) -> None:
        """Cancel: the download stops at the next request (what is saved stays)."""
        self.cancelled = True
        if self.job is not None:
            self.job.cancel_event.set()

    def stop_now(self) -> None:
        """The app is closing: stop and wait (5 seconds at most)."""
        self.cancelled = True
        if self.job is not None and self.job.isRunning():
            self.job.cancel_event.set()
            self.job.wait(5000)
