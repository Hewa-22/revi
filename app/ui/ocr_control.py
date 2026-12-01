"""
Runs Windows text recognition (OCR) on new scans and photos, one file at a time, in the
background (free, on this PC, no AI: nothing is asked). Each file is read by the small separate
program in app/ocr.py; the result is kept by fingerprint (app/ocr_store.py). The file is then
measured again: with its text it is offered for analysis like any other file.
"""
import json
import logging
import sqlite3
import subprocess
from functools import partial
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from app import analysis_store, ocr_store, program, study_store
from app.i18n import t
from app.ocr import OcrResult
from app.ui.background import Job

logger = logging.getLogger(__name__)

# A file that takes longer than this is given up (about 2,000 pages).
TIMEOUT_SECONDS = 15 * 60


class HelperRunner:
    """Starts the small OCR program for one file and reads its JSON answer. Can be stopped."""

    def __init__(self):
        self._process: subprocess.Popen | None = None
        self._cancelled = False

    def __call__(self, path: Path) -> dict:
        # The same Python as the app (also pythonw.exe, which has no window; V4: an installed copy's Revi.exe --ocr).
        command, folder = program.helper_command(program.OCR, str(path))
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   cwd=folder, creationflags=program.NO_WINDOW)
        self._process = process
        try:
            stdout, stderr = process.communicate(timeout=TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            # P32: not the file's own problem (a sleep may do it): read again at the next start.
            return {"status": "later", "note": f"no answer after {TIMEOUT_SECONDS // 60} minutes"}
        finally:
            self._process = None
        if self._cancelled:
            # Stopped because the app closes: not the file's fault, nothing is saved.
            return {"status": "cancelled"}
        # The answer is the last line (a library may print a warning before it).
        lines = stdout.decode("utf-8", errors="replace").strip().splitlines()
        if not lines:
            message = stderr.decode("utf-8", errors="replace").strip()[-300:] or f"exit code {process.returncode}"
            raise RuntimeError(f"the OCR program gave no answer: {message}")
        return json.loads(lines[-1])

    def cancel(self) -> None:
        self._cancelled = True
        process = self._process
        if process is not None and process.poll() is None:
            process.kill()


def _not_read(sha256: str, path: Path, error: Exception) -> tuple[str, dict]:
    """A reading that failed (the Job's `failed`). P32: the small program failed, not the file: read again at the
    next start."""
    logger.exception("OCR of %s failed", path.name)
    return sha256, {"status": "later", "note": f"{type(error).__name__}: {error}"[:200]}


class OcrController(QObject):
    """The OCR queue. The main window shows its state ("Reading text…")."""

    changed = Signal()   # a file was read, or reading started: the window refreshes
    finished = Signal()  # nothing left to read: the analysis may now ask about the new texts

    def __init__(self, conn: sqlite3.Connection, etudes: Path, parent=None, runner=None):
        """`runner(path) -> answer dict`: only the tests change it (no Windows OCR needed)."""
        super().__init__(parent)
        self.conn = conn
        self.etudes = etudes
        self.runner = runner or HelperRunner()
        self.thread: Job | None = None
        # The files being read now: file id -> name.
        self.reading: dict[int, str] = {}
        # Why Windows OCR cannot be used: then nothing is read until the app starts again.
        self.unavailable = ""
        # P32: the contents (fingerprints) not read now for a reason that is not the file's own: read again at the
        # next start (not in a loop now).
        self.later: set[str] = set()
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)

    def waiting(self) -> list[sqlite3.Row]:
        """The scans and photos to read. New files are measured first: that is how scans are found."""
        rows = analysis_store.file_rows(self.conn)
        analysis_store.measure(self.conn, self.etudes, [row for row in rows if row["text_hash"] != row["sha256"]])
        return self._to_read()

    def _to_read(self) -> list[sqlite3.Row]:
        return [row for row in ocr_store.waiting(self.conn) if row["sha256"] not in self.later]

    def start(self) -> None:
        """Read the next scan, if there is one. Called after each search for files."""
        if self.thread is not None or self.unavailable:
            return
        waiting = self.waiting()
        if not waiting:
            return
        row = waiting[0]
        # Every file with this content is read at once (a copy is not read twice).
        self.reading = {other["id"]: study_store.name_of(other) for other in waiting
                        if other["sha256"] == row["sha256"]}
        sha256, path, runner = row["sha256"], self.etudes / row["rel_path"], self.runner
        # ONE file read in the background; its answer: (the fingerprint, the answer dict).
        self.thread = Job(lambda _progress: (sha256, runner(path)), failed=partial(_not_read, sha256, path))
        # Connected to a METHOD of this object (not a lambda): Qt then runs it in the window's
        # thread, the only one allowed to use the database.
        self.thread.done.connect(self._file_read)
        self.thread.start()
        self.changed.emit()

    def _file_read(self, read: tuple[str, dict]) -> None:
        sha256, answer = read
        self.thread.wait()
        self.thread = None
        self.reading = {}
        result = OcrResult(str(answer.get("status") or "failed"), str(answer.get("text") or ""),
                           int(answer.get("pages") or 0), str(answer.get("language") or ""),
                           str(answer.get("note") or ""))
        if result.status == "cancelled":
            return  # the app is closing
        if result.status == "unavailable":
            # Not the file's fault: nothing is saved, and the files wait.
            self.unavailable = result.note or "unavailable"
            logger.warning("Windows OCR cannot be used: %s", self.unavailable)
        elif result.status == "later":
            self.later.add(sha256)
            logger.info("OCR of %s: not read now (%s), read again at the next start", sha256[:12], result.note)
        else:
            if result.status != "ok":
                logger.info("OCR of %s: %s %s", sha256[:12], result.status, result.note)
            ocr_store.save(self.conn, sha256, result)
            # Its files are measured again now, with the text (or as "needs page images").
            analysis_store.measure(self.conn, self.etudes,
                                   [row for row in analysis_store.file_rows(self.conn) if row["sha256"] == sha256])
        self.changed.emit()
        self.start()
        if self.thread is None:
            self.finished.emit()

    def is_busy(self) -> bool:
        return self.thread is not None

    def status_text(self) -> str:
        """One line for the Files page ("" when there is nothing to say)."""
        if self.unavailable:
            return t("ocr_unavailable", reason=self.unavailable)
        if not self.reading:
            return ""
        text = t("ocr_status", name=next(iter(self.reading.values())))
        others = len(self._to_read()) - len(self.reading)
        return text + " " + t("ocr_status_more", count=others) if others > 0 else text

    def shutdown(self) -> None:
        """The app is closing: stop the small program. Its file is read again at the next start."""
        if self.thread is not None and self.thread.isRunning():
            if isinstance(self.runner, HelperRunner):
                self.runner.cancel()
            self.thread.wait(5000)
