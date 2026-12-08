"""
C3c: one piece of work in a background thread, for every controller that needs one (Cyberlearn, the websites, a
file of another site, the calendar, Windows OCR, the AIs' own tools). The work never uses the database or a window:
its result comes back through `done`, connected to a method of a Qt object (never a lambda), so Qt runs that method
in the window's thread.
"""
import threading

from PySide6.QtCore import QThread, Signal


class Job(QThread):
    """Runs `work(progress)` and gives back what it returned with `done`. An error it raises gives `failed(error)`'s
    answer instead (without `failed`, the error itself): a background thread never dies silently. `progress(count,
    text)` is the work's to call on its way; `cancel_event` is set to ask it to stop (its own, unless given)."""

    progress = Signal(int, str)
    done = Signal(object)

    def __init__(self, work, failed=None, parent=None, cancel_event: threading.Event | None = None):
        super().__init__(parent)
        self.work = work
        self.failed = failed
        self.cancel_event = cancel_event if cancel_event is not None else threading.Event()

    def run(self) -> None:
        try:
            result = self.work(self.progress.emit)
        except Exception as error:
            result = error if self.failed is None else self.failed(error)
        self.done.emit(result)

    def cancel(self) -> None:
        self.cancel_event.set()
