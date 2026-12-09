"""
L1 (the seventh round): is Claude Code ready? Installed, logged in, with your Claude subscription (not a paid API
key), and until when: read for free with `claude auth status --json` (no call to Claude, no token). Never kept or
logged: your e-mail (O26: shown on the AI connection card only, the user's answer) and your organisation, which the
same answer holds. The login itself is yours, in a PowerShell window: `claude auth login --claudeai` opens your
browser; the app never sees it.
"""
import json
import subprocess
from dataclasses import dataclass, field
from datetime import datetime

from app.ai.claude_cli import claude_environment
from app.program import NO_WINDOW

SUBSCRIPTION = "claude.ai"   # Claude Code's "authMethod" when it uses your Claude account


@dataclass
class ClaudeState:
    installed: bool
    logged_in: bool = False
    subscription: bool = False   # your Claude account (else an API key, paid per call)
    plan: str = ""               # "pro", "max"...
    expires: datetime | None = None
    problem: str = ""            # the check itself failed: why, for the log
    # O26: the account's e-mail, for the card's screen only: out of repr() so that no log line can hold it.
    email: str = field(default="", repr=False)


def check(program: list[str] | None, run=subprocess.run, timeout: float = 60) -> ClaudeState:
    """`program`: how Claude Code is started (None: not found on this PC). `run`: the tests give their own. P14: with
    the same environment as the calls, so the login read is the login the calls use."""
    if not program:
        return ClaudeState(False)
    try:
        result = run(program + ["auth", "status", "--json"], capture_output=True, timeout=timeout,
                     creationflags=NO_WINDOW, env=claude_environment())
    except FileNotFoundError:
        return ClaudeState(False)
    except (OSError, subprocess.SubprocessError) as error:
        return ClaudeState(True, problem=str(error)[:200])
    try:
        data = json.loads(result.stdout or b"{}")
    except (ValueError, RecursionError):
        # P15: never its normal output (it holds the e-mail, L1's rule): its error output, else a word of ours.
        message = (result.stderr or b"")[:200]
        message = message.decode(errors="replace") if isinstance(message, bytes) else message
        return ClaudeState(True, problem=message or "its answer was not JSON")
    if not isinstance(data, dict):
        return ClaudeState(True, problem="its answer was not a JSON object")
    expires = None
    try:
        if data.get("loginExpiresAt"):
            expires = datetime.fromisoformat(str(data["loginExpiresAt"])).astimezone().replace(tzinfo=None)
    except (ValueError, OverflowError, OSError):   # a date this PC cannot show
        pass
    return ClaudeState(True, bool(data.get("loggedIn")), data.get("authMethod") == SUBSCRIPTION,
                       str(data.get("subscriptionType") or data.get("planTier") or ""), expires,
                       email=str(data.get("email") or "")[:200])


def _called(program: list[str]) -> str:
    return " ".join("'" + part.replace("'", "''") + "'" for part in program)


def login_command(program: list[str]) -> list[str]:
    """PowerShell, staying open, running Claude Code's own login (it opens your browser)."""
    return ["powershell.exe", "-NoExit", "-Command", f"& {_called(program)} auth login --claudeai"]


def change_command(program: list[str]) -> list[str]:
    """O26, "Change account…": PowerShell, staying open: Claude Code logs out of this account, then its login opens
    your browser, where you log in with the other one (the app never sees it)."""
    called = _called(program)
    return ["powershell.exe", "-NoExit", "-Command", f"& {called} auth logout; & {called} auth login --claudeai"]
