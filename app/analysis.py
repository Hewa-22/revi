"""
The AI analysis of course files. This file does not know WHICH AI is used (Claude today,
maybe a local model later): it only uses the provider contract in app/ai/provider.py.

What is in this file:
  1. the form of the answer (the "schema"), written with pydantic
  2. the instructions sent with every call
  3. putting files into calls ("jobs"): small web pages together, long files in parts
  4. running one job, checking the answer, and sharing it out between the files
     (a scan that Windows OCR could not read is sent as page images: the image fallback)

No database and no windows here, so the tests can check all of it with the pretend AI.
"""
import logging
import math
import re
import shutil
import tempfile
import threading
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import Callable, Literal

from pydantic import BaseModel, Field, ValidationError

from app import reading, scanner
from app.ai.provider import BadAnswer, Estimate, NoAnswer, NotAvailable, Provider, validation_problem

logger = logging.getLogger(__name__)


# ======================================================================================
# 1. The form of the answer
# ======================================================================================

# The values are simple ids without accents. FRENCH_TERMS gives the words shown in the app:
# French academic terms (cours, série, TP...) stay French in every interface language.
DocumentType = Literal["cours", "serie", "tp", "enonce", "corrige", "ancien_examen", "planning", "reglement", "autre"]
DeadlineKind = Literal["examen", "test", "rendu", "inscription", "presentation", "autre"]
ActivityKind = Literal["tp", "serie", "labo", "projet", "presentation", "quiz", "autre"]
Confidence = Literal["high", "medium", "low"]

FRENCH_TERMS = {
    "cours": "cours", "serie": "série", "tp": "TP", "enonce": "énoncé", "corrige": "corrigé",
    "ancien_examen": "ancien examen", "planning": "planning", "reglement": "règlement", "autre": "autre",
    "examen": "examen", "test": "test", "rendu": "rendu", "inscription": "inscription",
    "presentation": "présentation", "labo": "labo", "projet": "projet", "quiz": "quiz",
}


class Document(BaseModel):
    """One source (a file or a web page) as a whole."""

    source: int = Field(description="The number N of the '=== Source N' line")
    document_type: DocumentType
    display_title_fr: str = Field(description="Short clean name of the document, in French")
    display_title_translated: str = Field("", description="display_title_fr, translated")


class Section(BaseModel):
    """A main part of the material, to study."""

    source: int
    title_fr: str
    title_translated: str = ""
    start_page: int | None = Field(None, description="First page or slide, if known")
    end_page: int | None = Field(None, description="Last page or slide, if known")
    est_minutes: int = Field(description="Minutes a student needs to study this part well")
    difficulty: int = Field(description="1 = easy ... 5 = very hard")
    keywords_en: list[str] = Field(description="2 to 5 English search words")
    keywords_fr: list[str] = Field(description="2 to 5 French search words")
    # J6: kept in the list, but not for studying (the teacher's presentation, contact, help, organisation).
    for_study: bool = Field(True, description="false for a part that is not course content: the teacher's "
                                              "presentation, contact details, help, the course's organisation")


class Deadline(BaseModel):
    """A date to remember: exam, test, hand-in..."""

    source: int
    title_fr: str
    title_translated: str = ""
    kind: DeadlineKind
    date: str = Field(description="YYYY-MM-DD")
    time: str = Field("", description="HH:MM, or empty")
    source_quote: str = Field(description="The short sentence of the text that gives this date, copied exactly")
    confidence: Confidence


class GradingRule(BaseModel):
    """How the course is graded."""

    source: int
    component: str = Field(description="What is graded, in French, as written in the text")
    weight_percent: float | None = None
    minimum_grade: float | None = Field(None, description="Minimum grade on the Swiss 1-6 scale, if any")
    note: str = ""


class Activity(BaseModel):
    """Something to do: TP, série, labo, project..."""

    source: int
    title_fr: str
    title_translated: str = ""
    kind: ActivityKind
    date: str = Field("", description="YYYY-MM-DD, or empty")
    week: int | None = Field(None, description="Week of the semester, when there is no date")
    required: bool
    # K4: one short sentence, in the translation language (French without one).
    todo: str = Field("", description="What the student must do or hand in, in one short sentence")


class Announced(BaseModel):
    """New material the text says will come on a date (part 17d): that day the app updates the subject."""

    source: int
    what_fr: str = Field(description="What will be published, in French, as the text says it")
    date: str = Field(description="YYYY-MM-DD")
    source_quote: str = Field(description="The short sentence that announces it, copied exactly")


class Answer(BaseModel):
    """The whole answer of one call (or the part of it that belongs to one file)."""

    documents: list[Document] = Field(default_factory=list)
    sections: list[Section] = Field(default_factory=list)
    deadlines: list[Deadline] = Field(default_factory=list)
    grading_rules: list[GradingRule] = Field(default_factory=list)
    activities: list[Activity] = Field(default_factory=list)
    announced: list[Announced] = Field(default_factory=list)


# The six lists of an Answer.
LIST_NAMES = ("documents", "sections", "deadlines", "grading_rules", "activities", "announced")


HEIA = "HEIA-FR"


@dataclass(frozen=True)
class Studies:
    """O5: who the AI's instructions are for (Settings, the "ai" group): the school ("": none named), the language of
    the course material and the student's first language. The defaults are the user's own: their texts stay the same."""

    school: str = HEIA
    material: str = "French"
    student: str = "Arabic"

    @classmethod
    def of(cls, settings: dict | None) -> "Studies":
        settings = settings or {}

        def name(key: str, default: str) -> str:
            value = settings.get(key, default)
            return " ".join(str(value if value is not None else "").split())[:80]

        return cls(name("school", HEIA), name("material_language", "") or "French", name("student_language", "") or "Arabic")

    @property
    def heia(self) -> bool:
        return self.school.casefold() == HEIA.casefold()

    @property
    def french(self) -> bool:
        return self.material.casefold() == "french"

    def where(self) -> str:
        """" from HEIA-FR (an engineering school in Fribourg, Switzerland)", " from <your school>", or ""."""
        if self.heia:
            return f" from {HEIA} (an engineering school in Fribourg, Switzerland)"
        return f" from {self.school}" if self.school else ""


def in_material(schema: dict, studies: Studies) -> dict:
    """O5: the schema's descriptions say the material's language instead of "French" (and drop their French examples).
    A glossary term's "french" field stays: it is a language you chose for the explanations (G4)."""
    if studies.french:
        return schema

    def walk(value) -> None:
        if isinstance(value, dict):
            if isinstance(value.get("description"), str):
                text = re.sub(r", e\.g\. '[^']*'", "", value["description"])
                value["description"] = text.replace("French", studies.material)
            for key, item in value.items():
                if key == "properties" and isinstance(item, dict):
                    for name, field_schema in item.items():
                        if name != "french":
                            walk(field_schema)
                elif key != "description":
                    walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(schema)
    return schema


def answer_schema(translation_language: str, studies: Studies = Studies()) -> dict:
    """The JSON schema of the answer, made by pydantic. Claude (and later Ollama) accept it as it is.
    Without translation ("none"), the *_translated fields are left out: fewer tokens."""
    schema = Answer.model_json_schema()
    # Ask for all six lists, even when they are empty.
    schema["required"] = list(LIST_NAMES)
    for definition in schema.get("$defs", {}).values():
        properties = definition["properties"]
        for name in [name for name in properties if name.endswith("_translated")]:
            if translation_language == "none":
                del properties[name]
            else:
                definition.setdefault("required", []).append(name)
        if "for_study" in properties:   # J6: the AI always says it (its default is only for older answers)
            definition.setdefault("required", []).append("for_study")
        if "todo" in properties:   # K4: the same
            definition.setdefault("required", []).append("todo")
    _remove_titles(schema)
    return in_material(schema, studies)


def _remove_titles(value) -> None:
    """pydantic gives every field a "title" ("Title Fr"...). The AI does not need them."""
    if isinstance(value, dict):
        if isinstance(value.get("title"), str):
            del value["title"]
        for item in value.values():
            _remove_titles(item)
    elif isinstance(value, list):
        for item in value:
            _remove_titles(item)


# ======================================================================================
# 2. The instructions
# ======================================================================================

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
TRANSLATION_NAMES = {"en": "English", "ar": "Arabic"}


def academic_year(today: date) -> str:
    """'2026-27' from August 2026 to July 2027."""
    first = today.year if today.month >= 8 else today.year - 1
    return f"{first}-{(first + 1) % 100:02d}"


def instructions(today: date, translation_language: str, studies: Studies = Studies()) -> str:
    """The short rules sent with every call (as the "system prompt").
    They are in English: the AI follows English rules best, and the course stays in its language (O5: Settings)."""
    material = studies.material
    semesters = (": the autumn semester runs from mid-September to January, the spring semester from mid-February to"
                 " June." if studies.heia else ".")
    # French examples only for French material.
    announced_example = ": 'Le cours 7 sera publié le 1er décembre'" if studies.french else ""
    title_example = ", like 'Cours 2 - Lois de Kirchhoff'" if studies.french else ""
    lines = [
        f"You read {material} course material{studies.where()} and extract study information for one student.",
        f"Today is {WEEKDAYS[today.weekday()]} {today.isoformat()}. The academic year is"
        f" {academic_year(today)}{semesters}",
        "The material is split by lines like '=== Source N | ... ==='. Give every item the number N"
        " of the source it comes from. Inside a source, '=== Page P ===' and '=== Slide P ==='"
        " give the page and slide numbers. A source can be one part of a longer document:"
        " then extract only what is in this part.",
        "Rules:",
        "- Use only what the text says. Never invent a date, a time, a weight or a grade.",
        "- deadlines: only when the text gives a calendar date (exams, tests, hand-ins, registrations)."
        " Write the date as YYYY-MM-DD; when the year is missing, take it from the academic year."
        " source_quote: the short sentence that gives the date, copied exactly."
        " confidence: high if the date is written in full, medium if you completed it, low if unsure.",
        "- sections: the main parts of the material in reading order, not every slide."
        " Give their pages or slides when known. est_minutes: the time a student needs to study"
        " the part well. difficulty: 1 (easy) to 5 (very hard). keywords_en and keywords_fr:"
        " 2 to 5 words each, to search the web for explanations. for_study: false for a part that is not"
        " course content (the teacher's presentation, contact details, help, the course's organisation);"
        " it stays in the list.",
        "- grading_rules: how the course is graded (components, weights in %,"
        " minimum grades on the Swiss 1-6 scale).",
        "- activities: TP, series, labs, projects, presentations and quizzes, with their date or"
        " week when known: only work the student must do or hand in, not the exercises or examples worked"
        " through inside a lecture, and not rules (how reports are handed in)."
        " required = true when they are mandatory. todo: what the student must do or"
        f" hand in for it, in one short sentence in {TRANSLATION_NAMES.get(translation_language, material)}"
        " (at most 20 words).",
        "- announced: only when the text says that new material will be published or made available"
        f" on a calendar date (a lecture, slides, a series, a correction{announced_example})."
        " what_fr: what comes; date as YYYY-MM-DD. Not the deadlines.",
        f"- documents: exactly one per source. display_title_fr: a short clean name in {material}{title_example}."
        " Leave out the school and the subject name.",
        "- Write French titles in correct French with their accents, and keep French course words"
        " (cours, serie, TP, examen) as they are." if studies.french else
        f"- Write {material} titles correctly, with their accents.",
    ]
    if translation_language in TRANSLATION_NAMES:
        lines.append(
            "- Every field ending in _translated is the " + TRANSLATION_NAMES[translation_language]
            + f" translation of the {material} title next to it."
        )
    lines.append("Empty lists are fine. Answer only with the structured output.")
    return "\n".join(lines)


# ======================================================================================
# 3. Putting files into calls
# ======================================================================================

# Web pages smaller than this are grouped, up to MAX_SOURCES_PER_CALL pages in one call.
# Fewer sources per call keeps the answer short enough.
SMALL_PAGE_CHARS = 30_000
MAX_SOURCES_PER_CALL = 20
WEB_PAGE_SUFFIXES = {".html", ".htm", ".mhtml", ".mht"}

# The image fallback (a scan Windows OCR could not read): at most this many page images per file (their size:
# app/read.py's IMAGE_SIDE).
MAX_IMAGES = 10


@dataclass
class FileToAnalyze:
    """What a job needs to know about one file."""

    file_id: int
    rel_path: str     # inside the Etudes folder, e.g. "Analyse/C1.pdf"
    sha256: str       # the fingerprint found by the last scan
    subject: str
    chars: int        # length of its text
    url: str = ""     # for pages downloaded from a course website
    images: int = 0   # > 0: a scan sent as this many page images (the image fallback)
    alone: bool = False   # P34: a page that got no answer of its own in a call with others: it is sent alone

    @property
    def is_web_page(self) -> bool:
        return PurePosixPath(self.rel_path).suffix.lower() in WEB_PAGE_SUFFIXES

    def label(self, part: int = 1, parts: int = 1) -> str:
        """What the AI sees in the '=== Source N | ... ===' line."""
        text = f"Web page: {self.url}" if self.url else f"File: {PurePosixPath(self.rel_path).name}"
        if parts > 1:
            text += f" (part {part} of {parts})"
        return text


@dataclass
class Job:
    """The files sent together: one file (maybe in several calls), or a group of small pages (one call)."""

    files: list[FileToAnalyze]
    calls: int  # how many calls we expect

    @property
    def chars(self) -> int:
        return sum(file.chars for file in self.files)

    @property
    def subject(self) -> str:
        return self.files[0].subject


def plan_jobs(files: list[FileToAnalyze], max_chars: int) -> list[Job]:
    """Put the files into jobs: small web pages of the same subject together, every other file alone."""
    jobs: list[Job] = []
    small_pages: dict[str, list[FileToAnalyze]] = {}
    for file in sorted(files, key=lambda f: (f.subject.lower(), f.rel_path.lower())):
        if file.is_web_page and not file.alone and file.chars <= min(SMALL_PAGE_CHARS, max_chars):
            small_pages.setdefault(file.subject, []).append(file)
        else:
            # A long file is sent in parts: about one call per max_chars characters.
            jobs.append(Job([file], max(1, math.ceil(file.chars / max_chars))))

    for pages in small_pages.values():
        group: list[FileToAnalyze] = []
        for page in pages:
            too_big = sum(p.chars for p in group) + page.chars > max_chars
            if group and (too_big or len(group) >= MAX_SOURCES_PER_CALL):
                jobs.append(Job(group, 1))
                group = []
            group.append(page)
        if group:
            jobs.append(Job(group, 1))
    return jobs


def estimate_jobs(jobs: list[Job], provider: Provider) -> Estimate:
    """The total estimate for these jobs, with the provider's own numbers."""
    total = Estimate()
    for job in jobs:
        images = sum(file.images for file in job.files)
        total = total + (provider.estimate_images(images) if images else provider.estimate(job.chars))
    return total


# A line like "=== Page 12 ===" or "=== Slide 3 ===" (see extract.py).
PAGE_MARKER = re.compile(r"^=== (?:Page|Slide) \d+ ===$", re.MULTILINE)


def split_text(text: str, max_chars: int) -> list[str]:
    """Cut a long text into parts of at most max_chars characters, at page or slide boundaries
    (or at line ends, for texts without pages)."""
    if len(text) <= max_chars:
        return [text]
    cuts = [match.start() for match in PAGE_MARKER.finditer(text)]
    if cuts:
        cuts = sorted({0, *cuts})
        pieces = [text[start:end] for start, end in zip(cuts, cuts[1:] + [len(text)])]
    else:
        pieces = text.splitlines(keepends=True)

    parts: list[str] = []
    current = ""
    for piece in pieces:
        # One page (or line) longer than the limit: cut it, there is no better place.
        while len(piece) > max_chars:
            if current:
                parts.append(current)
                current = ""
            parts.append(piece[:max_chars])
            piece = piece[max_chars:]
        if current and len(current) + len(piece) > max_chars:
            parts.append(current)
            current = ""
        current += piece
    if current:
        parts.append(current)
    return parts


def job_text(subject: str, sources: list[tuple[int, str, str]]) -> str:
    """The text sent to the AI: each source starts with '=== Source N | label ==='.
    `sources` is a list of (number, label, text)."""
    lines = ["Extract the study information from these sources.", f"Course: {subject}", ""]
    for number, label, text in sources:
        lines += [f"=== Source {number} | {label} ===", text.strip(), ""]
    return "\n".join(lines)


# ======================================================================================
# 4. Running a job and checking the answer
# ======================================================================================

@dataclass
class CallRecord:
    """One line of the call log (the ai_calls table)."""

    started_at: str
    provider: str
    files: int
    chars: int
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: float = 0
    outcome: str = ""   # ok, bad_answer, no_answer, not_available
    detail: str = ""


@dataclass
class JobOutcome:
    """What one job gives back to the window."""

    answers: dict[int, Answer] = field(default_factory=dict)  # file id -> its answer
    changed: list[int] = field(default_factory=list)         # changed since the scan: not sent
    failed: dict[int, str] = field(default_factory=dict)     # file id -> why
    not_available: NotAvailable | None = None                # the AI could not be used
    model: str = ""                                          # the model that answered
    no_answer: str = ""        # O2: a call got no answer in time (the window decides: wait, or "failed")
    # O1: one long file in parts that stopped in the middle: the parts finished in this try, and how many there are.
    new_parts: dict[int, Answer] = field(default_factory=dict)
    parts_total: int = 0
    # P34: the pages of a call with several that did not get their own answer: not saved, each is sent alone next.
    alone: list[int] = field(default_factory=list)


@dataclass
class PreparedJob:
    """A job whose files were read: the texts to send, and the files that could not be sent."""

    job: Job
    texts: list[tuple[FileToAnalyze, str]]
    outcome: JobOutcome
    # The image fallback: the folder of page images (deleted after the call), else None.
    image_folder: Path | None = None
    # O1: the parts of a long file finished in an earlier try (read by the window), and how many parts it had then.
    done_parts: dict[int, Answer] = field(default_factory=dict)
    done_total: int = 0


def prepare_job(job: Job, etudes: Path, ocr_texts: dict[str, str] | None = None,
                reader: reading.Reader | None = None) -> PreparedJob:
    """Read the job's files, just before sending them. O16: their text comes from the small reading program
    (app/read.py), so this runs in a background thread (PyMuPDF never runs in the app's threads).
    `ocr_texts`: the text Windows OCR read in scans, by fingerprint (app/ocr_store.py). Raises reading.Cancelled."""
    reader = reader or reading.Reader()
    outcome = JobOutcome()
    found: list[tuple[FileToAnalyze, Path]] = []
    for file in job.files:
        path = etudes / file.rel_path
        try:
            # The file is hashed again just before sending: it may have changed since the scan.
            same = scanner.file_hash(path) == file.sha256
        except OSError as error:
            outcome.failed[file.file_id] = f"cannot read the file: {error}"
            continue
        if not same:
            outcome.changed.append(file.file_id)
        elif file.images:
            return _prepare_images(job, file, path, outcome, reader)
        else:
            found.append((file, path))
    try:
        answers = reader.texts([path for _file, path in found]) if found else []
    except reading.ReadFailed as error:
        for file, _path in found:
            outcome.failed[file.file_id] = f"cannot read the file: {error}"[:200]
        return PreparedJob(job, [], outcome)
    ready: list[tuple[FileToAnalyze, str]] = []
    for (file, _path), answer in zip(found, answers):
        if answer.get("status") != "ok":
            outcome.failed[file.file_id] = f"cannot read the file: {answer.get('detail') or answer.get('reason')}"
            continue
        text = (ocr_texts or {}).get(file.sha256, "") if answer.get("scanned") else str(answer.get("text") or "")
        if not text.strip():
            outcome.failed[file.file_id] = "no text"
            continue
        ready.append((file, text))
    return PreparedJob(job, ready, outcome)


def _prepare_images(job: Job, file: FileToAnalyze, path: Path, outcome: JobOutcome,
                    reader: reading.Reader) -> PreparedJob:
    """The image fallback: the first pages of a scan drawn as pictures (by the small reading program), in a new
    temporary folder. The AI may only read that folder (see the providers). A scan is always alone in its job."""
    folder = Path(tempfile.mkdtemp(prefix="StudyAssistant-pages-"))
    try:
        names, pages = reader.images(path, folder, min(file.images, MAX_IMAGES))
        if not names:
            raise reading.ReadFailed("the file has no page")
    except reading.Cancelled:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    except Exception as error:
        shutil.rmtree(folder, ignore_errors=True)
        outcome.failed[file.file_id] = f"cannot draw the pages: {error}"[:200]
        return PreparedJob(job, [], outcome)
    return PreparedJob(job, [(file, images_text(names, pages))], outcome, folder)


def images_text(names: list[str], pages: int) -> str:
    """What the AI reads about the page images (in the source's place)."""
    text = (f"This source is a scanned document: its pages are the picture files {names[0]} to {names[-1]}"
            f" in the working folder ({names[0]} is page 1). Read every picture with the Read tool, in order,"
            " then answer for the whole source, with the page numbers of the pictures.")
    if pages > len(names):
        text += f" Only its first {len(names)} of {pages} pages are given."
    return text


def send_job(
    prepared: PreparedJob,
    provider: Provider,
    instructions_text: str,
    schema: dict,
    log_call: Callable[[CallRecord], None],
    stop: threading.Event | None = None,
    part_done: Callable[[str, int, int, Answer], None] | None = None,
) -> JobOutcome:
    """Send the prepared texts (one or more calls) and check the answers.
    This runs in the background thread: it never uses the database. `log_call` is called after
    every call, so the window can write it in the log. P33: `stop` ("Stop" on the AI page) is looked at before each
    call, and `part_done(fingerprint, part, parts, answer)` gets each part of a long file as it arrives (the window
    keeps it at once)."""
    try:
        return _send(prepared, provider, instructions_text, schema, log_call, stop, part_done)
    finally:
        if prepared.image_folder is not None:
            # The page images are only needed for the call.
            shutil.rmtree(prepared.image_folder, ignore_errors=True)


def _send(prepared: PreparedJob, provider: Provider, instructions_text: str, schema: dict,
          log_call: Callable[[CallRecord], None], stop: threading.Event | None = None,
          part_done: Callable | None = None) -> JobOutcome:
    job, ready, outcome = prepared.job, prepared.texts, prepared.outcome
    if not ready:
        return outcome

    calls = call_sources(ready, provider.max_chars_per_call)
    # O1: a long file sent in parts keeps its finished parts when it stops in the middle (the network, the limit, a
    # bad answer): the next try sends only the missing ones. A text cut differently since then starts again.
    in_parts = len(ready) == 1 and len(calls) > 1
    done = prepared.done_parts if in_parts and prepared.done_total == len(calls) else {}
    if in_parts:
        outcome.parts_total = len(calls)
    parts: dict[int, list[Answer]] = {file.file_id: [] for file, _text in ready}
    for index, sources in enumerate(calls, start=1):
        if index in done:
            parts[ready[0][0].file_id].append(done[index])
            continue
        if stop is not None and stop.is_set():
            # P33: "Stop" between two parts (or before the first): no further call; the finished parts are kept.
            outcome.not_available = NotAvailable("cancelled")
            return outcome
        prompt = job_text(job.subject, sources)
        record = CallRecord(datetime.now().isoformat(timespec="seconds"), provider.name, len(sources), len(prompt))
        try:
            if prepared.image_folder is not None:
                # The image fallback: the AI reads the page images in their folder.
                reply = provider.extract_images(prompt, prepared.image_folder, instructions_text, schema, stop=stop)
            else:
                reply = provider.extract(prompt, instructions_text, schema, stop=stop)
            record.model, record.seconds = reply.model, round(reply.seconds, 1)
            record.tokens_in, record.tokens_out = reply.tokens_in, reply.tokens_out
            answer = check_answer(reply.data)
        except NotAvailable as error:
            # Stop here: the files stay in the queue and are sent again later.
            record.outcome, record.detail = "not_available", str(error)[:300]
            log_call(record)
            outcome.not_available = error
            return outcome
        except NoAnswer as error:
            # O2: the window decides: the first time the queue waits (like "offline"), a second time "failed".
            record.outcome, record.detail = "no_answer", str(error)[:300]
            log_call(record)
            outcome.no_answer = str(error)[:200]
            return outcome
        except BadAnswer as error:
            record.outcome, record.detail = "bad_answer", str(error)[:300]
            record.tokens_in = record.tokens_in or error.tokens_in
            record.tokens_out = record.tokens_out or error.tokens_out
            log_call(record)
            for file, _text in ready:
                outcome.failed[file.file_id] = str(error)[:200]
            return outcome
        record.outcome = "ok"
        log_call(record)
        outcome.model = reply.model
        numbers = [number for number, _label, _text in sources]
        unsure = unanswered(answer, numbers) if len(numbers) > 1 else set()
        for number, part in split_by_source(answer, numbers).items():
            file = ready[0][0] if len(ready) == 1 else ready[number - 1][0]
            if number in unsure:
                outcome.alone.append(file.file_id)
                continue
            parts[file.file_id].append(part)
            if in_parts:
                outcome.new_parts[index] = part
                if part_done is not None:
                    part_done(file.sha256, index, len(calls), part)
        if unsure:
            logger.warning("P34: %d of %d sources got no answer of their own: each is sent alone", len(unsure),
                           len(numbers))

    outcome.answers = {file_id: merge_parts(answers) for file_id, answers in parts.items()
                       if file_id not in outcome.alone}
    return outcome


def unanswered(answer: Answer, numbers: list[int]) -> set[int]:
    """P34: the sources of a call with several that did not get their own answer: no document of their own, or two
    (the instructions ask for exactly one per source). A document of a source that was not sent means the numbers
    cannot be trusted (shifted by one, say): then every source of the call. Before split_by_source(), which renumbers."""
    counts = Counter(document.source for document in answer.documents)
    if any(source not in numbers for source in counts):
        return set(numbers)
    return {number for number in numbers if counts[number] != 1}


def call_sources(texts: list[tuple[FileToAnalyze, str]], max_chars: int) -> list[list[tuple[int, str, str]]]:
    """The calls to make for these texts: for each call, its sources (number, label, text).
    One text = one or more calls (long texts in parts). Several texts = one call together."""
    if len(texts) == 1:
        file, text = texts[0]
        pieces = split_text(text, max_chars)
        return [[(1, file.label(index, len(pieces)), piece)] for index, piece in enumerate(pieces, start=1)]
    return [[(number, file.label(), text) for number, (file, text) in enumerate(texts, start=1)]]


def check_answer(data) -> Answer:
    """Check the AI's JSON against the schema, then tidy it up (ranges, dates, spaces).
    Raises BadAnswer when the form is wrong."""
    try:
        answer = Answer.model_validate(data)
    except ValidationError as error:
        raise BadAnswer(validation_problem("answer", error)) from error

    for document in answer.documents:
        document.display_title_fr = _one_line(document.display_title_fr)
        document.display_title_translated = _one_line(document.display_title_translated)

    sections = []
    for section in answer.sections:
        section.title_fr = _one_line(section.title_fr)
        if not section.title_fr:
            continue
        section.title_translated = _one_line(section.title_translated)
        section.difficulty = min(max(section.difficulty, 1), 5)
        section.est_minutes = min(max(section.est_minutes, 1), 600)
        section.start_page = section.start_page if section.start_page and section.start_page > 0 else None
        section.end_page = section.end_page if section.end_page and section.end_page > 0 else None
        if section.start_page and section.end_page and section.start_page > section.end_page:
            section.start_page, section.end_page = section.end_page, section.start_page
        section.keywords_en = _keywords(section.keywords_en)
        section.keywords_fr = _keywords(section.keywords_fr)
        sections.append(section)
    answer.sections = sections

    deadlines = []
    for deadline in answer.deadlines:
        # A deadline without a real date is useless (and maybe invented): it is dropped.
        if not _is_date(deadline.date) or not _one_line(deadline.title_fr):
            logger.info("Deadline dropped (no valid date): %r %r", deadline.title_fr, deadline.date)
            continue
        deadline.title_fr = _one_line(deadline.title_fr)
        deadline.title_translated = _one_line(deadline.title_translated)
        deadline.time = deadline.time.strip() if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", deadline.time.strip()) else ""
        deadline.source_quote = _one_line(deadline.source_quote)
        deadlines.append(deadline)
    answer.deadlines = deadlines

    for rule in answer.grading_rules:
        rule.component = _one_line(rule.component)
        rule.note = _one_line(rule.note)
        if rule.weight_percent is not None and not 0 <= rule.weight_percent <= 100:
            rule.weight_percent = None
        if rule.minimum_grade is not None and not 1 <= rule.minimum_grade <= 6:
            rule.minimum_grade = None
    answer.grading_rules = [rule for rule in answer.grading_rules if rule.component]

    for activity in answer.activities:
        activity.title_fr = _one_line(activity.title_fr)
        activity.title_translated = _one_line(activity.title_translated)
        activity.todo = _one_line(activity.todo)
        activity.date = activity.date.strip() if _is_date(activity.date) else ""
        if activity.week is not None and not 1 <= activity.week <= 60:
            activity.week = None
    answer.activities = [activity for activity in answer.activities if activity.title_fr]

    for item in answer.announced:
        item.what_fr = _one_line(item.what_fr)
        item.source_quote = _one_line(item.source_quote)
    answer.announced = [item for item in answer.announced if item.what_fr and _is_date(item.date)]
    return answer


def split_by_source(answer: Answer, numbers: list[int]) -> dict[int, Answer]:
    """Share the items of one answer out between its sources: {source number: its own Answer}.
    In each part, `source` becomes 1: the part belongs to one file only."""
    parts = {number: Answer() for number in numbers}
    for list_name in LIST_NAMES:
        for item in getattr(answer, list_name):
            if item.source in parts:
                number = item.source
            elif len(numbers) == 1:
                number = numbers[0]  # only one source: it must be this one
            else:
                logger.warning("AI item for unknown source %s dropped", item.source)
                continue
            item.source = 1
            getattr(parts[number], list_name).append(item)
    return parts


def merge_parts(answers: list[Answer]) -> Answer:
    """Join the answers for the parts of one long file into one answer, without doubles."""
    merged = Answer()
    for answer in answers:
        for list_name in LIST_NAMES:
            getattr(merged, list_name).extend(getattr(answer, list_name))
    # The first part names the document (its title page is there).
    merged.documents = merged.documents[:1]
    merged.deadlines = _unique(merged.deadlines, lambda d: (plain(d.title_fr), d.date, d.time))
    merged.activities = _unique(merged.activities, lambda a: (plain(a.title_fr), a.date, a.week))
    merged.grading_rules = _unique(merged.grading_rules, lambda r: (plain(r.component), r.weight_percent))
    merged.announced = _unique(merged.announced, lambda a: (plain(a.what_fr), a.date))
    return merged


# ----- small helpers -----

def plain(text: str) -> str:
    """Text for comparing: small letters, single spaces."""
    return " ".join(text.casefold().split())


def _one_line(text: str) -> str:
    return " ".join((text or "").split())


def _keywords(words: list[str]) -> list[str]:
    """At most 6 different keywords."""
    result: list[str] = []
    for word in words:
        word = _one_line(word)
        if word and plain(word) not in {plain(known) for known in result}:
            result.append(word)
    return result[:6]


def _is_date(text: str) -> bool:
    """True for a real calendar date written YYYY-MM-DD."""
    try:
        date.fromisoformat(text.strip())
    except ValueError:
        return False
    return len(text.strip()) == 10


def _unique(items: list, key) -> list:
    seen, result = set(), []
    for item in items:
        if key(item) not in seen:
            seen.add(key(item))
            result.append(item)
    return result
