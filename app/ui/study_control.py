"""
Runs the AI study help you ask for (Stage 8): a lecture's study pack, and section explanations.
Also "Translate existing titles" (Stage 14, app/titles.py) and K4's "what to do" for the activities
(app/activity_todo.py), which run the same way.
Every request asks first (Cancel / Later is the default answer), shows its estimate, counts in the
daily limit of AI calls, and runs in the background. Results are kept: the same request is never
sent twice by itself. O16: a request reads its files when it starts, in its own thread, through the small
reading program (app/read.py): the window never waits for a big lecture.
"""
import logging
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtWidgets import QApplication

from app import (activity_todo, analysis, analysis_store, exam_exercises, exam_help, i18n, ocr_store, old_exams,
                 own_lines, planner, practice_store, reading, study, study_store, titles)
from app.ai import catalog
from app.ai.provider import BadAnswer, NoAnswer, NotAvailable, Provider, Reply
from app.i18n import t
from app.ui.analysis_control import ACCOUNT_REASONS, MAX_STOPS, reason_text
from app.ui.ask_analysis import BIG_COST, USUAL_CHARS, again_warning, ai_name, use_lines
from app.ui.widgets import question
from app.ui.text_dialog import format_number

logger = logging.getLogger(__name__)


class NoText(Exception):
    """O16: the lecture's text, read when the request starts, is empty (or the file cannot be read): nothing is sent."""


@dataclass
class Lecture:
    """O16: a file a request reads in its own thread (no database there): its place, and the text Windows OCR read in
    it ("" for a file that is not a scan)."""

    path: Path
    ocr_text: str = ""

    def text(self, answer: dict) -> str:
        """Its text in the reading program's answer ("" when it cannot be read)."""
        if answer.get("status") != "ok":
            return ""
        return self.ocr_text if answer.get("scanned") else str(answer.get("text") or "")


def _lecture_text(lecture: Lecture, reader: reading.Reader) -> str:
    answer, = reader.texts([lecture.path])
    text = lecture.text(answer)
    if not text.strip():
        raise NoText()
    return text


def _pack_pieces(lecture: Lecture, subject: str, name: str, sections: list, firsts: dict, max_chars: int, suffix: str,
                 reader: reading.Reader) -> list[tuple[str, list[int]]]:
    """What a study pack sends, read when it starts (its thread): one text per call (Q1: a long lecture in pieces),
    each with the sections it holds."""
    return study.pack_pieces(subject, name, _lecture_text(lecture, reader), sections, max_chars, suffix, firsts)


def _part_prompt(lecture: Lecture, subject: str, name: str, title: str, pages: tuple, max_chars: int,
                 reader: reading.Reader) -> str:
    """What an explanation or a part's summary sends: its section's pages, read when it starts (its thread)."""
    return study.explain_text(subject, name, title, study.section_text(_lecture_text(lecture, reader), *pages, max_chars))


def _old_exam_prompt(exam: Lecture, correction: Lecture | None, subject: str, name: str, year: str, parts: list,
                     max_chars: int, reader: reading.Reader) -> str:
    """O13: what an old exam's analysis sends: the exam and its correction, read when it starts (its thread)."""
    answers = reader.texts([exam.path] + ([correction.path] if correction is not None else []))
    text = exam.text(answers[0])
    if not text.strip():
        raise NoText()
    other = correction.text(answers[1]) if correction is not None else ""
    return exam_help.old_exam_text(subject, name, year, parts, text, other, max_chars)


def _mock_prompt(subject: str, exam: str, forms: list[str], parts: list, model: tuple | None, lectures: list,
                 max_chars: int, reader: reading.Reader) -> str:
    """O13: what a similar exam sends: the model old exam and the covered lectures, read when it starts (its thread).
    `model`: (its name, Lecture); `lectures`: [(name, Lecture)]."""
    files = ([model] if model is not None else []) + list(lectures)
    answers = reader.texts([lecture.path for _name, lecture in files]) if files else []
    texts = [(name, lecture.text(answer)) for (name, lecture), answer in zip(files, answers)]
    model_text = texts.pop(0) if model is not None else None
    return exam_help.mock_text(subject, exam, forms, parts, model_text, texts, max_chars)


def _exercises_prompt(lecture: Lecture, model: tuple | None, subject: str, name: str, sections: list, forms: list,
                      known: list, max_chars: int, reader: reading.Reader) -> str:
    """O14: what a lecture's exercises send: the lecture and its model (an old exam or a série: (what, its name,
    Lecture)), read when it starts (its thread)."""
    answers = reader.texts([lecture.path] + ([model[2].path] if model is not None else []))
    text = lecture.text(answers[0])
    if not text.strip():
        raise NoText()
    shown = (model[0], model[1], model[2].text(answers[1])) if model is not None else None
    return exam_help.exercises_text(subject, name, sections, text, forms, shown, known, max_chars)


def _serie_prompt(serie: Lecture, lecture: tuple | None, subject: str, name: str, max_chars: int,
                  reader: reading.Reader) -> str:
    """O14: what a série's hint and solution send: the série and its lecture ((its name, its sections, Lecture)), read
    when it starts (its thread)."""
    answers = reader.texts([serie.path] + ([lecture[2].path] if lecture is not None else []))
    text = serie.text(answers[0])
    if not text.strip():
        raise NoText()
    shown = (lecture[0], lecture[1], lecture[2].text(answers[1])) if lecture is not None else None
    return exam_help.serie_text(subject, name, text, shown, max_chars)


def _todo_prompt(subject: str, items: list, sheets: dict, reader: reading.Reader) -> str:
    """K4: one subject's activities with the start of their sheets, read when it starts (its thread)."""
    texts = {}
    if sheets:
        for (key, lecture), answer in zip(sheets.items(), reader.texts([lecture.path for lecture in sheets.values()])):
            texts[key] = lecture.text(answer)[:activity_todo.SHEET_CHARS * 2]
    return activity_todo.request_text(subject, items, texts)


@dataclass
class StudyRequest:
    """One study request: what is sent, and how its answer is checked."""

    key: tuple                      # ("pack", fingerprint) or ("explain", section id, language)
    text: str
    instructions: str
    schema: dict
    check: Callable                 # the answer's JSON -> a StudyPack, or an explanation's text
    started_at: str = ""
    result: object = None
    extra: dict = field(default_factory=dict)
    # O16: `prepare(reader)` gives the text when the request starts, in its thread (its files are read then); None:
    # `text` is there already.
    prepare: Callable | None = None
    sent: bool = False              # the call was made (it counts in the log); False: stopped before
    # Q1: a study pack is made in pieces (one call each, then joined): `pieces(reader)` gives each call's text and
    # the sections it holds, `piece(number, count, held)` its (instructions, schema, check), `join(results)` the
    # result. `made` keeps the pieces made (a try again after a pause makes only the others); `calls` each call's
    # (characters, Reply or None) for the log.
    pieces: Callable | None = None
    piece: Callable | None = None
    join: Callable | None = None
    made: dict = field(default_factory=dict)
    calls: list = field(default_factory=list)
    # Q5: (the PDF, its pages) sent as pictures with an explanation; None: the text only.
    pictures: tuple | None = None
    # R4: the AI that sends it (its group's, when it starts): its answer is saved under its name.
    provider: Provider | None = None


class StudyThread(QThread):
    """Reads (O16) and sends ONE study request in the background (Q1: a long lecture's pack in several calls, one
    after the other). It never uses the database: it only sends a message."""

    request_done = Signal(object, object, object)  # (request, Reply or None, error or None)

    def __init__(self, request: StudyRequest, provider: Provider):
        super().__init__()
        self.request = request
        self.provider = provider
        self.reader = reading.Reader()   # the app closing stops it

    def run(self) -> None:
        reply, error = None, None
        try:
            if self.request.pieces is not None:
                reply = self._pieces()
            else:
                if self.request.prepare is not None:
                    self.request.text = self.request.prepare(self.reader)
                folder = self._pictures() if self.request.pictures and self.provider.supports_images else None
                try:
                    self.request.sent = True
                    if folder is not None:
                        reply = self.provider.extract_images(self.request.text, folder, self.request.instructions,
                                                             self.request.schema, purpose=purpose_of(self.request))
                    else:
                        reply = self.provider.extract(self.request.text, self.request.instructions,
                                                      self.request.schema, purpose=purpose_of(self.request))
                finally:
                    if folder is not None:
                        shutil.rmtree(folder, ignore_errors=True)   # only needed for the call
                self.request.result = self.request.check(reply.data)
        except reading.Cancelled:
            error = NotAvailable("cancelled")
        except (NotAvailable, BadAnswer, NoText, reading.ReadFailed) as problem:
            error = problem
        except Exception as problem:
            # Never let a background thread die silently.
            logger.exception("Study request failed")
            error = problem
        self.request_done.emit(self.request, reply, error)

    def _pictures(self) -> Path | None:
        """Q5: the section's pages drawn as pictures (by the small reading program) in a new temporary folder, their
        names added to the text; None when they cannot be drawn (the explanation then has its text only)."""
        path, pages = self.request.pictures
        folder = Path(tempfile.mkdtemp(prefix="StudyAssistant-pages-"))
        try:
            names, _count = self.reader.images(path, folder, len(pages), pages)
        except reading.Cancelled:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        except Exception as error:
            logger.info("Q5: the pages of %s could not be drawn (%s): the explanation has its text only", path.name,
                        error)
            names = []
        if not names:
            shutil.rmtree(folder, ignore_errors=True)
            return None
        self.request.text += study.pictures_text(names, [int(name[5:-4]) for name in names])
        return folder

    def _pieces(self) -> Reply | None:
        """Q1: each piece in its own call (the ones made before this try are kept), then the joined result."""
        request = self.request
        texts = request.pieces(self.reader)
        request.text = "\n".join(text for text, _held in texts)
        results, reply = [], None
        for number, (text, held) in enumerate(texts, start=1):
            if number not in request.made:
                instructions, schema, check = request.piece(number, len(texts), held)
                request.sent = True
                request.calls.append((len(text), None))
                reply = self.provider.extract(text, instructions, schema, purpose=purpose_of(request))
                request.calls[-1] = (len(text), reply)
                request.made[number] = check(reply.data)
            results.append(request.made[number])
        request.result = request.join(results)
        return reply


# Q2, R3: the requests of the study help (its group's model and effort: high by default) and of the old exams (an old
# exam's analysis, a similar exam: max by default); the titles and "what to do" are like the analysis.
STUDY_KINDS = ("pack", "explain", "summary", "exercises", "serie")
EXAM_KINDS = ("old_exam", "mock")
# The requests that run one after the other, and say how they ended in the small message.
LISTED_KINDS = ("translate", "todo", "old_exam", "mock")


def purpose_of_kind(kind: str) -> str:
    """Q2, R3: the purpose of a kind of request, whose group's model and effort it uses: "exam", "study" or
    "analysis"."""
    return "exam" if kind in EXAM_KINDS else "study" if kind in STUDY_KINDS else "analysis"


def purpose_of(request: StudyRequest) -> str:
    return purpose_of_kind(request.key[0])


def ask_next(parent, title: str, text: str, details: str, other: str, yes: str, no: str) -> str:
    """R4 (L4): the question past this AI's calls of today, with the next AI of My AIs: "next", "yes" or "no" (the
    default: Enter and Esc never send anything). (The tests replace this function.)"""
    return question(parent, title, text, details, [("next", other, False), ("yes", yes, True), ("no", no, False)],
                    safe="no", icon="sparkles") or "no"


def ask_first(parent, title: str, text: str, details: str, yes: str, no: str) -> bool:
    """The question before a study request. The "no" button is the default: Enter and Esc never
    send anything. Returns True only for a clear yes. (The tests replace this function.)"""
    return question(parent, title, text, details, [("yes", yes, True), ("no", no, False)], safe="no",
                    icon="sparkles") == "yes"


class StudyController(QObject):
    """Everything about asking and running study requests. The lecture page shows its state."""

    changed = Signal()                    # a request started, ended or failed: the pages refresh
    explanation_ready = Signal(int, str)  # (section id, language): the window shows it
    pack_saved = Signal()                 # O12: a study pack was saved (its formulas join the Fiche de cours)
    message = Signal(str)                 # how a translation of the titles ended (the small message)
    mock_ready = Signal(int)              # O13: a similar exam was made (its id)

    def __init__(self, conn: sqlite3.Connection, etudes: Path, analysis_control, translation_language: str,
                 window=None):
        super().__init__(window)
        self.conn = conn
        self.etudes = etudes
        # The analysis controller knows the AI, its daily limit and the calls used today.
        self.analysis = analysis_control
        self.translation_language = translation_language
        self.window = window
        self.running: dict[tuple, StudyThread] = {}
        self.translations: list[StudyRequest] = []   # the next parts of "Translate existing titles"
        self.translated = 0
        self.todo_requests: list[StudyRequest] = []   # K4: the next subjects of "Write them with AI"
        self.todos_written = 0
        self.old_exam_requests: list[StudyRequest] = []   # O13: the next old exams to analyze
        self.old_exams_done = 0
        self.asking = False
        self.product_queue: list[StudyRequest] = []   # G4: the AI page's products, one lecture at a time
        # P9: the files whose products may go over today's limit ("Continue anyway" for products made after their
        # file's analysis, H2); in this run only: after a restart they follow the limit.
        self.over_limit_files: set[int] = set()
        self.languages = lambda: ["en"]   # I5: the AI page's languages (the main window gives them)
        # The last problem, shown on the lecture page until the next request.
        self.problem = ""
        # O2: the products that got no answer in time once in this run: a second time is "failed".
        self.no_answer_seen: set[tuple] = set()
        # P34: how many times each product stopped in this run for a problem that is not about the account.
        self.stops_seen: dict[tuple, int] = {}
        # R3: the study help's model or effort could not be used: the AI page's products wait until one is changed.
        self.model_held = False
        # R10: the queue as last saved (each product's file, parts, languages, when chosen); the app is closing.
        self._saved_queue: list[tuple] | None = None
        self.closing = False
        # H5: one AI, one limit: the products wait while the analysis is paused, and go on with it.
        analysis_control.study = self
        analysis_control.resumed.connect(self.go_on)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)
        self._restore_queue()

    @property
    def provider(self) -> Provider:
        """The AI of the study help (R4: its group's; the AI page's products, a part's explanation or summary)."""
        return self.analysis.provider_for("study")

    def provider_for(self, kind: str) -> Provider:
        """R4 (L3): the AI of a kind of request ("pack", "translate", "old_exam"...): its group's."""
        return self.analysis.provider_for(purpose_of_kind(kind))

    def is_running(self, key: tuple) -> bool:
        return key in self.running

    # ----- the study pack -----

    def offer_pack(self, row) -> None:
        """A lecture page opened: the FIRST time, ask to prepare its study pack."""
        if row["document_type"] != "cours" or self.asking or self.is_running(("pack", row["sha256"])):
            return
        if study_store.pack_status(self.conn, row["sha256"], self.provider.name):
            return  # ready, or you said "Later" before
        self.make_pack(row, first_time=True)

    def make_pack(self, row, first_time: bool = False) -> None:
        """Ask, then prepare the study pack of a lecture (one AI call)."""
        key = ("pack", row["sha256"])
        if (opened := self._opening(key, row)) is None:
            return
        lecture, name = opened
        calls = self.pack_calls(row)
        if not self._ask(t("ask_pack_title"), t("ask_pack_text", name=name), self._pack_chars(row, name),
                         t("ask_pack_yes"), t("later"), self._answer_tokens(row, study.PACK_PARTS, 2), calls,
                         kind="pack"):
            if first_time:
                study_store.ask_later(self.conn, row["sha256"])  # not asked again by itself
            self.changed.emit()
            return
        # The lecture page's pack keeps its languages (its glossary in English and Arabic, as before G4).
        self._start(self._pack_request(row, lecture, list(study.PACK_PARTS), None, self.translation_language,
                                       {"parts": list(study.PACK_PARTS), "name": name, "calls": calls}))
        if self.is_running(key):
            self._made_now(row, study.PACK_PARTS)

    def _pack_request(self, row, lecture: Lecture, parts: list[str], languages: list[str] | None, translation: str,
                      extra: dict, suffix: str = "", provider: Provider | None = None) -> StudyRequest:
        """A study pack's request for these products, read when it starts (O16), in one call or (Q1) in pieces for a
        long lecture, joined after."""
        sections = study_store.sections_of(self.conn, row["id"])
        # O4: the parts to study, each with its number in the lecture's list (the questions point at it).
        chosen = [(number, section["title_fr"]) for number, section in enumerate(sections, start=1)
                  if section["for_study"]]
        firsts = {number: section["start_page"] for number, section in enumerate(sections, start=1)
                  if section["start_page"]}
        studies = self.analysis.studies()
        name = study_store.name_of(row)

        def piece(number: int, count: int, held: list[int]) -> tuple:
            return (self._own(study.pack_instructions(translation, parts, languages, studies, (number, count)), "pack"),
                    study.pack_schema(translation, parts, languages, studies, (number, count)),
                    partial(study.check_pack, section_count=len(sections),
                            numbers=held or [number for number, _title in chosen]))

        instructions, schema, check = piece(1, 1, [])
        return StudyRequest(("pack", row["sha256"]), "", instructions, schema, check, extra=extra,
                            pieces=partial(_pack_pieces, lecture, row["subject"], name, chosen, firsts,
                                           (provider or self.provider).max_chars_per_call, suffix),
                            piece=piece, join=partial(study.join_packs, languages=languages))

    def _own(self, instructions: str, kind: str) -> str:
        """Q6: the app's message, then your own lines for this kind of request (Settings)."""
        return own_lines.with_own_lines(instructions, self.analysis.settings, kind)

    def pack_calls(self, row, provider: Provider | None = None) -> int:
        """Q1: how many calls a lecture's products need (its measured text, in pieces when it is long)."""
        return study.pack_calls(_chars(row), (provider or self.provider).max_chars_per_call)

    def _answer_tokens(self, row, parts, languages: int) -> int:
        """About how long the answer is: Q1's pieces each give a few more goals and terms."""
        return study.pack_answer_tokens(row["section_count"] or 0, parts, languages) + 500 * (self.pack_calls(row) - 1)

    def _made_now(self, row, parts) -> None:
        """P33 (the user's answer): what you asked on a lecture's page is made now, so it leaves the AI page's queue
        and the products kept for the next days: it is never made twice."""
        key, made = ("pack", row["sha256"]), set(parts)
        for index in reversed(range(len(self.product_queue))):
            request = self.product_queue[index]
            if request.key != key or not made & set(request.extra.get("parts", [])):
                continue
            del self.product_queue[index]
            left = [part for part in request.extra.get("parts", []) if part not in made]
            again = (self._product(row, left, request.extra["languages"], request.extra["over_limit"],
                                   request.extra.get("asked_at", "")) if left else None)
            if again is not None:
                self.product_queue.insert(index, again)
        study_store.drop_pending_parts(self.conn, row["id"], made)
        self._save_queue()
        self.changed.emit()

    # ----- O16: the files are read when a request starts (its thread); the questions use their measured length -----

    def lecture(self, row) -> Lecture | None:
        """The file a request reads when it starts (a scan: with the text Windows OCR read in it). None when it is
        not on this PC, or the search for files measured no text in it: nothing can be sent."""
        if (_measured(row) and not row["text_chars"]) or not (self.etudes / row["rel_path"]).is_file():
            return None
        ocr_text = ocr_store.texts_for(self.conn, [row["sha256"]]).get(row["sha256"], "")
        return Lecture(self.etudes / row["rel_path"], ocr_text)

    def _pack_chars(self, row, name: str) -> int:
        """About how long a study pack's texts are (the question's estimate), without reading the lecture: the list of
        its sections in each call (Q1), and the whole lecture."""
        sections = [(number, section["title_fr"]) for number, section
                    in enumerate(study_store.sections_of(self.conn, row["id"]), start=1) if section["for_study"]]
        header = len(study.pack_text(row["subject"], name, "", sections, self.provider.max_chars_per_call))
        return header * self.pack_calls(row) + _chars(row)

    def _part_chars(self, row, name: str, section) -> int:
        """About how long an explanation's text is (its section's share of the lecture)."""
        return (len(study.explain_text(row["subject"], name, section["title_fr"], ""))
                + study.part_chars(_chars(row), section, study_store.sections_of(self.conn, row["id"]),
                                   self.provider.max_chars_per_call))

    def _no_text(self) -> None:
        self.problem = t("study_no_text")
        self.changed.emit()

    def _opening(self, key: tuple, row) -> tuple[Lecture, str] | None:
        """C3e: the start of a study request: None while a question is open or this request runs, or (said) when the
        file has no text; else (its lecture, its name)."""
        if self.asking or self.is_running(key):
            return None
        lecture = self.lecture(row)
        if lecture is None:
            self._no_text()
            return None
        return lecture, study_store.name_of(row)

    def _next_of(self, waiting: list, done_text: str, done: int) -> None:
        """C3e: one request of a list went well (the titles' translations, the activities' lines, the old exams):
        the next one starts, else the message says how many were done."""
        if waiting:
            self._start(waiting.pop(0))
        else:
            self.message.emit(t(done_text, count=done))

    def make_products(self, items: list[tuple], languages: list[str], over_limit: bool = False,
                      release: bool = True) -> None:
        """G4, "Start" on the AI page (which asked you first): for each (lecture, parts), its parts in one
        call, in these languages (none: English), one lecture after the other. P9: within today's calls, unless
        "Continue anyway" (`over_limit`). P11: products made after their file's analysis do not undo "Remind me next
        time" (`release` False)."""
        languages = languages or ["en"]
        if release:
            self.analysis.release()   # you asked again after "Remind me next time" (H5)
            self.model_held = False   # R3: ... or after a model that could not be used (the next call says again)
        for row, parts in items:
            # P33: a part that waits in the queue already, or is being made now, is not made twice.
            requests = self.product_queue + [thread.request for thread in self.running.values()]
            waiting = {part for request in requests if request.key == ("pack", row["sha256"])
                       for part in request.extra.get("parts", [])}
            request = self._product(row, [part for part in study.products_of(parts) if part not in waiting], languages,
                                    over_limit)
            if request is not None:
                self.product_queue.append(request)
        self.next_product()

    def _product(self, row, parts: list[str], languages: list[str], over_limit: bool,
                 asked_at: str = "") -> StudyRequest | None:
        """A product of the AI page's queue: these parts of one lecture in one call, read when its turn comes (O16).
        None when there is nothing to make (no parts, no text)."""
        lecture = self.lecture(row)
        if lecture is None or not parts:
            return None
        return self._pack_request(row, lecture, list(parts), languages, study.translation_for(languages),
                                  {"parts": list(parts), "name": study_store.name_of(row), "file_id": row["id"],
                                   "languages": list(languages), "over_limit": over_limit, "queued": True,
                                   "calls": self.pack_calls(row),
                                   "asked_at": asked_at or datetime.now().isoformat(timespec="seconds")},
                                  self._answered_text(row) if "questions" in parts else "")

    def _answered_text(self, row) -> str:
        """R8: questions made again: the AI sees the ones you answered (they stay) and writes others."""
        old = study_store.pack_for(self.conn, row["sha256"], self.provider.name)
        if old is None or not old.questions:
            return ""
        kept = study.keep_answered(old.questions, [], practice_store.answered(self.conn, row["sha256"]))
        return "\n" + study.known_questions_text(kept) if kept else ""

    def make_pending(self) -> None:
        """H2's products of lectures analyzed since, and P9's products kept for the next days: made now, as many as
        today's calls allow (each one call); the others stay in the database. "Continue anyway" ones all go."""
        name = self.provider.name
        if self.analysis.is_paused(name) or self.analysis.held or self.model_held:
            return
        over = study_store.pending_ready(self.conn, only=self.over_limit_files) if self.over_limit_files else []
        self.over_limit_files -= {row["id"] for row, _parts, _languages in over}
        busy = len(self.product_queue) + sum(1 for key in self.running if key[0] == "pack")
        left = self.analysis.calls_left(name) - busy
        within = study_store.pending_ready(self.conn, limit=left) if left > 0 else []
        if left <= 0 and study_store.kept_count(self.conn):
            self.analysis.limit_reached = True   # the status says they wait for the next days
        for items, over_limit in ((over, True), (within, False)):
            groups: dict[tuple, list] = {}
            for row, parts, languages in items:
                groups.setdefault(tuple(languages), []).append((row, parts))
            for languages, chosen in groups.items():
                self.make_products(chosen, list(languages), over_limit=over_limit, release=False)

    def go_on(self) -> None:
        """The waiting products go on (after a pause, a search, a product made): the queue first, then the ones kept
        in the database."""
        self.next_product()
        if not self.product_queue:
            self.make_pending()

    def model_changed(self) -> None:
        """R3: a model or an effort was changed in Settings: the products held for theirs go on (the next call says
        whether the new one can be used)."""
        if self.model_held:
            self.model_held = False
            self.problem = ""
            self.changed.emit()
            self.go_on()

    def waiting_count(self) -> int:
        """P9: the study products waiting for calls: in the queue, and kept for the next days."""
        return len(self.product_queue) + study_store.kept_count(self.conn)

    def make_again(self, row, part: str, ai: str = "") -> None:
        """I5, "Make it again" beside a product (the lecture page), and "New test" for the questions (also at the
        end of a practice session): ask with the estimate, then one AI call for this part, in the AI page's
        languages. A new version replaces the old one; new questions JOIN the old ones (the user's answer):
        the AI sees the old ones and writes different ones, and the old cards keep their review history.
        R4e: `ai` makes it (else the study help's); made last time by another AI, the question says so first."""
        key = ("pack", row["sha256"])
        if (opened := self._opening(key, row)) is None:
            return
        lecture, name = opened
        part = study.products_of([part])[0]   # O11: "introduction" or "goals" is "before"
        provider = self.analysis.choice.provider(ai) if ai else self.provider
        old = study_store.pack_for(self.conn, row["sha256"], self.provider.name)
        add = part == "questions"
        known = "\n" + study.known_questions_text(old.questions) if add and old is not None and old.questions else ""
        languages = self.languages()
        title, question_text = ((t("ask_new_test_title"), t("ask_new_test_text", name=name)) if add else
                                (t("ask_again_title"), t("ask_again_text", part=t("ai_part_" + part), name=name)))
        warning = again_warning(study_store.pack_makers(self.conn, row["sha256"]).get(part), provider)
        calls = self.pack_calls(row, provider)
        if not self._ask(title, question_text, self._pack_chars(row, name) + len(known) * calls, t("ask_again_yes"),
                         t("cancel"), self._answer_tokens(row, [part], len(languages)), calls, kind="pack",
                         ai=ai, warning=warning):
            return
        extra = {"parts": [part], "name": name, "add_questions": add, "calls": calls, "ai": ai}
        self._start(self._pack_request(row, lecture, [part], languages, study.translation_for(languages), extra, known,
                                       provider))
        if self.is_running(key):
            self._made_now(row, [part])

    def unqueue_product(self, number: int) -> None:
        """H3, "Remove" on the AI page: this waiting product is not made."""
        if 0 <= number < len(self.product_queue):
            del self.product_queue[number]
            self._save_queue()
            self.changed.emit()

    def unqueue_all(self) -> None:
        """R12, "Stop all" on the AI page: every waiting product leaves the queue, also the ones kept for the next days
        or waiting for their file's analysis; the one being made now finishes (the user's answers)."""
        self.product_queue = []
        self.over_limit_files.clear()
        study_store.drop_all_pending(self.conn)
        self._save_queue()
        self.changed.emit()

    def next_product(self) -> None:
        """The next waiting product, when the AI may be used now. P9: past today's calls (unless "Continue anyway")
        the waiting products are kept in the database for the next days (the user's answer: a restart keeps them)."""
        self._next_product()
        self._save_queue()

    def _next_product(self) -> None:
        name = self.provider.name
        if self.analysis.is_paused(name) or self.analysis.held or self.model_held or self.closing:
            return   # H5: their AI stopped (its limit...): the products wait (R3: or for their model)
        while self.product_queue and not any(key[0] == "pack" for key in self.running):
            request = self.product_queue[0]
            # Q1: a long lecture's products need all their calls (at most a whole day's).
            needed = min(request.extra.get("calls", 1), self.analysis.max_calls_of(name))
            if not request.extra.get("over_limit") and self.analysis.calls_left(name) < needed:
                self._keep_for_next_days()
                continue   # the "Continue anyway" ones still go
            self.product_queue.pop(0)
            if not self.is_running(request.key):
                self._start(request)
                return

    def _keep_for_next_days(self) -> None:
        for request in self.product_queue:
            if not request.extra.get("over_limit") and "file_id" in request.extra:
                study_store.add_pending(self.conn, request.extra["file_id"], request.extra["parts"],
                                        request.extra["languages"])
        self.product_queue = [request for request in self.product_queue if request.extra.get("over_limit")]
        self._save_queue()
        self.analysis.limit_reached = True
        self.changed.emit()

    # ----- R10: the queue kept over a quit or a restart -----

    def _save_queue(self) -> None:
        """The AI page's queue saved as it is now, the product being made first: a quit, a restart of the PC or a
        crash loses nothing. Not while the app closes: the product being made then stays saved."""
        if self.closing:
            return
        making = [thread.request for thread in self.running.values() if thread.request.extra.get("queued")]
        items = [(request.extra["file_id"], tuple(request.extra["parts"]), tuple(request.extra["languages"]),
                  request.extra.get("asked_at", "")) for request in making + self.product_queue]
        if items != self._saved_queue:
            study_store.save_queue(self.conn, items)
            self._saved_queue = items

    def _restore_queue(self) -> None:
        """At the start: the products saved in the queue when the app last closed wait again, in their order (the one
        being made then first); they go on by themselves within the day's calls (the user's answer), as the products
        kept for the next days do. One that cannot be made any more leaves the queue."""
        if not study_store.queue_saved(self.conn):
            self._saved_queue = []
            return
        for row, parts, languages, asked_at in study_store.queued_products(self.conn):
            request = self._product(row, parts, languages, False, asked_at)
            if request is not None:
                self.product_queue.append(request)
        self._save_queue()

    # ----- explanations -----

    def explain(self, row, section, language: str) -> None:
        """Show the saved explanation of a section in this language, or ask to make one."""
        if study_store.explanation_for(self.conn, section["id"], language, self.provider.name) is not None:
            self.explanation_ready.emit(section["id"], language)
            return
        self.explain_again(row, section, language)

    def explain_again(self, row, section, language: str) -> None:
        """Ask, then explain a section (one AI call); a saved explanation is replaced."""
        key = ("explain", section["id"], language)
        if (opened := self._opening(key, row)) is None:
            return
        lecture, name = opened
        question = t("ask_explain_text", section=section["title_fr"], language=t("language_" + language))
        # Q5: a PDF's part also sends its pages as pictures (its figures), when the AI reads pictures (R4f: else the
        # question says so: L6).
        pdf = row["rel_path"].lower().endswith(".pdf")
        reads = pdf and self.provider.reads_pictures("study")
        pages = study.explain_pages(section["start_page"], section["end_page"]) if reads else []
        made = study_store.makers_of(self.conn, "explanations", [section["id"]]).get(section["id"], {}).get(language)
        if not self._ask(t("ask_explain_title"), question, self._part_chars(row, name, section), t("ask_explain_yes"),
                         t("cancel"), study.EXPLANATION_ANSWER_TOKENS, 1, kind="explain", pictures=len(pages),
                         warning=again_warning(made, self.provider),
                         note=t("study_no_pictures", ai=self.provider.label) if pdf and not reads else ""):
            return
        request = StudyRequest(key, "", self._own(study.explain_instructions(language, self.analysis.studies()),
                                                  "explain"),
                               study.explain_schema(),
                               study.check_explanation, extra={"section_id": section["id"], "language": language},
                               prepare=self._part_prepare(lecture, row, name, section),
                               pictures=(lecture.path, pages) if pages else None)
        self._start(request)

    def _part_prepare(self, lecture: Lecture, row, name: str, section) -> Callable:
        return partial(_part_prompt, lecture, row["subject"], name, section["title_fr"],
                       (section["start_page"], section["end_page"]), self.provider.max_chars_per_call)

    def summarize_part(self, row, section, language: str) -> None:
        """J8, "Summary of this part" in the AI menu: ask with the estimate, then one AI call; a saved summary in
        this language is replaced."""
        key = ("summary", section["id"], language)
        if (opened := self._opening(key, row)) is None:
            return
        lecture, name = opened
        question = t("ask_part_summary_text", section=section["title_fr"], language=t("language_" + language))
        if not self._ask(t("ask_part_summary_title"), question, self._part_chars(row, name, section),
                         t("ask_part_summary_yes"), t("cancel"), study.PART_SUMMARY_ANSWER_TOKENS, 1, kind="summary"):
            return
        self._start(StudyRequest(key, "", self._own(study.part_summary_instructions(language, self.analysis.studies()),
                                                    "part_summary"),
                                 study.explain_schema(),
                                 study.check_explanation, extra={"section_id": section["id"], "language": language},
                                 prepare=self._part_prepare(lecture, row, name, section)))

    # ----- translating the titles (Stage 14) -----

    def translate_titles(self, language: str) -> None:
        """Ask, then translate every title again into this language (one or two small calls)."""
        if (self.asking or self.translations or any(key[0] == "translate" for key in self.running)
                or language not in analysis.TRANSLATION_NAMES):
            return
        found = titles.titles(self.conn)
        if not found:
            self.message.emit(t("translate_nothing"))
            return
        parts = titles.chunks(found, self.provider_for("translate").max_chars_per_call)
        prompt = "\n".join(titles.request_text(part) for part in parts)
        question = t("ask_translate_text", count=len(found), language=t("language_" + language), calls=len(parts))
        if not self._ask(t("ask_translate_title"), question, len(prompt), t("ask_translate_yes"), t("cancel"),
                         len(found) * titles.TOKENS_PER_TITLE, len(parts), kind="translate"):
            return
        self.translated = 0
        self.translations = [
            StudyRequest(("translate", language, number), titles.request_text(part),
                         self._own(titles.instructions(language, self.analysis.studies()), "titles"),
                         titles.schema(), partial(titles.check, count=len(part)), extra={"titles": part})
            for number, part in enumerate(parts)]
        self._start(self.translations.pop(0))

    # ----- what to do, for the activities there are (K4) -----

    def writing_todos(self) -> bool:
        """Is "Write them with AI" running (the Activities page's button waits)?"""
        return bool(self.todo_requests) or any(key[0] == "todo" for key in self.running)

    def write_todos(self, items: list) -> None:
        """K4, "Write them with AI" on the Activities page: ask once with the estimate, then one small call per
        subject; each activity still to do gets its line, in the translation language."""
        if self.asking or self.writing_todos():
            return
        wanted = activity_todo.missing(items)
        subjects: dict[int, list] = {}
        for item in wanted:
            subjects.setdefault(item.subject_id, []).append(item)
        requests, chars = [], 0
        for subject_id, part in subjects.items():
            sheets, sheet_chars = self._sheets(part)
            chars += len(activity_todo.request_text(part[0].subject, part, {})) + sheet_chars
            requests.append(StudyRequest(
                ("todo", subject_id), "",
                self._own(activity_todo.instructions(self.translation_language, self.analysis.studies()), "todo"),
                activity_todo.schema(),
                partial(activity_todo.check, count=len(part)), extra={"items": part},
                prepare=partial(_todo_prompt, part[0].subject, part, sheets)))
        if not requests:
            return
        question = t("ask_todo_text", count=len(wanted), calls=len(requests))
        if not self._ask(t("ask_todo_title"), question, chars, t("ask_todo_yes"), t("cancel"),
                         len(wanted) * activity_todo.TOKENS_PER_TODO, len(requests), kind="todo"):
            return
        self.todos_written = 0
        self.todo_requests = requests
        self._start(self.todo_requests.pop(0))

    def _sheets(self, items: list) -> tuple[dict, int]:
        """The activities' own sheets, read when their request starts ({item key: Lecture}), and about how much of
        them is sent."""
        sheets, chars = {}, 0
        for item in items:
            row = study_store.document(self.conn, item.statement.file_id) if item.statement is not None else None
            lecture = self.lecture(row) if row is not None else None
            if lecture is not None:
                sheets[item.key] = lecture
                chars += min(_chars(row), activity_todo.SHEET_CHARS) + len("   Its sheet starts: ")
        return sheets, chars

    # ----- the old exams (O13) -----

    def analyzing_old_exams(self) -> bool:
        """Is "Analyze" of the old exams running (the exam page's button waits)?"""
        return bool(self.old_exam_requests) or any(key[0] == "old_exam" for key in self.running)

    def analyze_old_exams(self, subject: str, exams: list) -> None:
        """O13, "Analyze" on the exam page: ask once with the estimate, then one call per old exam (with its
        correction), one after the other: each exercise, its points, its kind and the parts of this year's lectures it
        needs. `exams`: old_exams.OldExam."""
        if self.asking or self.analyzing_old_exams():
            return
        parts = old_exams.parts_of(self.conn, subject)
        numbers = {part.number: part.section_id for part in parts}
        studies, limit = self.analysis.studies(), self.provider_for("old_exam").max_chars_per_call
        requests, chars = [], 0
        for exam in exams:
            lecture = self.lecture(exam.row)
            if lecture is None:
                continue
            correction = self.lecture(exam.correction) if exam.correction is not None else None
            name = study_store.name_of(exam.row)
            header = len(exam_help.old_exam_text(subject, name, exam.year, parts, "", "", limit))
            chars += min(limit, header + _chars(exam.row) + (_chars(exam.correction) if correction else 0))
            requests.append(StudyRequest(
                ("old_exam", exam.id), "", self._own(exam_help.old_exam_instructions(studies), "old_exam"),
                exam_help.old_exam_schema(studies), partial(exam_help.check_old_exam, numbers=numbers),
                extra={"file_id": exam.id, "sha256": exam.row["sha256"],
                       "correction_sha": exam.correction["sha256"] if correction is not None else ""},
                prepare=partial(_old_exam_prompt, lecture, correction, subject, name, exam.year, parts, limit)))
        if not requests:
            self.message.emit(t("study_no_text"))
            return
        if not self._ask(t("ask_old_exams_title"), t("ask_old_exams_text", count=len(requests), subject=subject),
                         chars, t("ask_old_exams_yes"), t("cancel"),
                         exam_help.OLD_EXAM_ANSWER_TOKENS * len(requests), len(requests), kind="old_exam"):
            return
        self.old_exams_done = 0
        self.old_exam_requests = requests
        self._start(self.old_exam_requests.pop(0))

    def making_mock(self, item) -> bool:
        return self.is_running(("mock", *planner.exam_key(item)))

    def make_mock_exam(self, item, exams: list, covered: list) -> None:
        """O13, "Make a similar exam" on the exam page: ask with the estimate (and M1's warning when it is big), then
        one call: a new exam of the analyzed old exams' form on the parts the exam covers (`covered`: its lectures),
        with its solution step by step. The newest old exam is its model."""
        key = ("mock", *planner.exam_key(item))
        analyzed = [exam for exam in exams if exam.analysis is not None]
        if self.asking or self.is_running(key) or not analyzed:
            return
        parts = old_exams.parts_of(self.conn, item.subject, covered)
        place = {part.section_id: part.number for part in parts}
        forms = [line for exam in analyzed for line in exam_help.form_lines(exam.year, exam.analysis, place)]
        newest = analyzed[0]
        found = self.lecture(newest.row)
        name = study_store.name_of(newest.row) + (f" ({newest.year})" if newest.year else "")
        model = (name, found) if found is not None else None
        lectures = [(study_store.name_of(row), lecture) for row in covered
                    if (lecture := self.lecture(row)) is not None]
        if not lectures:
            self.message.emit(t("study_no_text"))
            return
        limit, studies = self.provider_for("mock").max_chars_per_call, self.analysis.studies()
        translation = study.translation_for(self.languages())
        title = f"{item.title} ({item.due_date})"
        chars = (len(exam_help.mock_text(item.subject, title, forms, parts, None, [], limit))
                 + min(exam_help.MODEL_EXAM_CHARS, _chars(analyzed[0].row) if model is not None else 0)
                 + min(exam_help.MOCK_LECTURE_CHARS, sum(_chars(row) for row in covered)))
        first = analyzed[0].analysis
        form = (t("mock_form", exercises=len(first.exercises), minutes=first.minutes) if first.minutes
                else t("exam_form_exercises", count=len(first.exercises)))
        if not self._ask(t("ask_mock_title"), t("ask_mock_text", subject=item.subject, form=form, count=len(parts),
                                                exam=item.title),
                         chars, t("ask_mock_yes"), t("cancel"), exam_help.MOCK_ANSWER_TOKENS, 1, kind="mock",
                         warn_big=True):
            return
        self._start(StudyRequest(
            key, "", self._own(exam_help.mock_instructions(translation, studies), "mock_exam"),
            exam_help.mock_schema(translation, studies),
            partial(exam_help.check_mock, numbers={part.number: part.section_id for part in parts}),
            extra={"key": planner.exam_key(item)},
            prepare=partial(_mock_prompt, item.subject, title, forms, parts, model, lectures, limit)))

    # ----- O14: exercises like the exam, a série's hint and solution -----

    def _sections(self, row) -> tuple[list, dict]:
        """A lecture's parts to study as a request lists them ((number, title), numbered in its whole list), and each
        number's section id."""
        sections = study_store.sections_of(self.conn, row["id"])
        listed = [(number, section["title_fr"]) for number, section in enumerate(sections, start=1)
                  if section["for_study"]]
        return listed, {number: section["id"] for number, section in enumerate(sections, start=1)}

    def make_exercises(self, row) -> None:
        """O14, "Make exercises" (then "More exercises") on a lecture's page: ask with the estimate, then one call: 2 to
        4 new exercises like the exam, modelled on the subject's analyzed old exams (else a série of its own), each with
        a hint, then its solution step by step and its check; the ones made before are sent, so that the new ones
        differ (the user's conditions)."""
        key = ("exercises", row["id"])
        if (opened := self._opening(key, row)) is None:
            return
        lecture, name = opened
        listed, numbers = self._sections(row)
        found = exam_exercises.model_of(self.conn, row, self.provider.name)
        forms, model, made_from, model_chars = [], None, "", 0
        if found is not None:
            made_from, model_row, analyzed = found
            place = {section_id: number for number, section_id in numbers.items()}
            forms = [line for exam in analyzed
                     for line in exam_help.form_lines(exam.year, exam.analysis, place, "another lecture's part")]
            source = self.lecture(model_row)
            if source is not None:
                year = analyzed[0].year if analyzed else ""
                model = ("old exam" if made_from == "old_exam" else "série",
                         study_store.name_of(model_row) + (f" ({year})" if year else ""), source)
                model_chars = min(exam_help.MODEL_CHARS, _chars(model_row))
        known = exam_exercises.known_statements(exam_exercises.exercises_of(self.conn, row["id"],
                                                                            exam_exercises.LECTURE, self.provider.name))
        studies, limit = self.analysis.studies(), self.provider.max_chars_per_call
        translation = study.translation_for(self.languages())
        chars = (len(exam_help.exercises_text(row["subject"], name, listed, "", forms, None, known, limit))
                 + min(exam_help.EXERCISES_LECTURE_CHARS, _chars(row)) + model_chars)
        shown = (t("exercises_model_old_exam") if made_from == "old_exam" else
                 t("exercises_model_serie", name=study_store.name_of(found[1])) if made_from == "serie"
                 else t("exercises_model_none"))
        title, text = ((t("ask_more_exercises_title"), t("ask_more_exercises_text", name=name, model=shown)) if known
                       else (t("ask_exercises_title"), t("ask_exercises_text", name=name, model=shown)))
        if not self._ask(title, text, chars, t("ask_exercises_yes"), t("cancel"), exam_help.EXERCISES_ANSWER_TOKENS, 1,
                         kind="exercises"):
            return
        self._start(StudyRequest(
            key, "", self._own(exam_help.exercises_instructions(translation, studies), "exercises"),
            exam_help.exercises_schema(translation, studies), partial(exam_help.check_exercises, numbers=numbers),
            extra={"file_id": row["id"], "kind": exam_exercises.LECTURE, "made_from": made_from},
            prepare=partial(_exercises_prompt, lecture, model, row["subject"], name, listed, forms, known, limit)))

    def help_serie(self, row) -> None:
        """O14, "Hint and solution" on the page of a série without a corrigé (its page decides, and none while a
        hand-in of it is still to come): ask with the estimate, then one call: each of its exercises with a hint, its
        solution step by step and its check, to practise. Its lecture is sent too, when the app knows it."""
        key = ("serie", row["id"])
        if (opened := self._opening(key, row)) is None:
            return
        serie, name = opened
        lecture_row = exam_exercises.lecture_of(self.conn, row)
        lecture, numbers, extra_chars = None, {}, 0
        if lecture_row is not None and (found := self.lecture(lecture_row)) is not None:
            listed, numbers = self._sections(lecture_row)
            lecture = (study_store.name_of(lecture_row), listed, found)
            extra_chars = min(exam_help.EXERCISES_LECTURE_CHARS, _chars(lecture_row))
        studies, limit = self.analysis.studies(), self.provider.max_chars_per_call
        translation = study.translation_for(self.languages())
        chars = len(exam_help.serie_text(row["subject"], name, "", None, limit)) + _chars(row) + extra_chars
        again = bool(exam_exercises.exercises_of(self.conn, row["id"], exam_exercises.SERIE, self.provider.name))
        if not self._ask(t("ask_serie_title"), t("ask_serie_again_text" if again else "ask_serie_text", name=name),
                         chars, t("ask_serie_yes"), t("cancel"), exam_help.SERIE_ANSWER_TOKENS, 1, kind="serie"):
            return
        self._start(StudyRequest(
            key, "", self._own(exam_help.serie_instructions(translation, studies), "exercises"),
            exam_help.exercises_schema(translation, studies), partial(exam_help.check_exercises, numbers=numbers),
            extra={"file_id": row["id"], "kind": exam_exercises.SERIE, "made_from": ""},
            prepare=partial(_serie_prompt, serie, lecture, row["subject"], name, limit)))

    # ----- running -----

    def _ask(self, title: str, text: str, chars: int, yes: str, no: str, answer_tokens: int, calls: int, *,
             kind: str, pictures: int = 0, warn_big: bool = False, ai: str = "", warning: str = "",
             note: str = "") -> bool:
        """The question, with the estimate (`chars`: about how long its text is) and its real number of calls. P9: past
        today's calls it says so, and its yes becomes "Send anyway" (the user's answer for a one-off request: no
        waiting for the next days). Q2, R3: the estimate counts the thinking of the effort of the request's `kind`,
        and names its model and effort; Q5: the `pictures` of pages sent with it."""
        purpose = purpose_of_kind(kind)
        # R4: its group's AI (R4e: or the one you chose), with its own calls a day.
        provider = self.analysis.choice.provider(ai) if ai else self.provider_for(kind)
        if warning:   # R4e: made last time by another AI (the user's words)
            text = f"{warning}\n\n{text}"
        # The answer of a study request is long: it is counted as it really is (not a small share).
        tokens = provider.estimate(chars, answer_tokens, purpose).tokens + pictures * provider.tokens_per_image
        name = ai_name(provider, purpose)
        limit = self.analysis.max_calls_of(provider.name)
        details = t("study_estimate_calls", calls=calls, tokens=format_number(tokens), provider=name,
                    used=self.analysis.calls_used(provider.name), limit=limit)
        if warn_big and tokens >= BIG_COST:
            # M1's warning first (O13: a similar exam reads whole lectures).
            details = t("big_cost_text", tokens=format_number(tokens), provider=name) + "\n" + details
        # R4f (L6): a heavy effort, more calls than a big service's, a free amount's note; the pictures not sent.
        usual = max(1, -(-chars // USUAL_CHARS)) if chars else calls
        details = i18n.lines(details, *use_lines(provider, purpose, calls, usual), note)
        if pictures:
            details += "\n" + t("study_with_pictures", count=pictures)
        left = self.analysis.calls_left(provider.name)
        other = ""
        if calls > left:
            details += "\n" + t("study_past_limit", calls=calls, left=left, limit=limit)
            yes = t("study_send_anyway")
            other = self.analysis.next_ai(provider.name)   # R4 (L4): the next AI, if it has the calls
            other = other if other and self.analysis.calls_left(other) >= calls else ""
        self.asking = True
        try:
            if not other:
                return ask_first(self.window, title, text, details, yes, no)
            answer = ask_next(self.window, title, text, details, t("limit_next", ai=catalog.label_of(other),
                                                                   left=self.analysis.calls_left(other)), yes, no)
        finally:
            self.asking = False
        if answer == "next":
            tomorrow = datetime.combine(date.today() + timedelta(days=1), datetime.min.time())
            self.analysis.go_on_with(provider.name, other, tomorrow)
        return answer in ("next", "yes")

    def _start(self, request: StudyRequest) -> None:
        chosen = request.extra.get("ai")   # R4e: "Make it again" with another AI
        provider = request.provider = self.analysis.choice.provider(chosen) if chosen else self.provider_for(
            request.key[0])
        if not self.analysis.may_send(provider):
            # P14: nothing goes through a login that is not your subscription: a product waits with the analysis
            # (first in line), a request of yours says why.
            if request.extra.get("queued"):
                self.product_queue.insert(0, request)
                self._save_queue()
            else:
                pause = self.analysis.pauses.get(provider.name)
                self.problem = t("study_failed", provider=provider.label,
                                 reason=reason_text(pause.reason if pause else "login", ai=provider.name))
                if request.key[0] in LISTED_KINDS:
                    self.translations, self.todo_requests, self.old_exam_requests = [], [], []
                    self.message.emit(self.problem)
            self.changed.emit()
            return
        self.problem = ""
        request.started_at = datetime.now().isoformat(timespec="seconds")
        request.sent = False
        request.calls = []   # Q1: this try's calls (the pieces made before stay in `made`)
        thread = StudyThread(request, provider)
        # Connected to a METHOD of this object (not a lambda): Qt then runs it in the window's thread.
        thread.request_done.connect(self._request_done)
        self.running[request.key] = thread
        thread.start()
        self.changed.emit()

    def _request_done(self, request: StudyRequest, reply: Reply | None, error) -> None:
        provider = request.provider or self.provider_for(request.key[0])
        thread = self.running.pop(request.key, None)
        if thread is not None:
            thread.wait()
        if request.sent:   # O16: not when its file could not be read (nothing was sent)
            self._log(request, reply, error)
        if isinstance(error, NoAnswer) and request.key[0] == "pack" and request.key not in self.no_answer_seen:
            # O2: no answer in time: the first time the product waits like when the network is gone.
            self.no_answer_seen.add(request.key)
            error = NotAvailable("no_answer", str(error))
        # R3: a model or an effort that cannot be used stops only its group's requests (never the analysis's queue).
        wrong_model = isinstance(error, NotAvailable) and error.reason == "model"
        stopped = isinstance(error, NotAvailable) and error.reason not in ("cancelled", "model")
        if error is None:
            self.analysis.keep_trying = False   # the AI answers again: a later stop asks again (H5)
        if wrong_model and request.extra.get("queued"):
            # The AI page's products wait (this one first in line) until a model or an effort is changed in Settings.
            self.product_queue.insert(0, request)
            self.model_held = True
        if stopped and request.key[0] == "pack" and self._gave_up(request.key, error):
            # P34: the third stop of this product in this run, for a problem that is not about the account: it is
            # not made (its message says why), and the others go on.
            self.problem = t("study_failed", provider=provider.label, reason=reason_text(error.reason, ai=provider.name))
            logger.warning("P34: a study product stopped %d times (%s): not made", MAX_STOPS, error.reason)
            self.changed.emit()
            self.go_on()
            return
        if stopped and request.key[0] == "pack":
            # H5: Claude's limit (or the login, the network) stops the products too: this one waits first in
            # line, and everything waits with the analysis (one pop-up for both).
            self.product_queue.insert(0, request)
            self._save_queue()
            self.analysis.pause_for(error, provider.name)
            self.changed.emit()
            return
        if stopped:
            self.analysis.pause_for(error, provider.name)   # an explanation: its message below; its AI's queues wait
        if error is None:
            model = reply.model if reply else ""
            if request.key[0] == "translate":
                self.translated += titles.save(self.conn, request.extra["titles"], request.result)
                self._next_of(self.translations, "translate_done", self.translated)
            elif request.key[0] == "todo":   # K4: one subject's activities got their line
                self.todos_written += activity_todo.save(self.conn, request.extra["items"], request.result)
                self._next_of(self.todo_requests, "todo_done", self.todos_written)
            elif request.key[0] == "pack":
                pack, parts = request.result, request.extra.get("parts")
                if parts:   # G4: the parts made now join the ones made before
                    old = study_store.pack_for(self.conn, request.key[1], provider.name)
                    if request.extra.get("add_questions") and old is not None:
                        pack.questions = old.questions + pack.questions   # I5: a new test joins the old one
                    elif "questions" in parts and old is not None:
                        # R8 (the user's answer): made again, they replace the old ones but the answered ones stay.
                        pack.questions = study.keep_answered(old.questions, pack.questions,
                                                             practice_store.answered(self.conn, request.key[1]))
                    pack = study.merge_pack(old, pack, parts)
                study_store.save_pack(self.conn, request.key[1], pack, provider.name, model, parts)
                self.pack_saved.emit()
            elif request.key[0] == "summary":   # J8: a section's summary
                study_store.save_part_summary(self.conn, request.extra["section_id"], request.extra["language"],
                                              request.result, provider.name, model)
            elif request.key[0] == "old_exam":   # O13: one old exam analyzed
                old_exams.save_analysis(self.conn, request.extra["file_id"], request.extra["sha256"],
                                        request.extra["correction_sha"], provider.name, model, request.result)
                self.old_exams_done += 1
                self._next_of(self.old_exam_requests, "old_exams_done", self.old_exams_done)
            elif request.key[0] == "mock":   # O13: a similar exam
                mock_id = old_exams.save_mock(self.conn, request.extra["key"], request.result, provider.name, model)
                self.message.emit(t("mock_done"))
                self.mock_ready.emit(mock_id)
            elif request.key[0] in ("exercises", "serie"):   # O14: a lecture's exercises, a série's hint and solution
                exam_exercises.save(self.conn, request.extra["file_id"], request.extra["kind"],
                                    request.extra["made_from"], request.result, provider.name, model)
            else:
                study_store.save_explanation(self.conn, request.extra["section_id"], request.extra["language"],
                                             request.result, provider.name, model)
                self.explanation_ready.emit(request.extra["section_id"], request.extra["language"])
        elif not (isinstance(error, NotAvailable) and error.reason == "cancelled"):
            if isinstance(error, (NoText, reading.ReadFailed)):
                self.problem = t("study_no_text")
            else:
                reason = (reason_text(error.reason, purpose_of(request), provider.name) if isinstance(error, NotAvailable)
                          else str(error))
                self.problem = t("study_failed", provider=provider.label, reason=reason)
            if request.key[0] in LISTED_KINDS:
                self.translations, self.todo_requests, self.old_exam_requests = [], [], []
                self.message.emit(self.problem)
            elif wrong_model and request.extra.get("queued"):
                self.message.emit(self.problem)   # R3: why the AI page's products wait
            logger.warning("Study request %s failed: %s", request.key[0], error)
        self.changed.emit()
        self.go_on()

    def _gave_up(self, key: tuple, problem: NotAvailable) -> bool:
        """P34: as AnalysisController._gave_up(), for one product."""
        if problem.reason in ACCOUNT_REASONS:
            return False
        self.stops_seen[key] = self.stops_seen.get(key, 0) + 1
        return self.stops_seen[key] >= MAX_STOPS

    def _log(self, request: StudyRequest, reply: Reply | None, error) -> None:
        """Every call goes into the AI call log: it counts in the daily limit like an analysis (Q1: each piece of a
        long lecture's pack is a call of its own; only the last one can have failed)."""
        if request.calls:
            for number, (chars, made) in enumerate(request.calls, start=1):
                last = number == len(request.calls)
                self._log_one(request, chars, made, error if last else None)
            return
        self._log_one(request, len(request.text), reply, error)

    def _log_one(self, request: StudyRequest, chars: int, reply: Reply | None, error) -> None:
        provider = request.provider or self.provider_for(request.key[0])
        record = analysis.CallRecord(request.started_at, provider.name, 1, chars)
        if reply is not None:
            record.model, record.seconds = reply.model, round(reply.seconds, 1)
            record.tokens_in, record.tokens_out = reply.tokens_in, reply.tokens_out
        if isinstance(error, NotAvailable):
            record.outcome = "not_available"
        elif isinstance(error, NoAnswer):
            record.outcome = "no_answer"
        elif error is not None:
            record.outcome = "bad_answer"
            record.tokens_in = record.tokens_in or getattr(error, "tokens_in", 0)
            record.tokens_out = record.tokens_out or getattr(error, "tokens_out", 0)
        else:
            record.outcome = "ok"
        record.detail = f"study {request.key[0]}" if error is None else f"study {request.key[0]}: {error}"[:300]
        analysis_store.log_call(self.conn, record)

    def shutdown(self) -> None:
        """The app is closing: stop the running readings and calls (R10: the queue stays saved as it is, and nothing
        new starts)."""
        self.closing = True
        if self.running:
            for thread in list(self.running.values()):
                thread.reader.cancel()
            for provider in self.analysis.choice.providers():
                provider.cancel()
            for thread in list(self.running.values()):
                thread.wait(5000)


def _measured(row) -> bool:
    """The search for files measured this content's text (text_chars says how long it is)."""
    keys = row.keys()
    return "text_hash" in keys and "text_chars" in keys and row["text_hash"] == row["sha256"]


def _chars(row) -> int:
    return int(row["text_chars"] or 0) if _measured(row) else 0
