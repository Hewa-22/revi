"""
The Claude provider: runs Claude Code ("claude -p") on your subscription, never with an API key.

The command (tested on 2026-11-07 with Claude Code 2.1.319):
    claude -p --model sonnet --effort low --output-format json --json-schema <schema>
           --tools "" --system-prompt <rules> --safe-mode --no-session-persistence
  - The course text goes in through stdin, because Windows limits a command to about 32,000 characters.
  - The answer is in the "structured_output" field of the JSON that claude prints.
  - One call costs about 3,900 tokens of instructions + schema, plus the text and the answer.

Safety and saving tokens:
  - it runs in the empty folder data/claude_cwd, without ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN,
    so it always uses your subscription
  - --tools "": Claude cannot run commands or touch files
  - --safe-mode: your CLAUDE.md, connectors, skills and hooks are not loaded
  - --model and --effort: R3 (the user's choice), three groups of requests, each with its model and its effort: the
    analysis (with the titles and "what to do": low), the study help (high) and the old exams (an old exam's
    analysis and a similar exam: max)
  - --bare is not used: it only works with an API key
The image fallback (Stage 7, a scan Windows OCR could not read) only adds reading pictures:
  --tools Read --restricted, in the temporary folder of page images. --restricted keeps the
  file tools inside the working folder, so Claude can read those pictures and nothing else.
"""
import json
import shutil
import re
import threading
from datetime import datetime, timedelta
from pathlib import Path

from app.ai.provider import GROUPS, BadAnswer, CliProvider, NotAvailable, Reply, environment_without

# P14: with one of these set, claude would use something else than your subscription: an API key or token, another
# server (ANTHROPIC_BASE_URL...), or a cloud's account (CLAUDE_CODE_USE_BEDROCK, _VERTEX...). Names that start so.
MOVED_AWAY = ("ANTHROPIC_", "CLAUDE_CODE_USE_", "AWS_BEARER_TOKEN_BEDROCK")


def claude_environment() -> dict[str, str]:
    """This PC's environment without the variables that would move Claude Code away from your subscription."""
    return environment_without(MOVED_AWAY)


def find_claude(which=shutil.which, home: Path | None = None) -> list[str]:
    """Where claude.exe is: on PATH, else where Claude Code's Windows installer puts it. P14: never a script (an npm
    install gives claude.cmd, which runs through cmd.exe: the long instructions would be cut or changed)."""
    usual = (home or Path.home()) / ".local" / "bin" / "claude.exe"
    found = which("claude.exe") or (str(usual) if usual.exists() else "")
    if found:
        return [found]
    script = which("claude")
    if script:
        raise NotAvailable("script", f"only {Path(script).name} was found: the app runs claude.exe")
    raise NotAvailable("not_installed")

# Words in claude's error messages that mean "not available now" (and not "bad answer").
# R3: the chosen model (or effort) cannot be used: not in your plan ("Claude Opus is not available with the Claude Pro
# plan... run /logout and /login": read before LOGIN_WORDS), unknown ("There's an issue with the selected model... It
# may not exist"), or an effort this Claude Code refuses ("option '--effort <level>' argument ... is invalid").
MODEL_PROBLEM = re.compile(
    r"\b(?:model|opus|sonnet|haiku|fable)\b.{0,40}?\b(?:not available|not included|not supported|may not exist|"
    r"do(?:es)? not have access)|not available (?:with|on|in|for) (?:the |your )?(?:claude|plan|subscription)|"
    r"selected model|not_found_error|model_not_found|invalid model|unknown model|--effort|"
    r"\beffort\b.{0,40}?\b(?:not supported|invalid|unknown)", re.IGNORECASE)
LIMIT_WORDS =("usage limit", "hit your limit", "limit reached", "rate limit", "out of extra usage",
               "-hour limit", "weekly limit")   # H5: "You've hit your 5-hour limit · resets 6:30pm"
LOGIN_WORDS = ("login", "log in", "api key", "authenticat", "unauthorized", "oauth")
OFFLINE_WORDS = ("connection", "network", "econn", "enotfound", "timed out", "overloaded", "fetch failed", "unavailable")

# When the limit comes back, in claude's message (H5): "You've hit your 5-hour limit · resets 6:30pm
# (Europe/Zurich)" (seen on this PC, 2026-11-18), "resets 5pm", "resets 17:00", "resets Mon 9am",
# "resets Nov 24, 9am"; older versions end with a Unix time: "Claude AI usage limit reached|1763481600".
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
RESET_WORDS = re.compile(
    r"resets\s+(?:on\s+|at\s+)?"
    r"(?:(?P<weekday>mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+)?"
    r"(?:(?P<month>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?,?\s+)?"
    r"(?:at\s+)?(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<half>am|pm)?",
    re.IGNORECASE)
RESET_STAMP = re.compile(r"\|(?P<stamp>\d{10})\b")

# R3: every model and every effort Claude Code names (`claude --help`): its aliases, each the newest model of its
# family, and its efforts from the least thinking to the most.
MODELS = ("haiku", "sonnet", "opus", "fable")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
# Q2, R3: about how many tokens Claude thinks in one call at each effort, for the estimate before asking. A guess,
# not measured: the log keeps the real tokens of each call. At low the answer's measured share already holds it.
THINKING_TOKENS = {"low": 0, "medium": 2_000, "high": 6_000, "xhigh": 12_000, "max": 24_000}
HEAVY_EFFORTS = ("xhigh", "max")   # Claude may think for many minutes: its answer is awaited twice as long
# R3: each purpose of a call (provider.py) has its model and its effort, in config.json's "claude" group.
SETTINGS = tuple(name for pair in GROUPS.values() for name in pair)


class ClaudeCliProvider(CliProvider):
    name = "claude"
    label = "Claude"
    max_chars_per_call = 150_000
    supports_images = True    # for the image fallback, used from Stage 7
    tokens_per_call = 4_000   # measured: about 3,900
    answer_share = 0.10
    thinking = THINKING_TOKENS
    heavy_efforts = HEAVY_EFFORTS
    moved_away = MOVED_AWAY

    def __init__(self, settings: dict | None, work_dir: Path, command: list[str] | None = None,
                 timeout_seconds: float = 600):
        """`settings`: the "claude" group of config.json. `command`: only the tests change it."""
        super().__init__(work_dir, command)
        self.follow(settings)
        self.timeout_seconds = timeout_seconds

    def follow(self, settings: dict | None) -> None:
        """Each group's model and effort, as Settings has them now (R4: also after a change)."""
        settings = settings or {}
        self.model = str(settings.get("model") or "sonnet")
        self.effort = str(settings.get("effort") or "low")                # the analysis, the titles, "what to do"
        # R3: the study help and the old exams start with the one model of before (a config.json made before R3).
        self.study_model = str(settings.get("study_model") or self.model)
        self.study_effort = str(settings.get("study_effort") or "high")   # Q2: the study help
        self.exam_model = str(settings.get("exam_model") or self.model)
        self.exam_effort = str(settings.get("exam_effort") or "max")

    def program(self) -> list[str]:
        """Where claude is installed."""
        return list(self.command) if self.command else find_claude()

    def build_command(self, instructions: str, schema: dict, tools: str = "", effort: str = "",
                      model: str = "") -> list[str]:
        """`tools`: "" (no tools at all), or "Read" for the image fallback. `effort` and `model`: "" are the
        analysis's."""
        command = self.program() + [
            "-p",
            "--model", model or self.model,
            "--effort", effort or self.effort,
            "--output-format", "json",
            "--json-schema", json.dumps(schema, separators=(",", ":")),
            "--tools", tools,
            "--system-prompt", instructions,
            "--safe-mode",
            "--no-session-persistence",
        ]
        if tools:
            # Allowed without asking, and only inside the working folder (--restricted).
            command += ["--restricted", "--allowedTools", tools]
        return command

    def extract(self, text: str, instructions: str, schema: dict, stop: threading.Event | None = None,
                purpose: str = "analysis") -> Reply:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        model, effort = self.model_for(purpose), self.effort_for(purpose)
        return self._run(self.build_command(instructions, schema, effort=effort, model=model), text, self.work_dir,
                         stop, model, self.timeout_for(effort))

    def extract_images(self, text: str, folder: Path, instructions: str, schema: dict,
                       stop: threading.Event | None = None, purpose: str = "analysis") -> Reply:
        # The working folder is the folder of page images: the only place Claude may read.
        model, effort = self.model_for(purpose), self.effort_for(purpose)
        return self._run(self.build_command(instructions, schema, tools="Read", effort=effort, model=model), text,
                         folder, stop, model, self.timeout_for(effort))

    def _run(self, command: list[str], text: str, folder: Path, stop: threading.Event | None = None,
             model: str = "", timeout: float | None = None) -> Reply:
        stdout, stderr, seconds = self.run_program(command, text, folder, stop, timeout or self.timeout_seconds)
        return read_output(stdout, stderr, seconds, model or self.model)


def read_output(stdout: bytes, stderr: bytes, seconds: float, model: str) -> Reply:
    """Read the JSON that claude printed: the answer, or the reason it failed."""
    text = stdout.decode("utf-8", errors="replace").strip()
    try:
        data = json.loads(text)
    except ValueError:
        message = (stderr.decode("utf-8", errors="replace").strip() or text or "no output")[:300]
        reason = unavailable_reason(message)
        if reason:
            raise NotAvailable(reason, message, _back_at(reason, message)) from None
        raise BadAnswer(f"claude did not print JSON: {message}") from None
    if not isinstance(data, dict):
        raise BadAnswer("claude printed something unexpected")

    usage = data.get("usage") or {}
    tokens_in = sum(int(usage.get(key) or 0) for key in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    tokens_out = int(usage.get("output_tokens") or 0)

    if data.get("is_error") or data.get("subtype") != "success":
        message = str(data.get("result") or data.get("subtype") or "error")[:300]
        reason = unavailable_reason(message, data.get("api_error_status"))
        if reason:
            raise NotAvailable(reason, message, _back_at(reason, message))
        raise BadAnswer(f"claude reported an error: {message}", tokens_in, tokens_out)

    answer = data.get("structured_output")
    if not isinstance(answer, dict):
        raise BadAnswer("the answer has no structured output", tokens_in, tokens_out)
    # The real model name, e.g. "claude-sonnet-5-5".
    models = list(data.get("modelUsage") or {})
    return Reply(answer, tokens_in, tokens_out, seconds, models[0] if models else model)


def _back_at(reason: str, message: str) -> datetime | None:
    return reset_moment(message, datetime.now()) if reason == "limit" else None


def reset_moment(message: str, now: datetime) -> datetime | None:
    """When claude says its limit comes back (H5), as a time of this PC (the zone it names is yours): the
    next such moment after `now`. None when the message gives no time."""
    stamp = RESET_STAMP.search(message)
    if stamp:
        return datetime.fromtimestamp(int(stamp["stamp"]))
    found = RESET_WORDS.search(message)
    if found is None:
        return None
    hour, minute, half = int(found["hour"]), int(found["minute"] or 0), (found["half"] or "").lower()
    if half:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if half == "pm" else 0)
    if hour > 23 or minute > 59:
        return None
    moment = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    try:
        if found["month"]:
            moment = moment.replace(month=MONTHS.index(found["month"][:3].lower()) + 1, day=int(found["day"]))
            if moment < now - timedelta(days=1):   # "Jan 2", read in December
                moment = moment.replace(year=now.year + 1)
            return moment
    except ValueError:   # "Feb 30"
        return None
    if found["weekday"]:
        days = (WEEKDAYS.index(found["weekday"][:3].lower()) - now.weekday()) % 7
        moment += timedelta(days=days)
    return moment if moment > now else moment + timedelta(days=7 if found["weekday"] else 1)


def unavailable_reason(message: str, status=None) -> str:
    """"model" (R3: the chosen model or effort cannot be used), "limit", "login" or "offline" when the error means
    "not now, for a reason that is not the file's", else ""."""
    text = message.lower()
    if status == 404 or MODEL_PROBLEM.search(text):
        return "model"
    if status == 429 or any(word in text for word in LIMIT_WORDS):
        return "limit"
    if status in (401, 403) or any(word in text for word in LOGIN_WORDS):
        return "login"
    if (isinstance(status, int) and status >= 500) or any(word in text for word in OFFLINE_WORDS):
        return "offline"
    return ""
