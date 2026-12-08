"""
The focus timer (Stage 9): a block of study on one section, then a break that starts by itself, with the lengths of
the plan's blocks in Settings (P35; 50 minutes, a 10-minute break, 30 after every 2 blocks by default). When a block
or a break ends, a Windows notification (with its sound) tells you; the next block starts only when you click. Pause
stops the clock; every minute counts, also when you stop early. The time is saved on the section. P35: a gap of
more than GAP_SECONDS in a block (the PC slept, the lid closed) is a pause, and a block saves at most its length.
The small window stays above the other windows (also above your browser or the reader); you can
move it. Closing it stops the timer.
"""
import sqlite3
import time
from dataclasses import dataclass

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from app import planner, progress_store
from app.i18n import t
from app.ui.theme import theme
from app.ui.two_panes import FlowLayout
from app.ui.widgets import (ElidedLabel, integrate_title_bar, primary_button, progress_bar, push_button, restyle,
                            subject_dot)

BLOCK_SECONDS = 50 * 60
SHORT_BREAK_SECONDS = 10 * 60
LONG_BREAK_SECONDS = 30 * 60
BLOCKS_BEFORE_LONG_BREAK = 2
MINIMUM_SECONDS = 60  # less than a minute is not saved (a click by mistake)
# P35: the clock ticks twice a second; a longer gap in a block means the PC slept (or stood still): a pause.
GAP_SECONDS = 30


@dataclass
class Lengths:
    """A block's and the breaks' lengths, in seconds, and after how many blocks the long break comes."""

    block: int = BLOCK_SECONDS
    pause: int = SHORT_BREAK_SECONDS
    long_pause: int = LONG_BREAK_SECONDS
    every: int = BLOCKS_BEFORE_LONG_BREAK


def lengths_of(config: dict | None) -> Lengths:
    """P35: the lengths of the plan's blocks (Settings, "Study plan"), so the timer and the plan agree."""
    settings = planner.make_settings(config)
    return Lengths(settings.block * 60, settings.pause * 60, settings.long_pause * 60,
                   max(1, settings.blocks_before_long_pause))


def timer_tip(lengths: Lengths | None = None) -> str:
    """P44: the timer's button says its own lengths (P35: those of Settings)."""
    lengths = lengths or Lengths()
    return t("focus_timer_tip", block=lengths.block // 60, pause=lengths.pause // 60)


class FocusTimer(QObject):
    """The timer itself, without a window. `clock` gives seconds (the tests give a pretend one); `settings` gives the
    lengths, read when a block starts."""

    changed = Signal()          # the time or the phase changed: the window shows it
    notify = Signal(str, str)   # (title, text): a Windows notification
    logged = Signal()           # study time (or "studied") was saved: the pages refresh
    studied = Signal(int)       # "Mark as studied" in the timer window: the section's id (D1)

    def __init__(self, conn: sqlite3.Connection, clock=time.monotonic, parent=None, settings=None):
        super().__init__(parent)
        self.conn = conn
        self.clock = clock
        self.settings = settings or Lengths
        self.lengths = self.settings()
        self.phase = "idle"        # idle, focus, break, waiting (the break is over)
        self.paused = False
        self.slept = False         # P35: paused by a gap (the PC slept), not by you
        self.blocks_done = 0
        self.section_id = 0
        self.title = ""
        self.subject = ""
        self.color = 0
        self.saved_seconds = 0     # what the last stop saved
        self._spent = 0.0          # seconds of this phase before the last pause
        self._since = None         # when the clock last started, or None (paused)
        self._last_tick = None     # P35: when the clock was last seen running
        self.ticker = QTimer(self)
        self.ticker.setInterval(500)
        self.ticker.timeout.connect(self.tick)

    # ----- what it shows -----

    def length(self) -> int:
        """How long this phase lasts."""
        if self.phase == "focus":
            return self.lengths.block
        long_break = self.blocks_done and self.blocks_done % self.lengths.every == 0
        return self.lengths.long_pause if long_break else self.lengths.pause

    def elapsed(self) -> float:
        return self._spent + (self.clock() - self._since if self._since is not None else 0.0)

    def remaining(self) -> int:
        return max(0, round(self.length() - self.elapsed()))

    # ----- your clicks -----

    def start(self, section_id: int, title: str, subject: str, color: int) -> None:
        """A new timer on a section. One running on another section stops first (its time is saved)."""
        self.stop()
        self.section_id, self.title, self.subject, self.color = section_id, title, subject, color
        self.blocks_done = 0
        self.saved_seconds = 0
        self.lengths = self.settings()
        self._begin("focus")

    def pause(self) -> None:
        if self._caught_gap():
            return
        if self.phase in ("focus", "break") and not self.paused:
            self._spent = self.elapsed()
            self._since = None
            self.paused = True
            self.changed.emit()

    def resume(self) -> None:
        if self.paused:
            self._since = self._last_tick = self.clock()
            self.paused = self.slept = False
            self.changed.emit()

    def stop(self) -> None:
        """Stop: the time studied in this block is saved (every minute counts, at most the block's length)."""
        if self.phase == "idle":
            return
        self._caught_gap()
        if self.phase == "focus":
            self.saved_seconds = self._save(min(self.elapsed(), self.length()))
        self.phase = "idle"
        self.paused = self.slept = False
        self._since = None
        self.ticker.stop()
        self.changed.emit()

    def next_block(self) -> None:
        """"Start next block" (also during the break: it ends it)."""
        if self.phase in ("break", "waiting", "idle") and self.section_id:
            self.lengths = self.settings()
            self._begin("focus")

    def mark_studied(self) -> None:
        if self.section_id:
            progress_store.mark_studied(self.conn, self.section_id, True)
            self.logged.emit()
            self.studied.emit(self.section_id)

    # ----- the clock -----

    def tick(self) -> None:
        """Twice a second: the window shows the time; at the end of a phase, the next one."""
        if self.phase not in ("focus", "break") or self.paused or self._caught_gap():
            return
        self._last_tick = self.clock()
        if self.elapsed() < self.length():
            self.changed.emit()
            return
        if self.phase == "focus":
            self._save(self.length())
            self.blocks_done += 1
            self._begin("break")
            self.notify.emit(t("timer_block_done_title"), t("timer_block_done_text", minutes=self.length() // 60))
        else:
            self.phase = "waiting"
            self._since = None
            self.ticker.stop()
            self.notify.emit(t("timer_break_done_title"), t("timer_break_done_text", section=self.title))
            self.changed.emit()

    def _caught_gap(self) -> bool:
        """P35: a block whose clock was not seen for more than GAP_SECONDS (the PC slept): the time until it was last
        seen counts, the gap does not, and the block is paused. A break goes on (a sleep is a rest too)."""
        if self.phase != "focus" or self.paused or self._since is None or self._last_tick is None:
            return False
        if self.clock() - self._last_tick <= GAP_SECONDS:
            return False
        self._spent += max(0.0, self._last_tick - self._since)
        self._since = None
        self.paused = self.slept = True
        self.changed.emit()
        return True

    def _begin(self, phase: str) -> None:
        self.phase = phase
        self.paused = self.slept = False
        self._spent = 0.0
        self._since = self._last_tick = self.clock()
        self.ticker.start()
        self.changed.emit()

    def _save(self, seconds: float) -> int:
        """Save the study time on the section (from one minute on)."""
        seconds = int(seconds)
        if seconds < MINIMUM_SECONDS or not self.section_id:
            return 0
        progress_store.add_time(self.conn, self.section_id, seconds, "timer")
        self.logged.emit()
        return seconds


class TimerWindow(QWidget):
    """The small timer window, above the other windows."""

    def __init__(self, timer: FocusTimer, parent=None):
        super().__init__(parent, Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)
        self.timer = timer
        self.setWindowTitle(t("timer_title"))
        self.setObjectName("timer_window")
        self.setMinimumWidth(theme.size("timer-width"))
        self.dot = QLabel()
        self.subject_label = ElidedLabel()
        self.subject_label.setProperty("role", "small")
        self.title_label = ElidedLabel()
        self.title_label.setProperty("role", "strong")
        self.phase_label = QLabel()
        self.phase_label.setProperty("role", "muted")
        self.time_label = QLabel()
        self.time_label.setProperty("role", "number")
        self.bar = progress_bar(0)
        self.pause_button = push_button()
        self.pause_button.clicked.connect(self._pause_or_resume)
        self.stop_button = push_button(t("timer_stop"))
        self.stop_button.clicked.connect(timer.stop)
        self.next_button = primary_button(t("timer_next"), default=False)
        self.next_button.clicked.connect(timer.next_block)
        self.studied_button = push_button(t("mark_studied"))
        self.studied_button.clicked.connect(self._mark_studied)
        for button in (self.pause_button, self.stop_button, self.studied_button):
            button.setAutoDefault(False)

        top = QHBoxLayout()
        top.setSpacing(theme.size("space-sm"))
        top.addWidget(self.dot)
        top.addWidget(self.subject_label, stretch=1)
        # The buttons go on to a second line when they do not fit (in a break: "Start next block"
        # and "Mark as studied" were cut off).
        buttons = FlowLayout(spacing=theme.size("space-sm"))
        for button in (self.pause_button, self.stop_button, self.next_button, self.studied_button):
            buttons.addWidget(button)
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.size("space-xs"))
        space = theme.size("space-lg")
        layout.setContentsMargins(space, space, space, space)
        layout.addLayout(top)
        layout.addWidget(self.title_label)
        layout.addWidget(self.phase_label)
        layout.addWidget(self.time_label)
        layout.addWidget(self.bar)
        layout.addSpacing(theme.size("space-sm"))
        layout.addLayout(buttons)
        timer.changed.connect(self.show_state)
        self._placed = False
        self._buttons_for = None  # the phase the buttons were sized for
        self._look_shown = None   # C2e: (the subject's colour, the look, the screen's scale) the dot was drawn for
        integrate_title_bar(self)   # P35: like every window of the app

    def show_state(self) -> None:
        """Show the timer's phase, time and buttons."""
        timer = self.timer
        # C2e: the dot drawn and the bar restyled when the subject or the look changes, not at every tick.
        look = (timer.color, theme.current().mode, self.devicePixelRatioF())
        if look != self._look_shown:
            self._look_shown = look
            size = theme.size("chip-dot") + theme.size("space-xs")
            self.dot.setPixmap(subject_dot(timer.color).pixmap(QSize(size, size), self.devicePixelRatioF()))
            restyle(self.bar, "subject", str(timer.color % 10))
        self.subject_label.set_full_text(timer.subject)
        self.title_label.set_full_text(timer.title)
        paused = t("timer_slept") if timer.slept else t("timer_paused")
        if timer.phase == "focus":
            phase = paused if timer.paused else t("timer_focus", number=timer.blocks_done + 1)
        elif timer.phase == "break":
            phase = paused if timer.paused else t("timer_break", minutes=timer.length() // 60)
        elif timer.phase == "waiting":
            phase = t("timer_waiting")
        else:
            phase = (t("timer_stopped", time=t("time_minutes", minutes=timer.saved_seconds // 60))
                     if timer.saved_seconds else "")
        self.phase_label.setText(phase)
        running = timer.phase in ("focus", "break")
        seconds = timer.remaining() if running else 0
        self.time_label.setText(f"{seconds // 60:02d}:{seconds % 60:02d}")
        self.bar.setValue(round(100 * timer.elapsed() / timer.length()) if running and timer.length() else 0)
        self.pause_button.setText(t("timer_resume") if timer.paused else t("timer_pause"))
        # Pause and Stop while you study; after a block, the next one and "Mark as studied".
        self.pause_button.setVisible(timer.phase == "focus")
        self.stop_button.setVisible(timer.phase == "focus")
        self.next_button.setText(t("timer_again") if timer.phase == "idle" else t("timer_next"))
        self.next_button.setVisible(timer.phase in ("break", "waiting", "idle"))
        self.studied_button.setVisible(timer.phase in ("break", "waiting", "idle"))
        if self._buttons_for != (timer.phase, timer.paused):
            self._buttons_for = (timer.phase, timer.paused)
            self._fit()

    def _fit(self) -> None:
        """The window's height follows its buttons (one or two lines), and it stays on the screen."""
        self.adjustSize()
        if not self.isVisible():
            return
        screen = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        frame = self.frameGeometry()
        if frame.bottom() > screen.bottom():
            self.move(self.x(), self.y() - (frame.bottom() - screen.bottom()))

    def open(self) -> None:
        """Show it (the first time at the bottom right of the screen)."""
        self.show_state()
        self.studied_button.setEnabled(True)
        self.studied_button.setText(t("mark_studied"))
        self.show()
        if not self._placed:
            self.adjustSize()
            screen = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry()
            margin = theme.size("space-xl")
            self.move(screen.right() - self.width() - margin, screen.bottom() - self.height() - margin)
            self._placed = True
        self.raise_()

    def _pause_or_resume(self) -> None:
        if self.timer.paused:
            self.timer.resume()
        else:
            self.timer.pause()

    def _mark_studied(self) -> None:
        self.timer.mark_studied()
        self.studied_button.setText(t("studied_undo"))
        self.studied_button.setEnabled(False)

    def closeEvent(self, event) -> None:
        # Closing the window stops the timer (its time is saved).
        self.timer.stop()
        super().closeEvent(event)
