"""
Reads the Cyberlearn calendar (part 17a) in the background: every 6 hours (config.json's
"cyberlearn" group; main.py's timer asks every 10 minutes whether it is due) and when you click
"Check now" on the Settings page. The thread only fetches the text; the window's thread saves it
(app/cyberlearn.py). The address holds a key: it never goes into the log or a message.
"""
import logging
import re
import sqlite3
from datetime import datetime

from PySide6.QtCore import QCoreApplication, QObject, Signal

from app import cyberlearn
from app.config import settings_group
from app.i18n import t
from app.ui.background import Job
from app.web.crawler import USER_AGENT

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 30
WAIT_AT_QUIT_MS = 5000   # P43: how long a reading may still run when the app closes


def fetch(url: str) -> str:
    """The calendar's iCal text (one polite request)."""
    import requests

    response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_SECONDS)
    response.raise_for_status()
    response.encoding = response.encoding or "utf-8"
    if "BEGIN:VCALENDAR" not in response.text[:500].upper():
        raise ValueError("the address does not give a calendar")
    return response.text


def problem_text(error: Exception, url: str) -> str:
    """What went wrong, without the address and without any "?…" part of a web address."""
    text = f"{type(error).__name__}: {error}".replace(url, "…")
    return re.sub(r"\?\S*", "?…", text)[:200]


class CalendarControl(QObject):
    """The readings of the Cyberlearn calendar."""

    changed = Signal()     # the dates or the courses changed: the pages refresh
    message = Signal(str)  # the small "done" message

    def __init__(self, conn: sqlite3.Connection, config: dict, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.config = config
        self.clock = datetime.now
        self.fetcher = fetch        # the tests replace it
        self.waiting = None         # Q10: the main window's WakeWatch.waiting (no automatic reading while it is True)
        self.thread: Job | None = None
        self.quiet = True
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.stop_now)

    def stop_now(self) -> None:
        """P43: the app is closing: a reading that runs finishes first (it was never waited for); its answer is
        dropped (read again at the next start)."""
        thread = self.thread
        if thread is not None and thread.isRunning():
            thread.done.disconnect(self._fetched)
            thread.wait(WAIT_AT_QUIT_MS)

    def address(self) -> str:
        group = settings_group(self.config, "cyberlearn")
        return str(group.get("calendar_url") or "").strip()

    def hours(self) -> float:
        group = settings_group(self.config, "cyberlearn")
        try:
            return max(1.0, float(group.get("calendar_hours", 6)))
        except (TypeError, ValueError):
            return 6.0

    def busy(self) -> bool:
        return self.thread is not None

    def check_if_due(self) -> None:
        """The timer: a quiet reading when the last one is old enough (Q10: not in the minutes after the PC woke)."""
        if self.waiting is not None and self.waiting():
            return
        if self.address() and not self.busy() and cyberlearn.due(self.conn, self.hours(), self.clock()):
            self.check(quiet=True)

    def check(self, quiet: bool = False) -> None:
        """Read the calendar now. `quiet`: say something only when dates changed."""
        url = self.address()
        if not url:
            if not quiet:
                self.message.emit(t("calendar_no_address"))
            return
        if self.busy():
            return
        self.quiet = quiet
        fetcher = self.fetcher
        # The thread only fetches, once; its answer is (the iCal text or "", the problem or "").
        self.thread = Job(lambda _progress: (fetcher(url), ""), failed=lambda error: ("", problem_text(error, url)))
        # Connected to a METHOD of this object (not a lambda): Qt then runs it in the window's thread.
        self.thread.done.connect(self._fetched)
        self.thread.start()
        self.changed.emit()

    def _fetched(self, answer: tuple[str, str]) -> None:
        text, problem = answer
        thread, self.thread = self.thread, None
        if thread is not None:
            thread.wait()
        now = self.clock()
        if not problem:
            try:
                events = cyberlearn.parse(text)
                result = cyberlearn.sync(self.conn, events, now)
            except Exception as error:
                # P20: a reading that cannot be saved is a failed reading: the next one comes at its usual time.
                problem = problem_text(error, self.address())
        if problem:
            cyberlearn.log_check(self.conn, now, "failed", detail=problem)
            logger.warning("The Cyberlearn calendar could not be read: %s", problem)
            if not self.quiet:
                self.message.emit(t("calendar_failed", reason=problem))
            self.changed.emit()
            return
        cyberlearn.log_check(self.conn, now, "ok", result.events)
        logger.info("Cyberlearn calendar read: %d dates, %d new, %d removed, %d new courses",
                    result.events, result.new, result.removed, len(result.new_courses))
        if result.new_courses:
            self.message.emit(t("calendar_new_courses", count=len(result.new_courses)))
        elif not self.quiet or result.new or result.removed:
            self.message.emit(t("calendar_checked", count=result.events, new=result.new))
        self.changed.emit()
