"""
The "contract" that every AI provider follows, so the rest of the app never needs to know which AI is used: Claude
(claude_cli.py), ChatGPT (codex_cli.py), Gemini (gemini_api.py), a model on this PC (ollama.py), and for the tests a
pretend AI (fake.py). C3a: what they share lives here (GroupedProvider, CliProvider, HttpProvider).

What every provider offers:
  - extract(text, instructions, schema): ONE call -> the JSON answer, tokens used, duration
  - extract_images(text, folder, ...): ONE call that reads page images (only if supports_images)
  - estimate(chars) and estimate_images(count): how many calls and tokens they need
  - its limits: max_chars_per_call and supports_images
  - the same two errors: NotAvailable and BadAnswer
Q2, R3: each call has a purpose, "analysis" (the analysis, the titles' translation, "what to do"), "study" (the study
products, a part's explanation or summary, the exercises like the exam, a série's help) or "exam" (an old exam's
analysis, a similar exam); a provider may give each its own model and effort (Claude's three groups).
"""
import base64
import math
import os
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.program import NO_WINDOW

# R3: each purpose of a call has its model and its effort, in the AI's group of config.json.
GROUPS = {"analysis": ("model", "effort"), "study": ("study_model", "study_effort"),
          "exam": ("exam_model", "exam_effort")}
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg")   # the page images of the image fallback


class NotAvailable(Exception):
    """The AI cannot be used right now. Nothing is wrong with the file: the queue stops and tries later.
    `reason` is one of: limit (usage limit reached), not_installed, login, offline, cancelled, model (R3: the model or
    the effort chosen in Settings cannot be used).
    `until`: when the AI says it comes back (H5: Claude's "resets 6:30pm"), else None."""

    def __init__(self, reason: str, detail: str = "", until: datetime | None = None):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail
        self.until = until


class BadAnswer(Exception):
    """The AI answered, but not in the expected form (or too late). The file is marked "failed".
    Tokens may still have been used, so they are kept here for the log."""

    def __init__(self, detail: str, tokens_in: int = 0, tokens_out: int = 0):
        super().__init__(detail)
        self.tokens_in = tokens_in
        self.tokens_out = tokens_out


class NoAnswer(BadAnswer):
    """O2: no answer in time. A half-working network can do that, so the queues wait the first time (like
    "offline"); the same file or product a second time is "failed"."""


@dataclass
class Reply:
    """The result of one successful call."""

    data: dict          # the JSON answer, not checked yet
    tokens_in: int      # tokens read: our text + the instructions
    tokens_out: int     # tokens written
    seconds: float
    model: str


@dataclass
class Estimate:
    """About how much a request will use."""

    calls: int = 0
    tokens: int = 0
    # Only local models fill this in: how long it may take on this PC.
    seconds: float | None = None

    def __add__(self, other: "Estimate") -> "Estimate":
        seconds = None if self.seconds is None and other.seconds is None else (self.seconds or 0) + (other.seconds or 0)
        return Estimate(self.calls + other.calls, self.tokens + other.tokens, seconds)


class Provider:
    """The base of every provider. A provider changes the values and methods it needs."""

    name = "provider"   # the value of "ai" -> "provider" in config.json
    label = "AI"        # the name shown in windows
    is_real = True      # False only for the pretend AI of the tests
    max_chars_per_call = 150_000
    supports_images = False

    # For the estimate.
    chars_per_token = 3.5     # French text: about 1 token for 3.5 characters
    tokens_per_call = 3_000   # instructions + schema, sent again with every call
    answer_share = 0.15       # the answer is about 15% of what was read
    tokens_per_image = 1_600  # one page image (about 1,100 x 1,568 pixels)

    def estimate(self, chars: int, answer_tokens: int | None = None, purpose: str = "analysis") -> Estimate:
        """How many calls and tokens a text of `chars` characters needs (sent alone).
        `answer_tokens`: the answer's size when it is known to be long (a study pack), else a
        share of what is read. Q2: with the thinking of each call for this `purpose`."""
        if chars <= 0:
            return Estimate()
        calls = math.ceil(chars / self.max_chars_per_call)
        tokens_in = math.ceil(chars / self.chars_per_token) + calls * self.tokens_per_call
        tokens_out = math.ceil(tokens_in * self.answer_share) if answer_tokens is None else answer_tokens
        return Estimate(calls, tokens_in + tokens_out + calls * self.thinking_tokens(purpose))

    def thinking_tokens(self, purpose: str = "analysis") -> int:
        """Q2: about how many tokens one call thinks before it answers, for this purpose (none for a provider that
        has no effort to choose)."""
        return 0

    def model_for(self, purpose: str = "analysis") -> str:
        """R3: the model a call of this purpose uses ("": the provider has no model to choose)."""
        return ""

    def effort_for(self, purpose: str = "analysis") -> str:
        """R3: the effort a call of this purpose uses ("": none to choose)."""
        return ""

    def reads_pictures(self, purpose: str = "analysis") -> bool:
        """R4f (L6): whether the model of this purpose reads page images (a model on this PC may not)."""
        return self.supports_images

    def estimate_images(self, count: int) -> Estimate:
        """The image fallback: ONE call that reads `count` page images."""
        if count <= 0:
            return Estimate()
        tokens_in = count * self.tokens_per_image + self.tokens_per_call
        return Estimate(1, tokens_in + math.ceil(tokens_in * self.answer_share))

    def extract(self, text: str, instructions: str, schema: dict, stop: threading.Event | None = None,
                purpose: str = "analysis") -> Reply:
        """Send ONE call. Raises NotAvailable or BadAnswer. P33: `stop` set ("Stop" on the AI page) means the call
        is not sent, also when it is set just before it starts: NotAvailable("cancelled")."""
        raise NotImplementedError

    def extract_images(self, text: str, folder: Path, instructions: str, schema: dict,
                       stop: threading.Event | None = None, purpose: str = "analysis") -> Reply:
        """Send ONE call whose material is the page images in `folder` (`text` says which is which).
        The AI may read that folder and nothing else. Only when supports_images is True."""
        raise NotImplementedError

    def cancel_thread(self, ident: int) -> None:
        """Stop only the call that this thread is waiting for (H3). A provider with nothing to stop does nothing."""

    def cancel(self) -> None:
        """Stop the running call at once (used when the app closes)."""


def validation_problem(what: str, error) -> str:
    """C3f: why an answer has not the expected form (pydantic's ValidationError), for BadAnswer and the log:
    "unexpected study pack (2 problem(s)), first: goals.0.text_fr: Field required"."""
    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"])
    return f"unexpected {what} ({error.error_count()} problem(s)), first: {where}: {first['msg']}"


def raise_if_stopped(stop: threading.Event | None) -> None:
    """P33: "Stop" came before the call: it is not sent."""
    if stop is not None and stop.is_set():
        raise NotAvailable("cancelled")


def environment_without(prefixes: tuple[str, ...]) -> dict[str, str]:
    """This PC's environment without the variables whose names start with one of `prefixes` (in any case)."""
    return {name: value for name, value in os.environ.items() if not name.upper().startswith(prefixes)}


def page_images(folder: Path) -> list[Path]:
    """The page images in `folder`, in their order."""
    return sorted(path for path in folder.iterdir() if path.suffix.lower() in IMAGE_SUFFIXES)


def base64_of(path: Path) -> str:
    """A page image as an HTTP request carries it."""
    return base64.b64encode(path.read_bytes()).decode("ascii")


class GroupedProvider(Provider):
    """A provider whose calls each have a model and an effort, chosen in Settings for each purpose (GROUPS)."""

    thinking: dict[str, int] = {}   # Q2: about how many tokens one call thinks at each effort
    heavy_efforts: tuple[str, ...] = ()   # the efforts whose answer is awaited twice as long
    timeout_seconds: float = 600

    def model_for(self, purpose: str = "analysis") -> str:
        """R3: the model of a call: "study" (the study help), "exam" (the old exams) or anything else (the analysis)."""
        return getattr(self, GROUPS.get(purpose, GROUPS["analysis"])[0])

    def effort_for(self, purpose: str = "analysis") -> str:
        """Q2, R3: the effort of a call, as model_for()."""
        return getattr(self, GROUPS.get(purpose, GROUPS["analysis"])[1])

    def thinking_tokens(self, purpose: str = "analysis") -> int:
        return self.thinking.get(self.effort_for(purpose), 0)

    def timeout_for(self, effort: str) -> float:
        return self.timeout_seconds * (2 if effort in self.heavy_efforts else 1)


class CliProvider(GroupedProvider):
    """A provider whose call runs a program on this PC (Claude Code, Codex CLI); the text goes in through stdin."""

    # P14: the variables that would move the program away from your account (an API key, another server...).
    moved_away: tuple[str, ...] = ()

    def __init__(self, work_dir: Path, command: list[str] | None = None):
        """`command`: only the tests change it."""
        self.work_dir = work_dir
        self.command = command
        # The calls running now: an analysis and a study request may run at the same time.
        self._processes: set[subprocess.Popen] = set()
        self._cancelled = False
        # H3: the calls stopped one by one ("Stop" on the AI page), by the thread that started them.
        self._owners: dict[subprocess.Popen, int] = {}
        self._stopped: set[subprocess.Popen] = set()

    def run_program(self, command: list[str], text: str, folder: Path, stop: threading.Event | None,
                    timeout: float) -> tuple[bytes, bytes, float]:
        """Run `command` in `folder` with `text` as its input: (its output, its errors, the seconds it took)."""
        raise_if_stopped(stop)
        started = time.monotonic()
        try:
            process = subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=folder, env=environment_without(self.moved_away), creationflags=NO_WINDOW,
            )
        except OSError as error:
            raise NotAvailable("not_installed", str(error)) from error
        self._processes.add(process)
        self._owners[process] = threading.get_ident()
        if stop is not None and stop.is_set():
            # P33: "Stop" came while it started, before cancel_thread() could see it.
            self._stopped.add(process)
            process.kill()
        try:
            # UTF-8, so French accents arrive as they are (checked with the first test call).
            stdout, stderr = process.communicate(text.encode("utf-8"), timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise NoAnswer(f"no answer after {timeout:g} seconds")
        finally:
            self._processes.discard(process)
            self._owners.pop(process, None)
        if process in self._stopped:
            self._stopped.discard(process)
            raise NotAvailable("cancelled")
        if self._cancelled:
            raise NotAvailable("cancelled")
        return stdout, stderr, time.monotonic() - started

    def cancel_thread(self, ident: int) -> None:
        """H3: stop only the call that this thread is waiting for; the next calls work as usual."""
        for process, owner in list(self._owners.items()):
            if owner == ident and process.poll() is None:
                self._stopped.add(process)
                process.kill()

    def cancel(self) -> None:
        """The app is closing: stop every running call."""
        self._cancelled = True
        for process in list(self._processes):
            if process.poll() is None:
                process.kill()


class HttpProvider(GroupedProvider):
    """A provider whose call is one HTTP request (Gemini's API, Ollama on this PC)."""

    # The error when the service does not answer at all (None: "offline", as any other network problem).
    unreachable: tuple[str, str] | None = None

    def __init__(self, post=None):
        """`post`: only the tests change it."""
        import requests

        self.post = post or requests.post
        self._stopped: set[int] = set()   # H3: the threads whose call was stopped ("Stop" on the AI page)
        self._cancelled = False

    def send(self, address: str, timeout: float, stop: threading.Event | None, **request) -> tuple[int, dict, float]:
        """POST one call: (its HTTP status, its JSON answer, {} if it has none, and the seconds it took)."""
        import requests

        ident = threading.get_ident()
        self._stopped.discard(ident)
        raise_if_stopped(stop)   # P33: "Stop" came while the request was made ready
        started = time.monotonic()
        try:
            response = self.post(address, timeout=timeout, **request)
        except requests.Timeout:
            raise NoAnswer(f"no answer after {timeout:g} seconds") from None
        except requests.RequestException as error:
            if self.unreachable and isinstance(error, requests.ConnectionError):
                raise NotAvailable(*self.unreachable) from None
            raise NotAvailable("offline", type(error).__name__) from None
        if ident in self._stopped or self._cancelled:
            # "Stop" while it ran: an HTTP request cannot be taken back; its answer is not used.
            self._stopped.discard(ident)
            raise NotAvailable("cancelled")
        return response.status_code, json_of(response), time.monotonic() - started

    def cancel_thread(self, ident: int) -> None:
        self._stopped.add(ident)

    def cancel(self) -> None:
        self._cancelled = True


def json_of(response) -> dict:
    """An HTTP answer's JSON object ({} when it is not one)."""
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}
