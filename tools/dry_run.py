"""
Shows what WOULD be sent to the AI for some files, without sending anything (no AI usage).
The texts are grouped and cut exactly like the app does, and written to the project's data/dry_run/:
  - instructions.txt   the rules sent with every call
  - schema.json        the form the answer must have
  - call_01.txt ...    the text of each call (what Claude would read)
The settings are the installed Revi's (C4d: `%LOCALAPPDATA%\\Revi\\config.json`), read and never written.

Use
    .venv\\Scripts\\python -m tools.dry_run "C:/Users/<you>/Documents/Etudes/Electronique"
    .venv\\Scripts\\python -m tools.dry_run "C:/Users/<you>/Documents/Etudes/Electronique/ELEC_C1.pdf"
"""
import argparse
import json
import os
import sys
import tempfile
from datetime import date
from pathlib import Path

from app import analysis, extract, ocr, reading, scanner
from app.ai import get_provider
from app.config import DEFAULTS, ConfigError, load_config
from app.paths import DATA_DIR, home_of

CONFIG_PATH = home_of(True, os.environ) / "config.json"   # C4d: the installed Revi's settings, never written
OUT_FOLDER = DATA_DIR / "dry_run"


def read_settings(path: Path) -> dict:
    """C4d: the settings as the app reads them, `path` never written: load_config() reads a copy (the calendar's
    key blanked) in a folder deleted at once. DEFAULTS when the file cannot be read."""
    try:
        settings = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    except (OSError, ValueError):
        return dict(DEFAULTS)
    if not isinstance(settings, dict):
        return dict(DEFAULTS)
    calendar = settings.get("cyberlearn")
    if isinstance(calendar, dict) and calendar.get("calendar_url"):
        calendar["calendar_url"] = ""
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder) / "config.json"
        copy.write_text(json.dumps(settings, ensure_ascii=False), encoding="utf-8")
        try:
            return load_config(copy)
        except ConfigError:
            return dict(DEFAULTS)


def find_files(paths: list[str]) -> list[Path]:
    """The course files in these paths (a folder means: every course file inside it)."""
    found = []
    for given in paths:
        path = Path(given)
        candidates = sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else [path]
        for candidate in candidates:
            if candidate.suffix.lower() in scanner.SUPPORTED_EXTENSIONS and not scanner.is_ignored(Path(candidate.name)):
                found.append(candidate)
    return found


def subject_of(path: Path, etudes: Path) -> str:
    """The subject: the first folder inside Etudes, else the file's own folder."""
    try:
        return path.resolve().relative_to(etudes.resolve()).parts[0]
    except (ValueError, IndexError):
        return path.parent.name


def read_scan(path: Path) -> ocr.OcrResult:
    """Read a scan with Windows OCR (the tests replace this)."""
    return ocr.read_file(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Show what would be sent to the AI. Nothing is sent.")
    parser.add_argument("paths", nargs="+", help="course files or folders")
    args = parser.parse_args(argv)
    config = read_settings(CONFIG_PATH)
    provider = get_provider(config)
    language = config["translation_language"]
    etudes = Path(config["etudes_folder"])

    files = []
    ocr_texts: dict[str, str] = {}
    for path in find_files(args.paths):
        try:
            text = extract.extract(path)
        except extract.ExtractError as error:
            print(f"skipped, cannot be read ({error.reason}): {path}")
            continue
        sha256 = scanner.file_hash(path)
        if text.scanned:
            # Scans and photos are read with Windows OCR first, like the app does (free, no AI).
            read = read_scan(path)
            if read.status != "ok":
                print(f"skipped, Windows OCR found no usable text ({read.status}): {path}")
                continue
            print(f"read with Windows OCR: {path}")
            ocr_texts[sha256] = read.text
            text = extract.with_ocr(text, read.text)
        if not text.text.strip():
            print(f"skipped, no text: {path}")
            continue
        # rel_path is the full path here (there is no database): Path("") / full path = full path.
        files.append(analysis.FileToAnalyze(len(files) + 1, path.as_posix(), sha256, subject_of(path, etudes), text.chars))
    if not files:
        print("No file with text was found.")
        return 1

    OUT_FOLDER.mkdir(parents=True, exist_ok=True)
    for old in OUT_FOLDER.glob("call_*.txt"):
        old.unlink()
    studies = analysis.Studies.of(config.get("ai"))   # O5: the school and the languages of Settings
    (OUT_FOLDER / "instructions.txt").write_text(analysis.instructions(date.today(), language, studies),
                                                 encoding="utf-8")
    (OUT_FOLDER / "schema.json").write_text(
        json.dumps(analysis.answer_schema(language, studies), ensure_ascii=False, indent=2), encoding="utf-8"
    )

    jobs = analysis.plan_jobs(files, provider.max_chars_per_call)
    number = 0
    for job in jobs:
        # Read here, not by the app's small reading program (O16): this tool has no other thread.
        prepared = analysis.prepare_job(job, Path(""), ocr_texts, reading.Reader(run=reading.in_process))
        for sources in analysis.call_sources(prepared.texts, provider.max_chars_per_call):
            number += 1
            (OUT_FOLDER / f"call_{number:02d}.txt").write_text(analysis.job_text(job.subject, sources), encoding="utf-8")
    estimate = analysis.estimate_jobs(jobs, provider)
    print(f"{len(files)} file(s) -> {number} call(s), about {estimate.tokens:,} tokens with {provider.label}.")
    print(f"Nothing was sent. The texts are in: {OUT_FOLDER}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
