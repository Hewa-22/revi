"""
R4 (L2): ChatGPT through OpenAI's own tool, Codex CLI ("codex exec"), with your ChatGPT account (the free plan or a
subscription; the user's answer of 2026-11-27): never an API key. As for Claude Code, the variables that would move
it to a paid key are taken out of its environment, and `codex login status` (free) tells a key from your account.

The command (Codex CLI's documented options, read on 2026-11-27; never tried here with a real call):
    codex exec --skip-git-repo-check --ephemeral --ignore-user-config --sandbox read-only --color never
          -C <empty folder> -c features.shell_tool=false -c web_search="disabled"
          [-m <model>] -c model_reasoning_effort="<effort>" --output-schema <file> -o <file> --json [-i <image>] -
  - The instructions and the course text go in through stdin ("-"): Windows' limit on a command's length (about
    32,000 characters) never cuts them.
  - The answer is the last message (the -o file); its JSON follows --output-schema, in the strict form OpenAI wants
    (app/ai/schemas.py). The tokens are in the "turn.completed" event of --json.
  - No commands (features.shell_tool=false), no web search, read-only, in the empty folder data/codex_cwd, without
    your own Codex settings (--ignore-user-config; the login is still yours); --ephemeral keeps no session on disk.
  - The model "" lets Codex choose (its recommended model for your plan); the efforts are Codex's, low to max.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from datetime import datetime, timedelta
from pathlib import Path

from app.ai import schemas
from app.ai.connection import ClaudeState
from app.ai.claude_cli import HEAVY_EFFORTS, THINKING_TOKENS, reset_moment
from app.ai.provider import (GROUPS, BadAnswer, CliProvider, NotAvailable, Reply, environment_without, page_images,
                             raise_if_stopped)
from app.program import NO_WINDOW

INSTALL_COMMAND = "npm install -g @openai/codex"   # My AIs' guide (Node.js is needed); OpenAI has an installer too
# With one of these set, Codex would use a paid API key, another server or another account than your ChatGPT login.
# (CODEX_HOME stays: your login lives there.)
MOVED_AWAY = ("OPENAI_", "AZURE_OPENAI", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN")

# R4: the models offered (the user's addition: only the well-known good ones). "" = Codex's own choice, which follows
# by itself when OpenAI changes its models; the others are the names on OpenAI's models page (2026-11): the free
# plan and Go get GPT-6 Luna, the paid plans the GPT-6.2 models.
MODELS = (("", "Codex's choice"), ("gpt-6.2-sol", "GPT-6.2 Sol"), ("gpt-6.2-astra", "GPT-6.2 Astra"),
          ("gpt-6-luna", "GPT-6 Luna"))
DEFAULT_EFFORTS = {"effort": "low", "study_effort": "high", "exam_effort": "max"}

# Words of Codex's errors that mean "not now, for a reason that is not the file's". Never seen for real (no call was
# made): written from the usual words of OpenAI's errors.
LIMIT_WORDS = ("usage limit", "rate limit", "hit your limit", "limit reached", "too many requests", "quota")
LOGIN_WORDS = ("not logged in", "codex login", "log in again", "sign in again", "unauthorized", "refresh token",
               "access token", "token expired", "token has expired", "authentication")
MODEL_PROBLEM = re.compile(
    r"\bmodel\b.{0,60}?\b(?:not supported|not available|does not exist|not found|unsupported|not allowed)|"
    r"unsupported (?:model|value)|model_not_found|invalid model|unknown model|reasoning[ _.]effort|"
    r"not available (?:on|with|for|in) (?:the |your )?(?:plan|account|chatgpt)", re.IGNORECASE)
OLD_TOOL_WORDS = ("unexpected argument", "unrecognized option", "wasn't expected", "unknown option", "unknown flag")
OFFLINE_WORDS = ("connection", "network", "timed out", "stream disconnected", "error sending request", "dns",
                 "unreachable", "overloaded", "server error", "service unavailable", "bad gateway")
AGAIN_IN = re.compile(r"try again in\s+(?:(?P<days>\d+)\s*days?)?[\s,]*(?:(?P<hours>\d+)\s*h(?:ours?)?)?[\s,]*"
                      r"(?:(?P<minutes>\d+)\s*m(?:in(?:ute)?s?)?)?", re.IGNORECASE)


def codex_environment() -> dict[str, str]:
    """This PC's environment without the variables that would move Codex away from your ChatGPT account."""
    return environment_without(MOVED_AWAY)


def find_codex(which=shutil.which, local_app_data: str | None = None, app_data: str | None = None) -> list[str]:
    """Where Codex CLI is: codex.exe on PATH, else where OpenAI's Windows installer or npm put it, else npm's script
    (it starts the same program; the long text goes through stdin, so no command line gets cut)."""
    found = which("codex.exe")
    if found:
        return [found]
    local = Path(local_app_data if local_app_data is not None else os.environ.get("LOCALAPPDATA", ""))
    usual = local / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe"
    if str(local) not in ("", ".") and usual.exists():
        return [str(usual)]
    roaming = Path(app_data if app_data is not None else os.environ.get("APPDATA", ""))
    package = roaming / "npm" / "node_modules" / "@openai" / "codex"
    if str(roaming) not in ("", ".") and package.is_dir():
        for program in sorted(package.glob("**/codex.exe")):
            return [str(program)]
    script = which("codex.cmd") or which("codex")
    if script:
        return [script]
    raise NotAvailable("not_installed")


def login_state(program: list[str] | None) -> ClaudeState:
    """`codex login status` (free: no call to ChatGPT): installed, logged in, and with your ChatGPT account (not an
    API key). Its words are never kept or logged: they may hold the end of a key or your e-mail."""
    if not program:
        return ClaudeState(False)
    try:
        result = subprocess.run(program + ["login", "status"], capture_output=True, timeout=60,
                                creationflags=NO_WINDOW, env=codex_environment())
    except FileNotFoundError:
        return ClaudeState(False)
    except (OSError, subprocess.SubprocessError) as error:
        return ClaudeState(True, problem=type(error).__name__)
    words = b" ".join(part for part in (result.stdout, result.stderr) if isinstance(part, bytes))
    text = words.decode("utf-8", errors="replace").lower()
    if "not logged in" in text or "logged out" in text:
        return ClaudeState(True, False)
    if result.returncode == 0:
        return ClaudeState(True, True, "api key" not in text and "api_key" not in text)
    if result.returncode == 1:
        return ClaudeState(True, False)
    return ClaudeState(True, problem=f"exit code {result.returncode}")


def _called(program: list[str]) -> str:
    return " ".join("'" + part.replace("'", "''") + "'" for part in program)


def login_command(program: list[str]) -> list[str]:
    """PowerShell, staying open, running Codex's own login (your browser opens: sign in with ChatGPT)."""
    return ["powershell.exe", "-NoExit", "-Command", f"& {_called(program)} login"]


def change_command(program: list[str]) -> list[str]:
    """"Change account…": Codex logs out, then its login opens your browser for the other ChatGPT account."""
    called = _called(program)
    return ["powershell.exe", "-NoExit", "-Command", f"& {called} logout; & {called} login"]


class CodexCliProvider(CliProvider):
    name = "chatgpt"
    label = "ChatGPT"
    max_chars_per_call = 150_000
    supports_images = True
    tokens_per_call = 8_000   # a guess: Codex's own instructions go with every call too
    answer_share = 0.10
    thinking = THINKING_TOKENS
    heavy_efforts = HEAVY_EFFORTS
    moved_away = MOVED_AWAY

    def __init__(self, settings: dict | None, work_dir: Path, command: list[str] | None = None):
        """`settings`: the "chatgpt" group of config.json. `command`: only the tests change it."""
        super().__init__(work_dir, command)
        self.follow(settings)

    def follow(self, settings: dict | None) -> None:
        """The group's models and efforts, as Settings has them now."""
        settings = settings or {}
        for model, effort in GROUPS.values():
            setattr(self, model, str(settings.get(model) or ""))
            setattr(self, effort, str(settings.get(effort) or DEFAULT_EFFORTS[effort]))

    def program(self) -> list[str]:
        return list(self.command) if self.command else find_codex()

    def build_command(self, folder: Path, schema_file: Path, answer_file: Path, model: str, effort: str,
                      images: list[Path] = ()) -> list[str]:
        command = self.program() + [
            "exec", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--sandbox", "read-only",
            "--color", "never", "-C", str(folder),
            "-c", "features.shell_tool=false", "-c", 'web_search="disabled"',
        ]
        if model:
            command += ["-m", model]
        if effort:
            command += ["-c", f'model_reasoning_effort="{effort}"']
        command += ["--output-schema", str(schema_file), "-o", str(answer_file), "--json"]
        for image in images:
            command += ["-i", str(image)]
        return command + ["-"]

    def extract(self, text: str, instructions: str, schema: dict, stop: threading.Event | None = None,
                purpose: str = "analysis") -> Reply:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        return self._call(text, instructions, schema, self.work_dir, [], stop, purpose)

    def extract_images(self, text: str, folder: Path, instructions: str, schema: dict,
                       stop: threading.Event | None = None, purpose: str = "analysis") -> Reply:
        return self._call(text, instructions, schema, folder, page_images(folder), stop, purpose)

    def _call(self, text: str, instructions: str, schema: dict, folder: Path, images: list[Path],
              stop: threading.Event | None, purpose: str) -> Reply:
        raise_if_stopped(stop)
        model, effort = self.model_for(purpose), self.effort_for(purpose)
        files = Path(tempfile.mkdtemp(prefix="StudyAssistant-codex-"))
        try:
            schema_file, answer_file = files / "schema.json", files / "answer.json"
            schema_file.write_text(json.dumps(schemas.strict(schema)), encoding="utf-8")
            command = self.build_command(folder, schema_file, answer_file, model, effort, images)
            prompt = f"{instructions}\n\n=====\n\n{text}"
            stdout, stderr, seconds = self.run_program(command, prompt, folder, stop, self.timeout_for(effort))
            answer = answer_file.read_text(encoding="utf-8", errors="replace") if answer_file.exists() else ""
        finally:
            shutil.rmtree(files, ignore_errors=True)
        return read_output(stdout, stderr, answer, seconds, model)


def events(stdout: bytes) -> list[dict]:
    """The JSON Lines of `--json` (a line that is not JSON is left out)."""
    found = []
    for line in stdout.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                found.append(event)
    return found


def read_output(stdout: bytes, stderr: bytes, answer: str, seconds: float, model: str) -> Reply:
    """The answer of one call (the -o file, else the last message of the events), or why it failed."""
    usage, problem, last = {}, "", ""
    for event in events(stdout):
        kind = str(event.get("type") or "")
        if kind == "turn.completed" and isinstance(event.get("usage"), dict):
            usage = event["usage"]
        elif kind in ("turn.failed", "error"):
            error = event.get("error")
            problem = str((error.get("message") if isinstance(error, dict) else error) or event.get("message")
                          or kind)
        elif kind == "item.completed" and isinstance(event.get("item"), dict):
            item = event["item"]
            if item.get("type") in ("agent_message", "assistant_message") and isinstance(item.get("text"), str):
                last = item["text"]
    tokens_in, tokens_out = int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
    text = (answer or last).strip()
    if problem or not text:
        message = (problem or stderr.decode("utf-8", errors="replace").strip() or "no answer")[:300]
        reason = unavailable_reason(message)
        if reason:
            raise NotAvailable(reason, message, back_at(message, datetime.now()) if reason == "limit" else None)
        raise BadAnswer(f"codex reported an error: {message}", tokens_in, tokens_out)
    try:
        data = json.loads(_without_fence(text))
    except ValueError:
        raise BadAnswer("codex did not answer with JSON", tokens_in, tokens_out) from None
    if not isinstance(data, dict):
        raise BadAnswer("codex answered something unexpected", tokens_in, tokens_out)
    return Reply(schemas.without_nulls(data), tokens_in, tokens_out, seconds, model or "codex")


def _without_fence(text: str) -> str:
    """A JSON answer written inside a Markdown block (```json ... ```), as models sometimes do."""
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    return text.strip()


def unavailable_reason(message: str) -> str:
    """"model", "update" (this Codex does not know the app's options), "limit", "login" or "offline", else ""."""
    text = message.lower()
    if any(word in text for word in OLD_TOOL_WORDS):
        return "update"
    if MODEL_PROBLEM.search(text):
        return "model"
    if any(word in text for word in LIMIT_WORDS) or " 429" in text:
        return "limit"
    if any(word in text for word in LOGIN_WORDS) or " 401" in text or " 403" in text:
        return "login"
    if any(word in text for word in OFFLINE_WORDS) or re.search(r"\b50[0234]\b", text):
        return "offline"
    return ""


def back_at(message: str, now: datetime) -> datetime | None:
    """When ChatGPT's limit comes back, if the message says it: "try again in 2 days 3 hours 4 minutes", or a time
    ("try again at 7:52 PM", read as Claude's "resets 7:52pm")."""
    found = AGAIN_IN.search(message)
    if found and any(found.group(name) for name in ("days", "hours", "minutes")):
        return now + timedelta(days=int(found["days"] or 0), hours=int(found["hours"] or 0),
                               minutes=int(found["minutes"] or 0))
    at = re.search(r"try again at\s+(.{1,40})", message, re.IGNORECASE)
    return reset_moment("resets " + at.group(1), now) if at else None

