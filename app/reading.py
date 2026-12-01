"""
O16 (stage 3): runs the small reading program (app/read.py) for one request and reads its answer, in the thread that
calls it: a background thread of the app (the analysis queue, a study request), never the window's. No window and no
database here. `Reader.cancel()` stops a reading from any thread ("Stop" on the AI page, the app closing).
"""
import json
import subprocess
from pathlib import Path
from typing import Callable

from app import program

# Reading the biggest file takes seconds: past this, the program hangs.
TIMEOUT_SECONDS = 10 * 60


class Cancelled(Exception):
    """The reading was stopped ("Stop", or the app closes): nothing is wrong with the files."""


class ReadFailed(Exception):
    """The small program gave no usable answer (it stopped, or answered nothing in time)."""


class Reader:
    """One reading at a time. `run(reader, request) -> answer`: only tools/dry_run.py (in_process) and the tests
    (tests/conftest.py replaces run_program) change it."""

    def __init__(self, run: Callable | None = None):
        self.run = run
        self.process: subprocess.Popen | None = None
        self.cancelled = False

    def texts(self, paths: list[Path]) -> list[dict]:
        """The text of each file, in the same order (app/read.py says what each answer holds)."""
        answer = self.ask({"files": [str(path) for path in paths]})
        files = answer.get("files")
        if not isinstance(files, list) or len(files) != len(paths) or not all(isinstance(item, dict) for item in files):
            raise ReadFailed(str(answer.get("error") or "an answer without its files"))
        return files

    def images(self, path: Path, folder: Path, limit: int, pages: list[int] | None = None) -> tuple[list[str], int]:
        """The image fallback: the first `limit` pages drawn into `folder` (Q5: or these `pages`): (the picture names,
        the file's pages)."""
        request = {"file": str(path), "folder": str(folder), "limit": limit}
        if pages:
            request["pages"] = list(pages)
        answer = self.ask({"images": request})
        if "error" in answer or not isinstance(answer.get("names"), list):
            raise ReadFailed(str(answer.get("error") or "an answer without its pictures"))
        return [str(name) for name in answer["names"]], int(answer.get("pages") or 0)

    def ask(self, request: dict) -> dict:
        if self.cancelled:
            raise Cancelled()
        answer = (self.run or run_program)(self, request)
        if self.cancelled:
            raise Cancelled()
        return answer if isinstance(answer, dict) else {"error": "its answer was not a JSON object"}

    def cancel(self) -> None:
        self.cancelled = True
        process = self.process
        if process is not None and process.poll() is None:
            process.kill()


def run_program(reader: Reader, request: dict) -> dict:
    """Start the small program with the same Python as the app (also pythonw.exe, which has no window; V4: an
    installed copy's Revi.exe --read), give it the request, and read the last line it prints (a library may print a
    warning before it)."""
    command, folder = program.helper_command(program.READ)
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               cwd=folder, creationflags=program.NO_WINDOW)
    reader.process = process
    try:
        stdout, stderr = process.communicate(json.dumps(request).encode("utf-8"), timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise ReadFailed(f"the reading program gave no answer in {TIMEOUT_SECONDS // 60} minutes") from None
    finally:
        reader.process = None
    lines = stdout.decode("utf-8", errors="replace").strip().splitlines()
    if not lines:
        if reader.cancelled:
            raise Cancelled()
        message = stderr.decode("utf-8", errors="replace").strip()[-300:] or f"exit code {process.returncode}"
        raise ReadFailed(f"the reading program gave no answer: {message}")
    try:
        return json.loads(lines[-1])
    except ValueError:
        raise ReadFailed("the reading program's answer was not JSON") from None


def in_process(reader: Reader, request: dict) -> dict:
    """The same answer, read in the calling thread: only where no other thread uses PyMuPDF (tools/dry_run.py, which
    has no window, and the tests)."""
    from app import read

    return read.answer(request)
