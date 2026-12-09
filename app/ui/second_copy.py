"""
41j: M7's copy into the second backup folder (OneDrive, a USB stick, a folder of the network) runs in a background
thread: a folder of the network that is offline can take a minute to answer, and the window must never wait for it.
What the last copy found there is kept for the Settings page, which never looks at that folder itself.
"""
import logging
from datetime import date
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from app import backup
from app.ui.background import Job

logger = logging.getLogger(__name__)


def copy_now(backups: Path, folder: Path) -> tuple[str, str, bool, date | None]:
    """In the background thread (no database, no window): the copy, then what the folder holds."""
    try:
        answer = backup.second_copy(backups, folder)
        reachable = answer != "missing"
        return folder.as_posix(), answer, reachable, backup.last_copy(folder) if reachable else None
    except Exception:
        logger.exception("The second backup copy failed")
        return folder.as_posix(), "failed", False, None


class SecondCopy(QObject):
    """One copy at a time. `found`: for each folder (its posix path), whether it could be reached and the day of its
    newest copy, as the last copy saw them."""

    found_changed = Signal(str)   # that folder's state changed: the Settings page follows

    def __init__(self, backups: Path, parent=None):
        super().__init__(parent)
        self.backups = backups
        self.job: Job | None = None
        self.found: dict[str, tuple[bool, date | None]] = {}
        QApplication.instance().aboutToQuit.connect(self.stop_now)

    def busy(self) -> bool:
        return self.job is not None

    def start(self, folder: Path) -> None:
        if self.job is not None:
            return   # the next search for files tries again
        backups = self.backups
        self.job = Job(lambda _progress: copy_now(backups, folder))
        self.job.done.connect(self._done)
        self.job.start()

    def _done(self, result) -> None:
        self.job.wait()
        self.job = None
        folder, _answer, reachable, last = result
        if self.found.get(folder) != (reachable, last):
            self.found[folder] = (reachable, last)
            self.found_changed.emit(folder)

    def stop_now(self) -> None:
        """The app is closing: wait for the copy (5 seconds at most; one cut halfway leaves only a ".part" file)."""
        if self.job is not None and self.job.isRunning():
            self.job.wait(5000)
