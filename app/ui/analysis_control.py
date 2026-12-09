"""
Runs the AI analysis: it asks you first, then sends one job at a time in the background.

The steps:
  1. After each search for files, after_scan():
       - measures the text of new files (on this PC, no AI)
       - reuses known answers (a file whose content was already analyzed: no AI)
       - asks you about the other new or changed files: Analyze all / Choose files / Later
  2. The files you accept are "queued". The queue is saved in the database, so if you close
     the app, it continues at the next start (you already said yes to these files).
  3. start() sends one job at a time, in a background thread, within the daily call limit.
  4. When a job ends, its answers are saved, then the next job starts.
If the AI is not available (usage limit reached, not installed...), the queue stops and tries
again one hour later, at a search for files. Never in a loop. H5: at the time Claude gives instead
("resets 6:30pm"), and a pop-up asks: "Continue when it comes back" or "Remind me next time". The
study products (study_control.py) wait with it: one AI, one limit. R4: each AI of "My AIs" has its own limit, its own
calls a day and its own pause (`pauses`); the analysis uses the AI of its group (`choice`).
"""
import logging
import shutil
import sqlite3
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtWidgets import QApplication

from app import analysis, analysis_store, ocr_store, own_lines, reading, study_store
from app.ai import catalog, codex_cli, connection, keys
from app.ai.choice import AiChoice
from app.ai.connection import ClaudeState
from app.ai.provider import NotAvailable, Provider
from app.i18n import t
from app.ui.date_rows import local_date
from app.ui.widgets import question
from app.ui import ask_analysis

logger = logging.getLogger(__name__)

# After "not available", wait this long before trying again (H5: unless Claude says when it comes back).
RETRY_AFTER = timedelta(hours=1)
RETRY_OFFLINE = timedelta(minutes=15)   # the network: sooner
RESUME_MARGIN = timedelta(minutes=1)    # "Continue when it comes back": a minute after the time given
MAX_TIMER_MS = 2**31 - 1                # what a QTimer can wait (24 days)
LOGIN_CHECK_SECONDS = 15                # P14: `claude auth status` before a run's first call (the window waits)
# P34 (the user's answer): the third stop of one content in a run for a problem that is not about the account (the
# limit, the login...) makes it "failed", and the queue goes on with the others. O2 counts "no answer" itself.
MAX_STOPS = 3
ACCOUNT_REASONS = ("limit", "login", "subscription", "not_installed", "script", "cancelled", "no_answer", "model",
                   "update", "unread")
# The stops about the login, which a login read again may end; 41k: "unread", its login could not be read and you
# chose to wait.
LOGIN_REASONS = ("login", "subscription", "unread")
# R4: the AIs whose own tool is logged in (P14: read for free before a run's first call), and how.
TOOL_LOGINS = {"chatgpt": codex_cli.login_state}
# R4 (L4): the stops after which the next AI of My AIs may go on (the network: only a model on this PC).
NEXT_REASONS = ("limit", "login", "subscription", "not_installed", "script", "update", "offline", "no_answer",
                "unread")


@dataclass
class Pause:
    """H5, R4: one AI cannot be used until `until` (`exact`: the AI's own time), since `since`, because of `reason`."""

    until: datetime
    reason: str = ""
    exact: bool = False
    since: datetime | None = None


class ReadThread(QThread):
    """O16: reads the files of ONE job in the background, through the small reading program (app/read.py), just
    before they are sent. It never uses the database: it only sends a message."""

    job_read = Signal(object)   # the PreparedJob

    def __init__(self, job: analysis.Job, etudes: Path, ocr_texts: dict[str, str], reader: reading.Reader):
        super().__init__()
        self.job = job
        self.etudes = etudes
        self.ocr_texts = ocr_texts
        self.reader = reader

    def run(self) -> None:
        try:
            prepared = analysis.prepare_job(self.job, self.etudes, self.ocr_texts, self.reader)
        except reading.Cancelled:
            prepared = analysis.PreparedJob(self.job, [], analysis.JobOutcome(not_available=NotAvailable("cancelled")))
        except Exception as error:
            # Never let a background thread die silently.
            logger.exception("Reading the files of a job failed")
            prepared = analysis.PreparedJob(self.job, [], analysis.JobOutcome(
                failed={file.file_id: f"cannot read the file: {error}"[:200] for file in self.job.files}))
        self.job_read.emit(prepared)


class AnalysisThread(QThread):
    """Sends ONE prepared job in the background (its files were read just before: ReadThread).
    It never uses the database: it only sends messages (signals)."""

    call_logged = Signal(object)            # a CallRecord, after each call
    part_done = Signal(str, int, int, object)   # P33: (fingerprint, part, parts, Answer) of a long file, at once
    job_finished = Signal(object, object)   # (Job, JobOutcome)

    def __init__(self, prepared: analysis.PreparedJob, provider: Provider, instructions_text: str, schema: dict):
        super().__init__()
        self.prepared = prepared
        self.provider = provider
        self.instructions_text = instructions_text
        self.schema = schema
        self.stop = threading.Event()   # P33: "Stop" is kept: no further call of this job is sent

    def run(self) -> None:
        # This method runs in the background thread.
        self.ident = threading.get_ident()   # H3: "Stop" stops this call only
        job = self.prepared.job
        try:
            outcome = analysis.send_job(
                self.prepared, self.provider, self.instructions_text, self.schema, self.call_logged.emit,
                stop=self.stop, part_done=self.part_done.emit,
            )
        except Exception as error:
            # Never let a background thread die silently.
            logger.exception("Analysis job failed")
            outcome = analysis.JobOutcome(failed={file.file_id: f"error: {error}"[:200] for file in job.files})
        self.job_finished.emit(job, outcome)


class AnalysisController(QObject):
    """Everything about asking and running the analysis. The main window shows its state."""

    changed = Signal()             # states or results changed: the window refreshes
    # An analysis run ended (or paused) with new results: the fiches are updated ONCE, so their
    # "What changed" box shows everything the run found (not only its last call).
    results_saved = Signal()
    waiting_changed = Signal(int)  # how many files wait for your answer (tray badge)
    # G3: the AI page replaced the ask-first windows. New files are only announced; "Analyze…" of a
    # file and a download's "Choose…" open the page with these files ticked.
    new_waiting = Signal(int)
    page_requested = Signal(list)
    # H5: the AI stopped (its limit, the login, the network) while files or products wait: the pop-up asks.
    paused = Signal()
    resumed = Signal()   # ... and goes on: the study products waiting with it go on too
    notice = Signal(str)   # R4 (L4): another AI goes on in a stopped one's place, or the first one is back

    def __init__(self, conn: sqlite3.Connection, etudes: Path, settings: dict, translation_language: str,
                 provider: Provider | AiChoice, window=None):
        """`provider`: R4, the AIs of "My AIs" (AiChoice), or one provider for everything (the pretend AI, tests)."""
        super().__init__(window)
        self.conn = conn
        self.etudes = etudes
        self.choice = provider if isinstance(provider, AiChoice) else AiChoice.only(provider)
        self.translation_language = translation_language
        self.window = window  # the parent of the questions
        self.settings = settings   # config.json's "ai" group: Settings changes it in place (O5 reads it each time)
        self.max_calls = _whole_number(settings.get("max_calls_per_day"), 15)
        # P14: Claude Code's login as read for free (`claude auth status`); None: not read yet in this run. The AI
        # connection card's own checks keep it fresh (ConnectionControl).
        self.login: ClaudeState | None = None
        self.read_login = self._read_login   # the tests: their own (never the real Claude Code)
        # 41k: a login that could not be read: the question before the call, and the state you said "Send" for.
        self.ask_unread_login = self._ask_unread_login
        self.unread_ok: dict[str, ClaudeState] = {}
        # R4: the login of another AI's own tool (ChatGPT's Codex CLI), read for free like Claude's; the tests: theirs.
        self.tool_logins: dict[str, ClaudeState] = {}
        self.read_tool_login = self._read_tool_login
        self.real_calls: dict[str, int] = {}   # P9: a long file's calls once its text was read (by fingerprint)

        self.thread: ReadThread | AnalysisThread | None = None   # O16: its files are read first, then sent
        self.reader: reading.Reader | None = None      # the reading of the job now (Stop and quitting stop it)
        self.running: dict[int, str] = {}              # the job read or sent now: file id -> name
        self.offered: set[tuple[int, str]] = set()     # (file id, fingerprint) you were asked about
        self.over_limit_ids: set[int] = set()          # "Continue anyway": may go over today's limit
        self.stopped_ids: set[int] = set()   # H3: the files of a call you stopped
        # H5, R4: each AI that stopped (by its name): until when, why, since when, and whether the time is its own.
        self.pauses: dict[str, Pause] = {}
        self.job_provider: Provider | None = None   # R4: the AI of the job sent now (Settings may change meanwhile)
        # R4 (L4): the AI you chose to go on with after a stop, today ({the stopped one: (the other, the day)}): it goes
        # on by itself when the same AI stops again that day.
        self.went_on: dict[str, tuple[str, date]] = {}
        self.stand_in_timer = QTimer(self)
        self.stand_in_timer.setSingleShot(True)
        self.stand_in_timer.timeout.connect(self._stand_ins_over)
        self.keep_trying = False   # "Continue when it comes back": further stops ask nothing
        self.held = False          # "Remind me next time": nothing is sent by itself in this run
        self.study = None          # the StudyController: its products wait with the queue
        self.resume_timer = QTimer(self)
        self.resume_timer.setSingleShot(True)
        self.resume_timer.timeout.connect(self.start)
        self.limit_reached = False
        self.quiet = False    # True while another window makes its own offer
        self.asking = False   # a question is open: never two at once
        # Stage 10: once the pop-ups run (main.py), a pop-up offers the question, in the day's budget.
        self.by_popup = False
        # Files you queue in THIS run are not "left from last time".
        self.old_queue_checked = False
        # True while the start-up question about the old queue is open: nothing is sent meanwhile.
        self.resume_pending = False
        # New answers were saved in the current run (the fiches are updated when it ends).
        self.new_results = False
        # O2: the contents (fingerprints) that got no answer in time once in this run: a second time is "failed".
        self.no_answer_seen: set[str] = set()
        # P34: how many times each content's call stopped in this run for a problem that is not about the account.
        self.stops_seen: dict[str, int] = {}
        # O3: how many times answers were saved: the pages built from them (Today's plan...) follow only then.
        self.saved_results = 0

        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)

    # ----- R4: the AIs -----

    @property
    def provider(self) -> Provider:
        """The AI of the analysis (with the titles and "what to do")."""
        return self.choice.for_purpose("analysis")

    @provider.setter
    def provider(self, provider: Provider) -> None:
        self.choice = AiChoice.only(provider)

    def provider_for(self, purpose: str) -> Provider:
        """R4 (L3): the AI of a group of requests: "analysis", "study" or "exam"."""
        return self.choice.for_purpose(purpose)

    def max_calls_of(self, name: str | None = None) -> int:
        """R4: an AI's calls a day: Claude's (and the pretend AI's) `max_calls`, another AI's "calls_per_day"."""
        name = name or self.provider.name
        group = self.settings.get(name) if name in catalog.KNOWN and name != "claude" else None
        return _whole_number(group.get("calls_per_day"), 15) if isinstance(group, dict) else self.max_calls

    def _pause(self, name: str | None = None) -> Pause | None:
        return self.pauses.get(name or self.provider.name)

    @property
    def paused_until(self) -> datetime | None:
        """H5: when the analysis's AI's pause ends (None: no pause). R4: every AI's own pause is in `pauses`."""
        pause = self._pause()
        return pause.until if pause is not None else None

    # ----- the files -----

    def rows(self, file_ids: list[int] | None = None) -> list[sqlite3.Row]:
        return analysis_store.file_rows(self.conn, file_ids)

    def state(self, row) -> str:
        """The state of a file, plus "running" for the job being sent now."""
        if row["id"] in self.running:
            return "running"
        return analysis_store.state_of(row, self.provider.name)

    def waiting_rows(self, file_ids: list[int] | None = None) -> list[sqlite3.Row]:
        """New or changed files that wait for your answer. Their text is measured first (no AI)."""
        rows = self.rows(file_ids)
        if analysis_store.measure(self.conn, self.etudes, [row for row in rows if self.state(row) == "waiting"]):
            rows = self.rows(file_ids)
            # Some may now be "no text" (scans, photos): the window must show it.
            self.changed.emit()
        return [row for row in rows if self.state(row) == "waiting"]

    def queued_count(self) -> int:
        """The files in the queue, not the ones being sent now (C2b: one count; the pages ask it often)."""
        return analysis_store.queued_count(self.conn, self.running)

    def studies(self) -> analysis.Studies:
        """O5: who the AI's instructions are for (the school, the material's language, your first language)."""
        return analysis.Studies.of(self.settings)

    def calls_used(self, name: str | None = None) -> int:
        """Today's calls of one AI (R4: each its own; the analysis's AI when no name is given)."""
        return analysis_store.calls_today(self.conn, date.today(), name or self.provider.name)

    def calls_left(self, name: str | None = None) -> int:
        return max(0, self.max_calls_of(name) - self.calls_used(name))

    # ----- asking you -----

    def after_scan(self) -> None:
        """Called after each search for files (main.py)."""
        if analysis_store.reuse_known_results(self.conn, self.waiting_rows()):
            self.changed.emit()
            self.results_saved.emit()
        # Continue the queue you already accepted (after a pause, or on the next day).
        # At the first search after the start, ask first if files were left from last time.
        self.check_old_queue()
        waiting = self.waiting_rows()
        self.waiting_changed.emit(len(waiting))
        self.start()
        if self.study is not None:
            self.study.go_on()   # P9: the products kept for the next days, when calls are left again
        if not waiting or self.quiet or self.asking:
            return
        if all((row["id"], row["sha256"]) in self.offered for row in waiting):
            return  # you were already asked: the badge on the tray icon is enough
        if self.by_popup:
            return  # the pop-ups offer it (app/ui/popup_control.py)
        # Said once: the badges (the AI page's and the tray's) keep showing them.
        self.offered.update((row["id"], row["sha256"]) for row in waiting)
        self.new_waiting.emit(len(waiting))

    def ask_files(self, file_ids: list[int]) -> None:
        """"Analyze file": also for a file marked "not analyzed" or "failed". A scan that Windows
        OCR could not read gets the image question instead."""
        allowed = ("waiting", "skipped", "failed")
        analysis_store.measure(self.conn, self.etudes, self.rows(file_ids))
        rows = self.rows(file_ids)
        scans = [row for row in rows if analysis_store.needs_images(row) and self.state(row) in allowed + ("needs_images",)]
        if scans:
            self.ask_images(scans[0])
            return
        # K21: every asked file: the page ticks the ones that can be sent and says which are queued already.
        self.page_requested.emit([row["id"] for row in rows])

    def ask_images(self, row) -> None:
        """The image fallback: Windows OCR found almost no text in this scan. Ask first, then send
        at most MAX_IMAGES page images (one AI call). Cancel is the default answer."""
        if self.asking:
            return
        if not self.provider.reads_pictures("analysis"):
            # R4f (L6): said before anything is sent; a model on this PC that does not read pictures names itself.
            model = self.provider.model_for("analysis")
            text = (t("images_model_cannot", model=model or self.provider.label)
                    if catalog.KNOWN.get(self.provider.name) is not None
                    and catalog.KNOWN[self.provider.name].way == "local"
                    else t("images_not_supported", provider=self.provider.label))
            question(self.window, t("images_title"), text, "", [("ok", t("close"), True)], safe="ok")
            return
        file = analysis_store.to_analyze(row)
        self.asking = True
        try:
            send = ask_analysis.ask_images(self.window, study_store.name_of(row), file.images, row["ocr_pages"] or 1,
                                           self.provider)
        finally:
            self.asking = False
        if send:
            self.request([row])

    def request(self, rows: list) -> None:
        """You said yes to these files. If they need more calls than are left today, ask how to go on."""
        if not rows:
            return
        answer = self.ask_limit(self.calls_for(rows))
        if answer is not None:
            self.queue(rows, answer == "continue")

    def calls_for(self, rows: list) -> int:
        """P9: the calls these files need (a long file: all its parts)."""
        jobs = analysis.plan_jobs([analysis_store.to_analyze(row) for row in rows], self.provider.max_chars_per_call)
        return sum(job.calls for job in jobs)

    def ask_limit(self, needed: int, name: str | None = None) -> str | None:
        """P9: "within" (it fits in today's calls), else the question: "continue" (over today's limit), "spread" (what
        does not fit goes on by itself on the next days) or None (cancel). R4: the calls of one AI (`name`: the
        analysis's AI when not given)."""
        left = self.calls_left(name)
        if needed <= left:
            return "within"
        name = name or self.provider.name
        other = self.next_ai(name)   # R4 (L4): the next AI of My AIs, when it has calls left today
        offer = (catalog.label_of(other), self.calls_left(other)) if other and self.calls_left(other) > 0 else None
        if offer is None:   # the question of before (a test may answer it with its own four values)
            answer = ask_analysis.ask_about_limit(self.window, needed, left, self.max_calls_of(name))
        else:
            answer = ask_analysis.ask_about_limit(self.window, needed, left, self.max_calls_of(name), offer)
        if answer == "next":
            self.go_on_with(name, other, datetime.combine(date.today() + timedelta(days=1), datetime.min.time()))
            return self.ask_limit(needed, other)
        return answer

    def queue(self, rows: list, over_limit: bool = False) -> None:
        """Put these files in the queue and start."""
        # Files left from last time are asked about FIRST (only once per start).
        self.check_old_queue()
        ids = [row["id"] for row in rows]
        analysis_store.set_state(self.conn, ids, "queued")
        if over_limit:
            self.over_limit_ids.update(ids)
        self.changed.emit()
        self.release()
        self.start()

    def queue_again(self, rows: list) -> int:
        """R8: these analyzed files are analyzed again, within each day's calls (they go on by themselves on the next
        days, also after a restart); each keeps its analysis until the new one takes its place. Returns how many."""
        self.check_old_queue()
        queued = analysis_store.queue_again(self.conn, [row["id"] for row in rows])
        self.changed.emit()
        self.release()
        self.start()
        return len(queued)

    def release(self) -> None:
        """You start something again after "Remind me next time" (H5): the waiting products may go too."""
        if self.held:
            self.held = False
            self.resumed.emit()

    # ----- after a website download -----

    def offer_rows(self, subject_ids: list[int]) -> list:
        """The waiting files of these subjects, offered in the download result window."""
        return [row for row in self.waiting_rows() if row["subject_id"] in subject_ids]

    def offer_text(self, rows: list) -> str:
        return ask_analysis.estimate_text([analysis_store.to_analyze(row) for row in rows], self.provider)

    def answer_offer(self, rows: list, choice: str) -> None:
        """Your answer in the download result window: all, choose or later."""
        self.offered.update((row["id"], row["sha256"]) for row in rows)
        if choice == "all":
            self.request(self.confirmed(rows))
        elif choice == "choose":
            self.page_requested.emit([row["id"] for row in rows])
        self.waiting_changed.emit(len(self.waiting_rows()))

    def confirmed(self, rows: list) -> list:
        """The files to send after your yes ([]: none). M1: from BIG_COST tokens a warning comes first, with the
        biggest files; "Send without these" leaves them for later (and asks again while the rest is still big).
        Else several files need a second yes (a wrong click sends nothing)."""
        files = [analysis_store.to_analyze(row) for row in rows]
        warned = False
        self.left_out: set[int] = set()   # M1: the files "Send without these" left for later
        while files and ask_analysis.total_tokens(files, self.provider) >= ask_analysis.BIG_COST:
            answer = ask_analysis.ask_big_cost(self.window, files, self.provider,
                                               {row["id"]: study_store.name_of(row) for row in rows})
            if answer == "all":
                return rows
            if answer != "without":
                return []
            warned = True
            left_out = {file.file_id for file in ask_analysis.biggest(files)}
            self.left_out |= left_out
            rows = [row for row in rows if row["id"] not in left_out]
            files = [file for file in files if file.file_id not in left_out]
        if warned or len(rows) <= 1:
            return rows
        return rows if ask_analysis.confirm_analyze_all(self.window, files, self.provider) else []

    def check_old_queue(self) -> None:
        """Once, at start: files left in the queue when the app closed (for example you quit during
        an analysis) are only sent again if you say so. Cancel puts them back to "waiting"."""
        if self.old_queue_checked or self.resume_pending:
            return
        # R8: the files analyzed again go on by themselves (as the AI page's products do: R10).
        queued = [row for row in self.rows() if self.state(row) == "queued"
                  and row["analysis_note"] != analysis_store.AGAIN]
        if not queued:
            self.old_queue_checked = True
            return
        # While you read the question, a search or a website check may run: start() sends nothing
        # until you answered, and no other question opens.
        self.resume_pending = True
        self.asking = True
        try:
            keep = ask_analysis.ask_resume(self.window, len(queued))
        finally:
            self.resume_pending = False
            self.asking = False
        self.old_queue_checked = True
        if not keep:
            # Only the files of the question (not files you accepted meanwhile).
            analysis_store.set_state(self.conn, [row["id"] for row in queued], None)
            self.offered.update((row["id"], row["sha256"]) for row in queued)
            self.changed.emit()

    # ----- running -----

    def start(self) -> None:
        """Send the next job, if there is one and it is allowed now."""
        if self.thread is not None or self.resume_pending or self.held:
            return  # one call at a time, never during the start-up question, nor after "Remind me next time"
        self._end_passed_pauses()
        if self.paused_until is not None:
            return   # R4: the analysis's AI waits (another AI's pause does not stop it)
        self.limit_reached = False
        queued = {row["id"]: row for row in self.rows() if self.state(row) == "queued"}
        if not queued:
            self.over_limit_ids.clear()
            return
        files = [analysis_store.to_analyze(row) for row in queued.values()]
        job = self._job_that_fits(analysis.plan_jobs(files, self.provider.max_chars_per_call))
        if job is None:
            # P9: today's calls are used: the rest goes on by itself on the next days.
            self.limit_reached = True
            self.changed.emit()
            return
        if not self.may_send():
            return   # P14: not your subscription, or not logged in: the queue waits, the pop-up says why
        # O16: the files are read in the background by the small reading program, then sent (_job_read). Scans use
        # the text Windows OCR read in them.
        ocr_texts = ocr_store.texts_for(self.conn, [file.sha256 for file in job.files])
        self.job_provider = self.provider   # R4: this job's AI, until its outcome is saved
        self.running = {file.file_id: study_store.name_of(queued[file.file_id]) for file in job.files}
        self.reader = reading.Reader()
        self.thread = ReadThread(job, self.etudes, ocr_texts, self.reader)
        # Connected to a METHOD of this object (not a lambda): Qt then runs it in the window's thread.
        self.thread.job_read.connect(self._job_read)
        self.thread.start()
        self.changed.emit()

    def _job_read(self, prepared: analysis.PreparedJob) -> None:
        """O16: a job's files were read: send them, unless the job must wait or there is nothing to send."""
        self.thread.wait()
        self.thread, self.reader = None, None
        job = prepared.job
        provider = self.job_provider or self.provider
        stopped, self.stopped_ids = self.stopped_ids, set()   # "Stop" (H3) while its files were read
        closing = prepared.outcome.not_available is not None and not stopped
        waits = False
        if not stopped and not closing and len(prepared.texts) == 1:
            # O1: a long file that stopped in the middle goes on where it stopped.
            sha256 = prepared.texts[0][0].sha256
            prepared.done_total, prepared.done_parts = analysis_store.saved_parts(
                self.conn, sha256, provider.name, provider.max_chars_per_call, self.translation_language)
            # P9: read now, the text's real parts (cut at pages) may be more than the guess by its length. A file
            # that does not fit waits for a day with room for all its parts; another job may fit now.
            self.real_calls[sha256] = len(analysis.call_sources(prepared.texts, provider.max_chars_per_call))
            waits = not self._over(job) and not self._fits(self._calls_of(job), self.calls_left())
        if stopped or closing or waits or not prepared.texts:
            if prepared.image_folder is not None:
                shutil.rmtree(prepared.image_folder, ignore_errors=True)
            self.running = {}
            if stopped:
                analysis_store.leave_queue(self.conn, list(stopped))   # they wait again (R8: or keep their analysis)
            elif not closing and not waits:
                self._save_outcome(job, prepared.outcome)   # nothing to send (changed or unreadable files)
            self.job_provider = None
            self.changed.emit()
            if not closing:
                self.start()
            return
        self.running = {file.file_id: self.running.get(file.file_id, "") for file, _text in prepared.texts}
        self.job_provider = provider
        self.thread = AnalysisThread(
            prepared, provider,
            # Q6: your own lines for the analysis, after the app's message.
            own_lines.with_own_lines(analysis.instructions(date.today(), self.translation_language, self.studies()),
                                     self.settings, "analysis"),
            analysis.answer_schema(self.translation_language, self.studies()),
        )
        # Connected to METHODS of this object (not lambdas): Qt then runs them in the window's
        # thread, the only one allowed to use the database.
        self.thread.call_logged.connect(self._call_logged)
        self.thread.part_done.connect(self._part_done)
        self.thread.job_finished.connect(self._job_finished)
        self.thread.start()
        self.changed.emit()

    def _part_done(self, sha256: str, part: int, parts: int, answer: analysis.Answer) -> None:
        """P33: a part of a long file is kept as soon as it arrives (quitting the app later does not lose it)."""
        provider = self.job_provider or self.provider
        analysis_store.save_parts(self.conn, sha256, provider.name, provider.max_chars_per_call,
                                  self.translation_language, parts, {part: answer})

    def _job_that_fits(self, jobs: list[analysis.Job]) -> analysis.Job | None:
        """P9: the first job allowed now. A job of "Continue anyway" may go over today's limit; any other needs all
        the calls it still has (a long file: its parts not finished yet) in what is left today. A job bigger than a
        whole day's limit starts on a day with no call used yet."""
        left = self.calls_left()
        return next((job for job in jobs if self._over(job) or self._fits(self._calls_of(job), left)), None)

    def _over(self, job: analysis.Job) -> bool:
        return any(file.file_id in self.over_limit_ids for file in job.files)

    def _fits(self, calls: int, left: int) -> bool:
        limit = self.max_calls_of()
        return calls <= left or (left == limit and calls > limit)

    def _calls_of(self, job: analysis.Job) -> int:
        """The calls a job still needs: a long file's real parts once its text was read, less O1's finished ones."""
        if len(job.files) != 1:
            return job.calls
        file = job.files[0]
        calls = self.real_calls.get(file.sha256, job.calls)
        if calls > 1:
            total, parts = analysis_store.saved_parts(self.conn, file.sha256, self.provider.name,
                                                      self.provider.max_chars_per_call, self.translation_language)
            if total == calls:
                calls -= len(parts)
        return calls

    # ----- P14: Claude only through your subscription -----

    def may_send(self, provider: Provider | None = None) -> bool:
        """Before the first call of a run (and after "Try again now"), Claude Code's login is read for free (`claude
        auth status`). No login, or a login with a paid API account (Console), stops everything, and the pop-up
        says why (the user's answer: never "send anyway"). 41k: a login that cannot be read asks first (an API
        account's calls would be paid), once for that reading. R4: the same for ChatGPT's tool (`codex login
        status`): your ChatGPT account, never an API key; `provider`: the AI that sends (the analysis's when not
        given)."""
        provider = provider or self.provider
        if provider.name == "claude":
            if self.login is None:
                self.login = self.read_login()
            state = self.login
        elif provider.name in TOOL_LOGINS:
            if provider.name not in self.tool_logins:
                self.tool_logins[provider.name] = self.read_tool_login(provider)
            state = self.tool_logins[provider.name]
        elif catalog.KNOWN.get(provider.name) is not None and catalog.KNOWN[provider.name].way == "key":
            # R4b: an AI with a key: none saved stops it, like a login (the call itself says when Google refuses it).
            if not self.has_key(provider.name):
                self.pause_for(NotAvailable("login", "no key"), provider.name)
                return False
            return True
        else:
            return True
        if not state.installed:
            return True   # the call itself says so
        if state.problem:
            if self.unread_ok.get(provider.name) is state:
                return True
            known = catalog.KNOWN.get(provider.name)
            if self.ask_unread_login(known.label if known else provider.name, known.tool if known else provider.name):
                self.unread_ok[provider.name] = state
                return True
            self.pause_for(NotAvailable("unread", state.problem[:80]), provider.name)
            return False
        if not state.logged_in or not state.subscription:
            self.pause_for(NotAvailable("login" if not state.logged_in else "subscription"), provider.name)
            return False
        return True

    def _ask_unread_login(self, ai: str, tool: str) -> bool:
        """41k: Enter, Esc and x wait (never a call by a key)."""
        answer = question(self.window, t("unread_login_title", ai=ai), t("unread_login_text", ai=ai, tool=tool), "",
                          [("send", t("unread_login_send"), False), ("wait", t("unread_login_wait"), True)],
                          safe="wait")
        return answer == "send"

    def _read_login(self) -> ClaudeState:
        try:
            program = self.choice.provider("claude").program()
        except NotAvailable:
            return ClaudeState(False)
        return connection.check(program, timeout=LOGIN_CHECK_SECONDS)

    def has_key(self, name: str) -> bool:
        """R4b: whether an AI's key is saved (Windows' Credential Manager; the tests: their own)."""
        try:
            return keys.has(name)
        except keys.StoreError:
            logger.warning("The key of %s could not be read from Windows' Credential Manager", name)
            return False

    def _read_tool_login(self, provider: Provider) -> ClaudeState:
        try:
            program = provider.program()
        except NotAvailable:
            return ClaudeState(False)
        return TOOL_LOGINS[provider.name](program, timeout=LOGIN_CHECK_SECONDS)

    def tool_login_checked(self, name: str, state: ClaudeState) -> None:
        """R4: My AIs read another AI's login again: a stop for its login goes on by itself once it is right."""
        self.tool_logins[name] = state
        pause = self.pauses.get(name)
        if pause is not None and pause.reason in LOGIN_REASONS and state.logged_in and state.subscription:
            self.try_now(self.login)

    def login_checked(self, state: ClaudeState) -> None:
        """The AI connection card read the login again: a stop for the login goes on by itself once it is right."""
        self.login = state
        pause = self.pauses.get("claude")
        if pause is not None and pause.reason in LOGIN_REASONS and state.logged_in and state.subscription:
            self.try_now(state)

    def model_changed(self) -> None:
        """R3: a model or an effort was changed in Settings: a stop because the analysis's could not be used goes on
        at once (the next call says whether the new one can be used). R4: any AI's."""
        if any(pause.reason == "model" for pause in self.pauses.values()):
            self.try_now(self.login)

    def ais_changed(self) -> None:
        """R4: My AIs or the AI of a group changed in Settings: what waited for an AI no longer used may go on."""
        self.changed.emit()
        self.resumed.emit()
        self.start()

    def account_changed(self, state: ClaudeState) -> None:
        """O26: another Claude account was logged in ("Change account…"): what waited for the old account's limit
        (or its login) goes on at once with the new one."""
        self.login = state
        pause = self.pauses.get("claude")
        if pause is not None and pause.reason in ("limit", *LOGIN_REASONS):
            self.try_now(state)

    def _call_logged(self, record: analysis.CallRecord) -> None:
        analysis_store.log_call(self.conn, record)

    def _job_finished(self, job: analysis.Job, outcome: analysis.JobOutcome) -> None:
        self.thread.wait()
        self.thread = None
        self.running = {}
        stopped, self.stopped_ids = self.stopped_ids, set()
        if stopped:
            # "Stop" (H3): these files wait again instead of being sent once more (R8: or keep their analysis).
            analysis_store.leave_queue(self.conn, list(stopped))
            outcome.alone = [file_id for file_id in outcome.alone if file_id not in stopped]
        self._save_outcome(job, outcome)
        self.job_provider = None
        if outcome.answers:
            self.keep_trying = False   # the AI answers again: a later stop asks again (H5)
        self.changed.emit()
        self.new_results = self.new_results or bool(outcome.answers)
        self.start()
        if self.thread is None and self.new_results:
            # The run ended (or paused): now the fiches show everything it found.
            self.new_results = False
            self.results_saved.emit()
        self.waiting_changed.emit(len(self.waiting_rows()))

    def _save_outcome(self, job: analysis.Job, outcome: analysis.JobOutcome) -> None:
        """Save what a job gave: answers, failures, changed files, and a pause if the AI is not available."""
        files = {file.file_id: file for file in job.files}
        provider = self.job_provider or self.provider
        for file_id, answer in outcome.answers.items():
            analysis_store.save_answer(self.conn, files[file_id], answer, provider, outcome.model)
            analysis_store.forget_parts(self.conn, files[file_id].sha256)
        self.saved_results += bool(outcome.answers)
        # (O1's finished parts of a long file were kept one by one as they came: _part_done.)
        if outcome.alone:
            # P34: pages of a call with others that did not get their own answer: each is sent alone next.
            analysis_store.set_state(self.conn, outcome.alone, "queued", provider.name, analysis_store.ALONE)
        for file_id, reason in outcome.failed.items():
            analysis_store.set_failed(self.conn, [file_id], provider.name, reason)   # R8: or keeps its analysis
        if outcome.changed:
            # Changed since the last search: it is offered again after the next search.
            analysis_store.set_state(self.conn, outcome.changed, None)
        if outcome.no_answer:
            self._no_answer(job, outcome.no_answer)
        if outcome.not_available is not None and outcome.not_available.reason != "cancelled":
            if not self._gave_up([(file.file_id, file.sha256) for file in job.files], outcome.not_available):
                self.pause_for(outcome.not_available, provider.name)

    def _gave_up(self, files: list[tuple[int, str]], problem: NotAvailable) -> bool:
        """P34: a stop for a problem that is not about the account (an error of Claude's server, say), a third time
        for the same content in this run: its files are "failed" and the queue goes on with the others, no pause.
        (Two more stops in a run of 15 minutes each, so a network cut of more than half an hour can do it too.)"""
        if problem.reason in ACCOUNT_REASONS:
            return False
        failed = []
        for file_id, sha256 in files:
            self.stops_seen[sha256] = self.stops_seen.get(sha256, 0) + 1
            if self.stops_seen[sha256] >= MAX_STOPS:
                failed.append(file_id)
        if failed:
            provider = self.job_provider or self.provider
            analysis_store.set_failed(self.conn, failed, provider.name, str(problem)[:200])
            logger.warning("P34: %d file(s) stopped %d times (%s): failed", len(failed), MAX_STOPS, problem.reason)
        return bool(failed)

    def _no_answer(self, job: analysis.Job, detail: str) -> None:
        """O2: no answer in time. The first time the files stay in the queue and the AI is tried again later, like
        when the network is gone; a content that got no answer before in this run is "failed"."""
        provider = self.job_provider or self.provider
        again = [file.file_id for file in job.files if file.sha256 in self.no_answer_seen]
        if again:
            analysis_store.set_failed(self.conn, again, provider.name, detail)
        first = [file.sha256 for file in job.files if file.sha256 not in self.no_answer_seen]
        if first:
            self.no_answer_seen.update(first)
            self.pause_for(NotAvailable("no_answer", detail), provider.name)

    # ----- H5: when the AI stops (its limit, the login, the network) -----

    def pause_for(self, problem: NotAvailable, name: str | None = None) -> None:
        """The AI cannot be used now: the files and the study products wait until the next try, at the
        time Claude gives ("resets 6:30pm"), else in an hour (the network: 15 minutes). The pop-up asks
        what to do, unless you said "Continue when it comes back". R4: only that AI (`name`: the analysis's when
        not given) waits; what another AI makes goes on."""
        name = name or self.provider.name
        now = datetime.now()
        until = problem.until if problem.until is not None and problem.until > now else None
        soon = problem.reason in ("offline", "no_answer")   # the network (O2: or no answer in time): sooner
        pause = Pause(until or now + (RETRY_OFFLINE if soon else RETRY_AFTER), problem.reason, until is not None, now)
        self.pauses[name] = pause
        logger.warning("AI %s not available (%s): paused until %s", name, problem, pause.until)
        went = self.went_on.get(name)
        if went is not None and went[1] == date.today() and self.next_ai(name, problem.reason) == went[0]:
            self.go_on_with(name, went[0])   # R4 (L4): you chose it for this AI today: it goes on by itself
            return
        if self.keep_trying:
            self._plan_resume()
        else:
            self.paused.emit()

    # ----- R4 (L4): another AI goes on when one stops -----

    def next_ai(self, name: str, reason: str = "limit") -> str:
        """The AI of My AIs that may go on when `name` stops: the first of the order of use that is not stopped itself
        (the network: only a model on this PC). "": none."""
        if reason not in NEXT_REASONS:
            return ""
        for other in self.choice.listed():
            known = catalog.KNOWN.get(other)
            if other == name or other in self.pauses or known is None:
                continue
            if reason in ("offline", "no_answer") and known.way != "local":
                continue
            return other
        return ""

    def others_listed(self, name: str) -> bool:
        """Whether My AIs holds another AI than this one (else the card offers to add one: L4)."""
        return any(other != name for other in self.choice.listed())

    def go_on_with(self, name: str, other: str, until: datetime | None = None) -> None:
        """R4 (L4): `other` makes the requests of `name`'s groups until `name` comes back (its pause's time, else
        `until`), then the app goes back to it and says so (the user's answer)."""
        pause = self.pauses.get(name)
        until = until or (pause.until if pause is not None else datetime.combine(date.today() + timedelta(days=1),
                                                                                 datetime.min.time()))
        self.choice.stand_ins[name] = (other, until)
        self.went_on[name] = (other, date.today())
        self.held = False
        logger.info("AI %s goes on in the place of %s until %s", other, name, until)
        self.notice.emit(t("ai_stand_in_started", ai=catalog.label_of(other), other=catalog.label_of(name),
                           time=_when(until)))
        self._plan_stand_in_end()
        self.changed.emit()
        self.resumed.emit()
        self.start()

    def _plan_stand_in_end(self) -> None:
        if self.choice.stand_ins:
            first = min(until for _other, until in self.choice.stand_ins.values())
            wait = (first - datetime.now()).total_seconds()
            self.stand_in_timer.start(min(MAX_TIMER_MS, max(0, int(wait * 1000))))
        else:
            self.stand_in_timer.stop()

    def _stand_ins_over(self) -> None:
        """The time of a stand-in came: the first AI makes its requests again, and you are told."""
        now = datetime.now()
        ended = [(name, other) for name, (other, until) in self.choice.stand_ins.items() if now >= until]
        for name, other in ended:
            del self.choice.stand_ins[name]
            logger.info("AI %s is back (instead of %s)", name, other)
            self.notice.emit(t("ai_back", ai=catalog.label_of(name), other=catalog.label_of(other)))
        self._plan_stand_in_end()
        if ended:
            self.changed.emit()
            self.resumed.emit()
            self.start()

    def waiting_for(self, name: str) -> tuple[int, int]:
        """R4: what waits for this AI: (files to analyze, study products)."""
        files = self.queued_count() if name == self.provider.name else 0
        products = 0
        if self.study is not None and self.study.provider_for("pack").name == name:
            products = len(self.study.product_queue)
        return files, products

    def pause_info(self) -> dict | None:
        """For the pop-up: why the AI stopped, until when ("exact": Claude's own time), what waits. None when
        nothing is paused or nothing waits. R4: the AI that stopped last with something waiting for it ("ai")."""
        for name, pause in sorted(self.pauses.items(), key=lambda item: item[1].since or datetime.min, reverse=True):
            if pause.since is None:
                continue
            files, products = self.waiting_for(name)
            if files or products:
                return {"reason": pause.reason, "until": pause.until.isoformat(timespec="minutes"),
                        "exact": pause.exact, "files": files, "products": products,
                        "since": pause.since.isoformat(timespec="seconds"), "ai": name,
                        "next": self.next_ai(name, pause.reason),
                        # One provider for everything (the pretend AI, the tests) has no My AIs to add to.
                        "alone": self.choice.fixed is None and not self.others_listed(name)}
        return None

    def continue_after_pause(self) -> None:
        """"Continue when it comes back": everything goes on by itself at that time, and if the AI stops again
        before it answers, it asks nothing and tries again."""
        self.keep_trying = True
        self._plan_resume()

    def remind_next_time(self) -> None:
        """"Remind me next time": the waiting files leave the queue (the usual "files to analyze" reminder
        comes back) and nothing is sent by itself in this run until you start something again."""
        self.stop()
        self.held = True

    def _plan_resume(self) -> None:
        if self.pauses:
            first = min(pause.until for pause in self.pauses.values())
            wait = (first + RESUME_MARGIN - datetime.now()).total_seconds()
            self.resume_timer.start(min(MAX_TIMER_MS, max(0, int(wait * 1000))))

    def _end_pause(self) -> None:
        self.pauses.clear()
        self.resume_timer.stop()

    def _end_passed_pauses(self) -> None:
        """The pauses whose time came: their AI is tried again (P14: its login read again first)."""
        now = datetime.now()
        passed = [name for name, pause in self.pauses.items() if now >= pause.until]
        for name in passed:
            if self.pauses.pop(name).reason in LOGIN_REASONS:
                if name == "claude":
                    self.login = None   # P14: read again: you may have logged in meanwhile
                self.tool_logins.pop(name, None)
        if passed:
            if not self.pauses:
                self.resume_timer.stop()
            elif self.keep_trying:
                self._plan_resume()
            self.resumed.emit()

    def stop(self) -> None:
        """"Stop analysis": the job being sent now finishes; the other queued files wait again (R8: a file queued to be
        analyzed again keeps its analysis)."""
        queued = [row["id"] for row in self.rows() if self.state(row) == "queued"]
        analysis_store.leave_queue(self.conn, queued)
        self.over_limit_ids.clear()
        self._end_pause()
        self.limit_reached = self.keep_trying = False
        self.changed.emit()
        self.waiting_changed.emit(len(self.waiting_rows()))

    def stop_current(self) -> None:
        """H3, "Stop" on the AI page: only the call being sent now; its files go back to waiting and the
        queue goes on. (Small files share one call: they stop together.)"""
        if self.thread is None:
            return
        self.stopped_ids = set(self.running)
        if isinstance(self.thread, ReadThread):   # O16: its files are being read
            self.reader.cancel()
            return
        # P33: kept, so no further call of this job is sent: between two parts of a long file, or just before a call.
        self.thread.stop.set()
        if getattr(self.thread, "ident", None) is not None:
            (self.job_provider or self.provider).cancel_thread(self.thread.ident)

    def unqueue(self, file_ids: list[int]) -> None:
        """H3, "Remove": these waiting files leave the queue (they wait again, nothing is sent; R8: a file queued to be
        analyzed again keeps its analysis)."""
        queued = [row["id"] for row in self.rows(file_ids) if self.state(row) == "queued"]
        analysis_store.leave_queue(self.conn, queued)
        self.over_limit_ids.difference_update(queued)
        self.changed.emit()
        self.waiting_changed.emit(len(self.waiting_rows()))

    def try_now(self, login: ClaudeState | None = None) -> None:
        """"Try again now" on the paused line or the pop-up: after a new login the hour of waiting is not needed.
        P14: the login is read again before the next call (unless the card just read it: `login`)."""
        self._end_pause()
        self.login = login
        self.tool_logins.clear()
        self.held = False
        self.changed.emit()
        self.resumed.emit()
        self.start()

    def is_paused(self, name: str | None = None) -> bool:
        """R4: whether this AI waits (no name: whether any AI waits)."""
        return name in self.pauses if name else bool(self.pauses)

    def shutdown(self) -> None:
        """The app is closing: stop the running reading or call. Its files stay queued for the next start."""
        if self.thread is not None and self.thread.isRunning():
            if self.reader is not None:
                self.reader.cancel()
            for provider in self.choice.providers():
                provider.cancel()
            self.thread.wait(5000)

    def status_text(self) -> str:
        """One line for the main window."""
        queued = self.queued_count()
        if self.running:
            names = list(self.running.values())
            shown = names[0] if len(names) == 1 else t("names_and_more", name=names[0], count=len(names) - 1)
            return t("ai_running", provider=(self.job_provider or self.provider).label, files=shown, count=queued)
        if self.pauses:
            # R4: the analysis's AI's pause first, else the AI that stopped last.
            name = self.provider.name if self.provider.name in self.pauses else max(
                self.pauses, key=lambda key: self.pauses[key].since or datetime.min)
            pause = self.pauses[name]
            when = pause.until.strftime("%H:%M")
            if pause.until.date() != date.today():   # a weekly limit: its day too
                when = f"{local_date(pause.until.date(), 'ddd d MMM')} {when}"
            reason = reason_text(pause.reason, ai=name)
            if name == self.provider.name:
                return t("ai_paused", reason=reason, time=when, count=queued)
            return t("ai_other_paused", ai=catalog.label_of(name), reason=reason, time=when)
        products = self.study.waiting_count() if self.study is not None else 0
        limit = self.max_calls_of()
        if self.limit_reached and products:   # P9: study products kept for the next days too
            return t("ai_limit_reached_products", limit=limit, count=queued, products=products)
        if self.limit_reached and queued:
            return t("ai_limit_reached", limit=limit, count=queued)
        return t("ai_idle", provider=self.provider.label, used=self.calls_used(), limit=limit)

    def is_busy(self) -> bool:
        """True while files are being sent or wait in the queue."""
        return bool(self.running) or self.queued_count() > 0


OWN_REASONS = ("limit", "not_installed", "login", "subscription", "model", "update", "unread")   # R4: each AI's words


def _when(moment: datetime) -> str:
    """"18:30", or with its day when it is not today."""
    shown = moment.strftime("%H:%M")
    return shown if moment.date() == date.today() else f"{local_date(moment.date(), 'ddd d MMM')} {shown}"


def reason_text(reason: str, purpose: str = "analysis", ai: str = "claude") -> str:
    """Why the AI could not be used, in words; R3: "model" names its group of requests (the analysis, the study help,
    the old exams), whose model or effort Settings must change. R4: another AI than Claude (`ai`) has its own words
    for what is about it (its limit, its tool, its login)."""
    if ai in catalog.KNOWN and ai != "claude" and reason in OWN_REASONS:
        known = catalog.KNOWN[ai]
        if known.way == "key" and reason in ("login", "subscription"):
            return t("reason_key_login", ai=known.label)   # R4b: its key is missing, or refused
        if known.way == "local" and reason in ("not_installed", "model"):
            return t("reason_local_" + reason, group=t("claude_group_" + purpose))   # R4c: Ollama on this PC
        return t("reason_other_" + reason, ai=known.label, tool=known.tool, group=t("claude_group_" + purpose))
    if reason == "model":
        return t("reason_model", group=t("claude_group_" + purpose))
    return t("reason_" + reason)


def _whole_number(value, default: int) -> int:
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return default
