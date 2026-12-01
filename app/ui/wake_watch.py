"""
Q10 (round 2): the automatic website check waits WAIT_MINUTES after the PC wakes, and after a start by Windows (the
user's answers): the network may not be back yet. On 2026-11-28, 2 s after the PC woke, both sites' first requests
failed ("unreachable") and were tried again only an hour later. The Cyberlearn calendar's automatic reading waits too,
and so does a copy that K20 started again after a sleep (the same reason). "Check the public websites now" and a
subject's "Check for updates" never wait.
The PC slept when this watch's clock jumped: it ticks every TICK_MS, and a gap of more than SLEEP_GAP_SECONDS between
two ticks is a sleep (as the focus timer's P35); it also works while only the tray icon runs. main.py starts it; the
tests give it a pretend clock and call notice().
"""
import logging
from datetime import datetime, timedelta

from PySide6.QtCore import QObject, QTimer, Signal

logger = logging.getLogger(__name__)

WAIT_MINUTES = 8
TICK_MS = 30 * 1000
SLEEP_GAP_SECONDS = 120


class WakeWatch(QObject):
    """Whether the automatic checks of the internet wait now (`waiting()`); `waited` when a wait is over."""

    waited = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.clock = datetime.now   # the tests give a pretend one
        self.last = self.clock()    # the last moment the watch was seen ticking
        self.until: datetime | None = None
        self.started = False        # never started (the tests' windows): no gap is a sleep
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.notice)
        self.end = QTimer(self)
        self.end.setSingleShot(True)
        self.end.timeout.connect(self._over)

    def start(self, why: str = "") -> None:
        """`why`: the app was just started by Windows, or again after a sleep: the network may not be there yet
        either, so it waits from now."""
        self.last = self.clock()
        self.started = True
        if why:
            self._wait(why)
        self.timer.start(TICK_MS)

    def notice(self) -> None:
        """A tick, or a check that asks: a long gap since the last one means the PC slept."""
        if not self.started:
            return
        now = self.clock()
        gap = (now - self.last).total_seconds()
        self.last = now
        if gap > SLEEP_GAP_SECONDS:
            self._wait(f"the PC woke ({round(gap / 60)} min without a tick)")

    def waiting(self) -> bool:
        self.notice()
        return self.until is not None and self.clock() < self.until

    def _wait(self, why: str) -> None:
        self.until = self.clock() + timedelta(minutes=WAIT_MINUTES)
        logger.info("Automatic website check: %s, it waits until %s", why, self.until.strftime("%H:%M"))
        self.end.start((WAIT_MINUTES * 60 + 1) * 1000)

    def _over(self) -> None:
        if not self.waiting():
            self.waited.emit()
