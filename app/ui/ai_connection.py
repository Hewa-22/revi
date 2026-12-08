"""
L1 (the seventh round): the AI connection, for the Settings page's card and the "Claude stopped" card. It reads
Claude Code's state for free (app/ai/connection.py) in the background: when Settings opens (at most once a minute),
on "Check again", and every 10 seconds for 5 minutes after "Log in to Claude" or "Change account…" (the card turns
green by itself once you logged in in the browser). Nothing here sends anything to Claude.
R4: ToolControl does the same for the other AIs of My AIs that have their own tool (ChatGPT's Codex CLI).
"""
import logging
import traceback
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, QProcess, QThread, QTimer, Signal

from app.ai import catalog, codex_cli, connection, gemini_api, keys, ollama
from app.ai.provider import NotAvailable
from app.i18n import t
from app.ui.background import Job
from app.ui.widgets import question

logger = logging.getLogger(__name__)

AGAIN_AFTER = timedelta(minutes=1)   # Settings opened again within this time: the last answer is still good
POLL_MS = 10 * 1000
POLL_FOR = timedelta(minutes=5)


def open_terminal(command: list[str]) -> bool:
    """A window of its own (PowerShell): the tests replace this."""
    started = QProcess.startDetached(command[0], command[1:])
    return started[0] if isinstance(started, tuple) else bool(started)


def cannot_tell(error: Exception) -> connection.ClaudeState:
    """P29: a check that failed in an unexpected way: "cannot tell" on the card. Only the kind of error and where
    (never its words: they could hold the answer's e-mail, L1's rule)."""
    frames = traceback.extract_tb(error.__traceback__)
    where = f" ({Path(frames[-1].filename).name}:{frames[-1].lineno})" if frames else ""
    return connection.ClaudeState(True, problem=f"{type(error).__name__}{where}")


class ConnectionControl(QObject):
    changed = Signal()

    def __init__(self, analysis, parent=None):
        super().__init__(parent)
        self.analysis = analysis
        self.state: connection.ClaudeState | None = None
        self.checked_at: datetime | None = None
        self.thread: Job | None = None
        self.open_terminal = open_terminal     # the tests: their own (never the real PowerShell)
        self.reader = connection.check         # the tests: their own (never the real Claude Code)
        self.ask = self._ask                   # the tests: their own (they answer "Change account?")
        self.poll_until: datetime | None = None
        self.poll = QTimer(self)
        self.poll.setInterval(POLL_MS)
        self.poll.timeout.connect(self._poll)
        # O26: "Change account…" was started: the checks go on until a new login is there (the old account's e-mail,
        # in memory only, tells a new account apart from the old login that was not left yet).
        self.changing = False
        self.left = False
        self.old_email = ""
        QCoreApplication.instance().aboutToQuit.connect(self._end)

    def _end(self) -> None:
        """The app ends: a check that runs finishes first (a thread must not outlive its window)."""
        self.poll.stop()
        if self.thread is not None:
            self.thread.wait(5000)

    @property
    def pretend(self) -> bool:
        """The pretend AI ("fake" in config.json, and the tests): nothing to check."""
        return self.analysis.provider.name == "fake"

    def program(self) -> list[str] | None:
        try:
            return self.analysis.choice.provider("claude").program()   # R4: Claude's, whatever AI the analysis uses
        except NotAvailable:
            return None

    def busy(self) -> bool:
        return self.thread is not None

    def check(self, force: bool = False) -> None:
        """Read the state again (in the background), unless it was read a moment ago (R4: or Claude is not in My
        AIs)."""
        if self.pretend or self.thread is not None or "claude" not in self.analysis.choice.listed():
            return
        if not force and self.checked_at is not None and datetime.now() - self.checked_at < AGAIN_AFTER:
            return
        reader, program = self.reader, self.program()
        # P29: never a check that dies: the card would say "Checking…" for ever.
        self.thread = Job(lambda _progress: reader(program), failed=cannot_tell, parent=self)
        self.thread.done.connect(self._found)
        self.thread.finished.connect(self.thread.deleteLater)
        self.thread.start()
        self.changed.emit()   # "Checking…"

    def _found(self, state: connection.ClaudeState) -> None:
        self.thread = None
        self.state, self.checked_at = state, datetime.now()
        if state.problem:
            logger.info("Claude Code's state could not be read: %s", state.problem)
        ready = state.logged_in and state.subscription
        if self.changing:
            # O26: done once Claude Code was seen logged out, or another account is there.
            self.left = self.left or (state.installed and not state.problem and not state.logged_in)
            if ready and (self.left or state.email != self.old_email):
                self.changing = False
                logger.info("Claude account changed")
                self.poll.stop()
                self.analysis.account_changed(state)   # what waited for the old account's limit goes on at once
        elif ready:
            self.poll.stop()
        self.analysis.login_checked(state)   # P14: the analysis knows it too (a stop for the login may go on)
        self.changed.emit()

    def log_in(self) -> bool:
        """"Log in to Claude": PowerShell runs Claude Code's login (your browser opens); then this checks every
        10 seconds for a while, so the card follows by itself."""
        program = self.program()
        if program is None:
            self.check(force=True)
            return False
        started = self.open_terminal(connection.login_command(program))
        logger.info("Claude login window %s", "opened" if started else "could not be opened")
        if started:
            self._poll_for_a_while()
        return started

    def change_account(self) -> bool:
        """O26, "Change account…" (the card's login line, the "Claude stopped" card of a used-up limit): asks first
        ("Cancel" is the default); then PowerShell logs Claude Code out of this account and its login opens your
        browser, for the other one. The card checks every 10 seconds until the new login is there."""
        program = self.program()
        if program is None:
            self.check(force=True)
            return False
        if not self.ask():
            return False
        started = self.open_terminal(connection.change_command(program))
        logger.info("Claude account change %s", "started" if started else "could not be started")
        if started:
            self.changing, self.left = True, False
            self.old_email = self.state.email if self.state is not None else ""
            self._poll_for_a_while()
        return started

    def _ask(self) -> bool:
        return question(self.parent(), t("conn_change_title"), t("conn_change_text"), t("conn_change_details"),
                        [("change", t("conn_change_yes"), True), ("cancel", t("cancel"), False)], safe="cancel",
                        icon="log-out") == "change"

    def _poll_for_a_while(self) -> None:
        self.poll_until = datetime.now() + POLL_FOR
        self.poll.start()
        self.changed.emit()

    def _poll(self) -> None:
        if self.poll_until is None or datetime.now() > self.poll_until:
            self.poll.stop()
            self.changing = False
            self.changed.emit()
            return
        self.check(force=True)


class ToolControl(QObject):
    """R4: the state of each other AI's own tool (installed, logged in with your account, not an API key), read for
    free in the background like Claude Code's; "Log in to ChatGPT…" and "Change account…" open PowerShell."""

    changed = Signal()
    # (name, its state reader, its login command, its "change account" command): a new AI with its own tool goes here.
    # R4b: an AI with a key has only its reader (a free check of the key saved).
    TOOLS = {"chatgpt": (codex_cli.login_state, codex_cli.login_command, codex_cli.change_command),
             "gemini": (lambda _program: gemini_api.key_state(keys.load("gemini")), None, None),
             "ollama": (lambda address: ollama.state(address or ollama.ADDRESS), None, None)}   # R4c: this PC

    def __init__(self, analysis, parent=None):
        super().__init__(parent)
        self.analysis = analysis
        self.states: dict[str, connection.ClaudeState] = {}
        self.checked_at: dict[str, datetime] = {}
        self.threads: dict[str, Job] = {}
        self.readers = {name: tool[0] for name, tool in self.TOOLS.items()}   # the tests: their own
        self.open_terminal = open_terminal
        self.ask = self._ask
        self.poll_until: dict[str, datetime] = {}
        self.poll = QTimer(self)
        self.poll.setInterval(POLL_MS)
        self.poll.timeout.connect(self._poll)
        QCoreApplication.instance().aboutToQuit.connect(self._end)

    def _end(self) -> None:
        self.poll.stop()
        for thread in list(self.threads.values()):
            thread.wait(5000)

    def running_threads(self) -> list[QThread]:
        return list(self.threads.values())

    def program(self, name: str) -> list[str] | None:
        provider = self.analysis.choice.provider(name)
        if name == "ollama":
            return getattr(provider, "address", None)   # R4c: what its check reads is Ollama's address
        if not hasattr(provider, "program"):
            return None   # R4b: an AI with a key has no program
        try:
            return provider.program()
        except NotAvailable:
            return None

    def busy(self, name: str) -> bool:
        return name in self.threads

    def polling(self, name: str) -> bool:
        return name in self.poll_until

    def check(self, name: str, force: bool = False) -> None:
        if name not in self.TOOLS or name in self.threads or self.analysis.provider.name == "fake":
            return
        checked = self.checked_at.get(name)
        if not force and checked is not None and datetime.now() - checked < AGAIN_AFTER:
            return
        reader, program = self.readers[name], self.program(name)
        # Its answer says which AI it was: (the AI's name, its state).
        thread = self.threads[name] = Job(lambda _progress: (name, reader(program)),
                                          failed=lambda error: (name, cannot_tell(error)), parent=self)
        thread.done.connect(self._found)
        thread.finished.connect(thread.deleteLater)
        thread.start()
        self.changed.emit()

    def _found(self, found: tuple[str, connection.ClaudeState]) -> None:
        name, state = found
        self.threads.pop(name, None)
        self.states[name], self.checked_at[name] = state, datetime.now()
        if state.problem:
            logger.info("%s's own tool could not be read: %s", catalog.label_of(name), state.problem)
        if state.logged_in and state.subscription:
            self.poll_until.pop(name, None)
            if not self.poll_until:
                self.poll.stop()
        self.analysis.tool_login_checked(name, state)
        self.changed.emit()

    def log_in(self, name: str, *_arguments) -> bool:
        """"Log in to ChatGPT…": PowerShell runs the tool's own login (your browser opens); then this checks every
        10 seconds for a while, so the card follows by itself."""
        program = self.program(name)
        if program is None or name not in self.TOOLS or self.TOOLS[name][1] is None:
            self.check(name, force=True)
            return False   # nothing to log in to (a key, a model on this PC): the card checks again
        started = self.open_terminal(self.TOOLS[name][1](program))
        logger.info("%s login window %s", catalog.label_of(name), "opened" if started else "could not be opened")
        if started:
            self._poll_for_a_while(name)
        return started

    def change_account(self, name: str, *_arguments) -> bool:
        """"Change account…": asks first ("Cancel" is the default), then the tool logs out and its login opens."""
        program = self.program(name)
        if program is None or name not in self.TOOLS or self.TOOLS[name][2] is None or not self.ask(name):
            return False
        started = self.open_terminal(self.TOOLS[name][2](program))
        if started:
            self._poll_for_a_while(name)
        return started

    def _ask(self, name: str) -> bool:
        ai = catalog.label_of(name)
        return question(self.parent(), t("tool_change_title", ai=ai), t("tool_change_text", ai=ai),
                        t("conn_change_details"), [("change", t("conn_change_yes"), True),
                                                   ("cancel", t("cancel"), False)], safe="cancel",
                        icon="log-out") == "change"

    def _poll_for_a_while(self, name: str) -> None:
        self.poll_until[name] = datetime.now() + POLL_FOR
        self.poll.start()
        self.changed.emit()

    def _poll(self) -> None:
        now = datetime.now()
        for name, until in list(self.poll_until.items()):
            if now > until:
                del self.poll_until[name]
            else:
                self.check(name, force=True)
        if not self.poll_until:
            self.poll.stop()
            self.changed.emit()
