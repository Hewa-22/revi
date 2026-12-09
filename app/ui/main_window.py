"""
The main window, in the Stage 5b look (docs/design/reference-main-window.webp):
  - no separate title bar: the window's colours go up to its top edge (Windows 11 style)
  - a sidebar: Subjects and Files (later stages add more pages), and the AI used this week
  - Subjects: one card per subject, in its colour: how much is analyzed, and the next date found
  - Files: your course files (display names, status badges), in one card
"""
import copy
import math
import sqlite3
import time
from datetime import date, datetime
from functools import partial
from pathlib import Path, PurePosixPath
from typing import NamedTuple
from urllib.parse import urlsplit

from PySide6.QtCore import QEvent, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app import (already_studied, analysis_store, announced, cyberlearn, db, deleting, fiche, i18n, marks, ocr_store,
                 old_exams, planner, popups, practice, progress_store, study_store)
from app.ai import catalog
from app.ai.fake import FakeProvider
from app.ai.choice import AiChoice
from app.ai.provider import Provider
from app.config import DEFAULTS, settings_group
from app.i18n import t
from app.progress_store import SectionProgress
from app.scanner import ScanResult
from app.ui import motion
from app.ui.add_subject import SOURCE_BOTH, SOURCE_CYBERLEARN, AddSubjectDialog, SubjectChoice
from app.ui.ai_connection import ConnectionControl, ToolControl
from app.ui.search_box import SearchBox
from app.ui.ai_page import AiPage
from app.ui.already_studied_dialog import AlreadyStudiedDialog
from app.ui.analysis_control import AnalysisController
from app.ui.analysis_dialog import AnalysisDialog
from app.ui.calendar_control import CalendarControl
from app.ui.activities_page import ActivitiesPage
from app.ui.crawl_report import CrawlReportDialog, ExternalFilesDialog
from app.ui.cyberlearn_control import CyberlearnControl
from app.ui.deleted_dialog import DeletedDialog
from app.ui.date_rows import greeting_line, next_date_text
from app.ui.dates_control import DatesControl
from app.ui.deadlines_page import DeadlinesPage
from app.ui.exam_page import ExamPage
from app.ui.ocr_control import OcrController
from app.ui.lecture_page import EXERCISES, NOTES, LecturePage
from app.ui.login_control import LoginControl
from app.ui.marks_control import MarksControl
from app.ui.marks_page import MarksPage
from app.ui.mock_exam_page import MockExamPage
from app.ui.old_exams_dialog import OldExamsDialog, pick_files
from app.ui.settings_page import SettingsPage, ask_yes
from app.ui.practice_control import PracticeControl
from app.ui.practice_page import PracticePage
from app.ui.reader import CannotOpen, ReaderWindow
from app.ui.remake_dialog import RemakeControl
from app.ui.site_download import AnywayDownload, SiteDownloader
from app.ui.progress_control import ProgressControl
from app.ui.study_control import StudyController
from app.ui.subject_page import SubjectPage, study_time
from app.ui.text_dialog import TextDialog
from app.ui.theme import theme
from app.ui.tour import TourControl
from app.ui.tour_steps import TOURS
from app.ui.work_progress import Work, WorkRing
from app.ui.inbox_page import InboxPage
from app.ui.popup_control import PopupControl
from app.ui.toast import Toast
from app.ui.wake_watch import WakeWatch
from app.ui.today_page import TodayPage
from app.ui.widgets import (BADGE_ROLE, BadgeDelegate, Card, ClickableFrame, ElidedLabel, FlowLayout, ProgressRing,
                            RowHover, Sidebar, SubjectChip, TwoLineDelegate, done_with, hand, icon_button,
                            integrate_title_bar, page_layout, primary_button, question, scroll_body, side_margins,
                            subject_dot, to_front)
from app.web import moodle, sites
from app.web.crawler import CrawlSettings

# The pages of the sidebar.
PAGE_SUBJECTS = "subjects"
PAGE_FILES = "files"
PAGE_AI = "ai"  # G3: the AI page
NEARLY_USED = 0.8   # K26: the sidebar's AI card shows itself from this share of today's calls
NOTES_FICHE_MS = 20000   # M5: the Fiche de cours follows your notes this long after the last one was kept
REFRESH_GAP_MS = 1000    # O3: while the AI works, the window is refreshed at most about this often
FITTED_COLUMNS = (0, 2, 3, 4)   # the files table's columns as wide as their contents (the name takes the rest)
PAGE_DEADLINES = "deadlines"  # Stage 8b
PAGE_ACTIVITIES = "activities"  # Stage 8b
PAGE_PRACTICE = "practice"  # Stage 9b
PAGE_TODAY = "today"  # Stage 12b: the first item of the sidebar, shown at the start
# Pages opened from a card, not from the sidebar (Stage 8).
PAGE_SUBJECT = "subject"
PAGE_LECTURE = "lecture"
PAGE_EXAM = "exam"  # exam mode (Stage 12d)
PAGE_INBOX = "inbox"  # the pop-ups' messages (Stage 10)
PAGE_MARKS = "marks"  # Stage 15
PAGE_SETTINGS = "settings"  # Stage 14: the last item of the sidebar
PAGE_MOCK = "mock"  # O13: a similar exam, opened from exam mode
LIVE_SCAN_MS = 5000   # F2: during a download, a quiet search for files at most this often
ERROR_NOTICE_GAP = 3600   # P40: seconds between two Windows notifications of a bug (the log has every one)
# In the order the pages are added to the window.
PAGES = (PAGE_SUBJECTS, PAGE_FILES, PAGE_SUBJECT, PAGE_LECTURE, PAGE_DEADLINES, PAGE_ACTIVITIES, PAGE_PRACTICE,
         PAGE_TODAY, PAGE_EXAM, PAGE_INBOX, PAGE_MARKS, PAGE_SETTINGS, PAGE_AI, PAGE_MOCK)
# The Today page is computed again this often while it is shown: a block that began goes away.
TODAY_REFRESH_MS = 5 * 60 * 1000
# Subject cards per row.
CARDS_PER_ROW = 2


class CardData(NamedTuple):
    """What one subject card shows. The cards are only rebuilt when this changes."""

    name: str
    start_url: str
    color: int
    files: int        # files that exist
    done: int         # ... analyzed
    waiting: int      # ... waiting for your answer
    fiche_path: str   # "" while the subject has no Fiche de cours
    next_kind: str    # the next date found by the analysis ("" = none)
    next_due: str
    next_title: str
    studied: int | None = None  # % of its lectures studied (Stage 9), None = nothing to count


class MainWindow(QMainWindow):
    """The app's main window."""

    # A "signal" is like a doorbell: the window rings it when files must be searched,
    # and main.py decides what happens.
    scan_requested = Signal()
    update_badge = Signal(bool)   # an announced day waits for your Cyberlearn login (17d): the tray's mark
    # A Windows notification (the focus timer, Stage 9): main.py shows it with the tray icon.
    notification = Signal(str, str)
    # "Restart now" on the Settings page (Stage 14): main.py starts the app again.
    restart_requested = Signal()
    # 32c: hidden in the tray, a change only marks the subject cards, the files' table and the page it touches; they
    # are built when the window shows or their page opens. The tests read a hidden window's at once: conftest sets it.
    build_while_hidden = False

    def __init__(self, conn: sqlite3.Connection, etudes: Path, crawl_settings: CrawlSettings | None = None,
                 ai_settings: dict | None = None, translation_language: str = "en",
                 provider: Provider | AiChoice | None = None,
                 ocr_runner=None, planner_settings: dict | None = None,
                 config: dict | None = None, config_path: Path | None = None):
        """`provider`: the AI chosen in config.json (main.py gives it; R4: the AIs of My AIs, an AiChoice). Without one,
        the pretend AI is used: that way the tests can never call the real AI by mistake.
        `planner_settings`: "planner" in config.json (the study plan, Stage 12)."""
        super().__init__()
        self.conn = conn
        self.etudes = etudes
        # All the settings (Stage 14): main.py gives config.json's; the tests get the defaults with
        # the groups they gave. The pages share its groups, so a change on the Settings page reaches them.
        if config is None:
            config = copy.deepcopy(DEFAULTS)
            for name, group in (("ai", ai_settings), ("planner", planner_settings)):
                if group is not None:
                    config[name] = group
        self.config = config
        ai_settings, practice_settings = config["ai"], config["practice"]
        planner_settings, popup_settings, marks_settings = config["planner"], config["popups"], config["marks"]
        self._last_error_at = 0.0
        self._last_error_notified = -ERROR_NOTICE_GAP   # P40: the last Windows notification of a bug
        self.crawl_settings = crawl_settings or CrawlSettings()
        self.downloader: SiteDownloader | None = None
        self.anyway_jobs: list[AnywayDownload] = []   # O18's "Download it anyway", while they run
        self.last_renamed = 0   # K22: files the last search found renamed by their website
        self.site_work = Work(t("crawl_title"), self)   # the websites' progress, around "Check for updates now"
        self.add_dialog: AddSubjectDialog | None = None   # open while you add a subject (17c fills its courses)
        self.ask_add_subject = lambda dialog: dialog.exec() == QDialog.DialogCode.Accepted
        self.ask_already_studied = lambda dialog: dialog.exec() == QDialog.DialogCode.Accepted  # F3; tests answer it
        # "Are you sure?" before a delete button (2026-11-18); the tests replace it.
        self.confirm = lambda title, text: ask_yes(self, title, text, t("delete_yes"))
        self.show_deleted_window = lambda dialog: dialog.exec()
        # P37: why a PDF cannot open in the reader (the tests answer it).
        self.ask_reader = lambda title, text, buttons: question(self, title, text, "", buttons, safe="close")
        # The translation is shown under French titles, unless it is "none".
        self.show_translation = translation_language != "none"
        self.analysis = AnalysisController(
            conn, etudes, ai_settings or DEFAULTS["ai"], translation_language, provider or FakeProvider(), self
        )
        # O3: a job starts or ends every few seconds during a big analysis: one refresh for a burst of them.
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setSingleShot(True)
        self.refresh_timer.timeout.connect(self._refresh_gap_over)
        self._refresh_waiting = False
        self._results_seen = 0
        self.analysis.changed.connect(self._analysis_changed)
        # New AI results: the Fiche de cours of their subject is rebuilt (locally, no AI).
        self.analysis.results_saved.connect(self.update_fiches)
        # J6: the free word rule for sections no one marked (now, and after each analysis).
        study_store.mark_not_for_study(conn)
        self.analysis.results_saved.connect(partial(study_store.mark_not_for_study, conn))
        # After the marks of J6: the products of the parts to study only (O4).
        self.analysis.results_saved.connect(self._make_pending_products)
        self.analysis.waiting_changed.connect(self._show_waiting)
        self.analysis.notice.connect(self.ai_notice)   # R4 (L4): another AI goes on, or the first one is back
        # Windows text recognition (OCR) for scans and photos: free, on this PC (Stage 7).
        # main.py runs it after each search for files. `ocr_runner`: only the tests change it.
        self.ocr = OcrController(conn, etudes, self, ocr_runner)
        self.ocr.changed.connect(self.refresh)
        # Study help you ask for: a lecture's study pack, section explanations (Stage 8).
        self.study = StudyController(conn, etudes, self.analysis, translation_language, self)
        self.study.changed.connect(self._study_changed)
        self.study.explanation_ready.connect(self.show_explanation)
        self.study.pack_saved.connect(self.update_fiches)   # O12: the formulas go into the Fiche de cours
        # Your changes to dates and activities: Done, Looks right, Edit, Add, Delete (Stage 8b).
        self.dates = DatesControl(conn, etudes, self)
        self.dates.changed.connect(self._dates_changed)
        # Your progress: Mark as studied, Hard, Add time, and the focus timer (Stage 9).
        self.progress = ProgressControl(conn, self)
        self.progress.changed.connect(self._progress_changed)
        self.progress.done.connect(self._progress_done)  # the small "done" message (part D1)
        self.progress.timer.notify.connect(self.notification)
        # Practice: the study packs' questions, with spaced reviews (Stage 9b). The packs made
        # before this stage get their cards now.
        self.practice = PracticeControl(conn, self.analysis, practice_settings, self)
        self.practice.sync()
        self.practice.changed.connect(self._practice_changed)
        # Marks (Stage 15): the grades, their averages and the grade needed.
        self.marks = MarksControl(conn, marks_settings, self)
        self.marks.changed.connect(self._marks_changed)
        # The reader windows open now (one per file).
        self.readers: dict[int, ReaderWindow] = {}
        # The rows shown in the table, in the same order, and what each row shows (O3: only changed rows are written).
        self.files: list[sqlite3.Row] = []
        self._table_lines: list = []
        self._column_values: dict[int, frozenset] = {}   # O3: the values each column was last measured with
        self._table_dirty = False   # O3: the table is built when the Files page opens
        self._cards_dirty = False   # ... and the subject cards when the Subjects page opens
        self._stale_pages: set = set()   # 32c: pages that changed while the window was hidden
        # What the subject cards and the filter show now: they are only rebuilt when it changes.
        self._cards_shown = None
        self._filter_shown = None
        # Windows shows this title in the top strip, the taskbar and Alt+Tab.
        self.setWindowTitle(t("app_name"))
        self.resize(1100, 720)
        # No separate title bar: Windows draws its icon, title and 3 buttons on the app's colours.
        # The pages and the sidebar keep that strip empty themselves (see below).
        integrate_title_bar(self, add_space=False)

        # The sidebar, and the pages. In Arabic, Qt mirrors this row by itself (sidebar on the right).
        self.sidebar = Sidebar()
        self.sidebar.add_item(PAGE_TODAY, t("nav_today"), "house")
        self.sidebar.add_item(PAGE_SUBJECTS, t("nav_subjects"), "layout-grid")
        self.sidebar.add_item(PAGE_PRACTICE, t("nav_practice"), "layers")
        self.sidebar.add_item(PAGE_DEADLINES, t("nav_deadlines"), "calendar")
        self.sidebar.add_item(PAGE_ACTIVITIES, t("nav_activities"), "check")
        self.sidebar.add_item(PAGE_MARKS, t("nav_marks"), "chart-line")
        self.sidebar.add_item(PAGE_FILES, t("nav_files"), "list")
        self.sidebar.add_item(PAGE_AI, t("nav_ai"), "sparkles")
        self.sidebar.add_item(PAGE_INBOX, t("nav_inbox"), "inbox")
        self.ai_card = self._ai_card()
        self.sidebar.set_bottom(self.ai_card)
        self.sidebar.add_item(PAGE_SETTINGS, t("nav_settings"), "settings", bottom=True)
        self.sidebar.page_selected.connect(self.show_page)
        self.pages = QStackedWidget()
        self.pages.addWidget(self._subjects_page())
        self.pages.addWidget(self._files_page())
        # A subject's page and a lecture's page (Stage 8). N2: Today's and a subject's layout, kept in config.json.
        layouts = self.config.setdefault("layouts", copy.deepcopy(DEFAULTS["layouts"]))
        self.subject_page = SubjectPage(conn, self.analysis, self.show_translation, etudes=etudes,
                                        dates_control=self.dates, progress_control=self.progress,
                                        practice_control=self.practice, layouts=layouts)
        self.subject_page.document_opened.connect(self.show_document)
        self.subject_page.back_requested.connect(partial(self.show_page, PAGE_SUBJECTS))
        self.subject_page.files_requested.connect(self.show_subject_files)
        self.subject_page.section_opened.connect(self.open_section)
        self.subject_page.continue_requested.connect(self.continue_at)
        self.subject_page.practice_requested.connect(self.start_practice)
        self.lecture_page = LecturePage(conn, etudes, self.analysis, self.study, self.show_translation,
                                        progress_control=self.progress, practice_control=self.practice)
        self.lecture_page.back_requested.connect(self.show_subject)
        self.lecture_page.page_requested.connect(self.show_page)   # K3: back to Activities
        self.lecture_page.read_requested.connect(self.open_reader)
        self.lecture_page.practice_requested.connect(self.start_practice)
        # M5: a note was kept: the Fiche de cours follows a little later (not at every pause in your typing).
        self.notes_timer = QTimer(self)
        self.notes_timer.setSingleShot(True)
        self.notes_timer.setInterval(NOTES_FICHE_MS)
        self.notes_timer.timeout.connect(self.update_fiches)
        self.lecture_page.notes_changed.connect(self.notes_timer.start)
        self.pages.addWidget(self.subject_page)
        self.pages.addWidget(self.lecture_page)
        # Deadlines & Exams, and Activities (Stage 8b).
        # N4: "List | Month" on the Deadlines page and on Today's dates card, kept in config.json.
        views = self.config.setdefault("dates_view", copy.deepcopy(DEFAULTS["dates_view"]))
        self.deadlines_page = DeadlinesPage(conn, self.dates, self.show_translation, views, planner_settings)
        self.activities_page = ActivitiesPage(conn, self.dates, self.show_translation)
        self.activities_page.open_requested.connect(self.open_activity)
        self.activities_page.study = self.study   # K4: "Write them with AI"
        self.pages.addWidget(self.deadlines_page)
        self.pages.addWidget(self.activities_page)
        # Practice (Stage 9b).
        self.practice_page = PracticePage(conn, self.practice, self.study, self.show_translation)
        self.practice_page.lecture_requested.connect(self.show_lecture)
        self.practice_page.section_requested.connect(self.open_section)
        self.pages.addWidget(self.practice_page)
        # Today (Stage 12b): the plan of the day, where you stopped, the next dates.
        behind = self.config.setdefault("behind", copy.deepcopy(DEFAULTS["behind"]))
        self.today_page = TodayPage(conn, self.progress, self.practice, planner_settings, views, layouts,
                                    behind=behind)
        self.today_page.day_requested.connect(self.show_dates_day)
        # K8: an activity shows the next time the plan gives its sheet (the next 14 days).
        self.activities_page.plan_maker = lambda: planner.make_plan(
            self.conn, self.today_page.config, date.today(), datetime.now().time().replace(second=0, microsecond=0),
            days=14, provider=self.today_page.provider)
        self.today_page.subject_requested.connect(self.show_subject)
        self.today_page.continue_requested.connect(self.continue_at)
        self.today_page.practice_requested.connect(self.start_practice)
        self.today_page.reviews_requested.connect(partial(self.show_page, PAGE_PRACTICE))
        self.today_page.dates_requested.connect(partial(self.show_page, PAGE_DEADLINES))
        self.today_page.add_subject_requested.connect(self.add_subject)
        self.today_page.done.connect(self.show_done)
        self.subject_page.plan_changed.connect(self._refresh_today)
        self.pages.addWidget(self.today_page)
        self.today_timer = QTimer(self)
        self.today_timer.timeout.connect(self._today_tick)
        self.today_timer.start(TODAY_REFRESH_MS)
        # Exam mode (Stage 12d): from an exam's row, a card on Today, the subject header's date tag.
        self.exam_page = ExamPage(conn, self.today_page.config)
        self.exam_page.marks_control = self.marks
        self._before_exam = PAGE_TODAY  # the page "← Back" goes to
        self.exam_page.back_requested.connect(self._back_from_exam)
        self.exam_page.continue_requested.connect(self.continue_at)
        self.exam_page.document_requested.connect(self.show_document)
        self.exam_page.block_clicked.connect(self.today_page.show_block)
        # O13: the old exams: "Add old exams…" (also on a subject's "Exams" card), their analysis, the similar exams.
        self.exam_page.study = self.study
        self.exam_page.add_old_requested.connect(self.add_old_exams)
        self.exam_page.mock_requested.connect(self.show_mock)
        self.exam_page.exercises_requested.connect(self.show_exercises)   # O14
        self.lecture_page.document_requested.connect(self.show_document)  # O14: a série's own corrigé
        self.subject_page.old_exams_requested.connect(self.add_old_exams)
        self.pick_old_exams = partial(pick_files, self)   # the tests replace them: the files, and the window's answer
        self.ask_old_exams = lambda dialog: dialog.exec() == QDialog.DialogCode.Accepted
        self.today_page.document_requested.connect(self.show_document)
        self.today_page.date_done.connect(self.dates.set_done)  # H4: "done" on Today's dates
        self.today_page.exam_requested.connect(self.show_exam)
        self.deadlines_page.exam_requested.connect(self.show_exam)
        self.deadlines_page.done.connect(self.show_done)   # M6: the calendar file was saved
        self.subject_page.exam_requested.connect(self.show_exam)
        self.subject_page.delete_requested.connect(self.delete_subject)
        self.subject_page.already_requested.connect(lambda name: self.show_already_studied([name]))
        self.subject_page.file_delete_requested.connect(self.delete_file)
        self.pages.addWidget(self.exam_page)
        # The Cyberlearn login (17b): its session stays in memory; a pop-up reminds you to log in.
        self.login = LoginControl(conn, self.config, self)
        self.login.message.connect(self.show_done)
        self.login.changed.connect(self._login_changed)
        # Pop-ups and their Inbox (Stage 10). main.py starts the checks (self.popups.start()).
        self.popups = PopupControl(conn, self.dates, self.analysis, self.today_page.config, popup_settings, self)
        self.popups.login = self.login
        self.popups.marks = self.marks   # O15: "What was your mark?"
        self.popups.marks_requested.connect(self._popup_marks)
        self.popups.message.connect(self.show_done)
        self.popups.login_requested.connect(self._popup_login)
        self.popups.update_requested.connect(self._popup_update)
        self.popups.changed.connect(self._popups_changed)
        self.popups.plan_changed.connect(self._refresh_today)
        self.popups.dates_requested.connect(self._popup_dates)
        self.popups.exam_requested.connect(self._popup_exam)
        self.popups.continue_requested.connect(self._popup_continue)
        self.popups.section_requested.connect(self._popup_section)
        self.popups.week_requested.connect(self._popup_week)
        self.popups.block_requested.connect(self.today_page.start_block)
        self.popups.page_requested.connect(self._popup_page)
        self.analysis.paused.connect(self.popups.check_now)   # H5: Claude stopped: its card at once
        self.popups.subject_requested.connect(self._popup_subject)
        self.inbox_page = InboxPage(conn, self.popups)
        self.pages.addWidget(self.inbox_page)
        # Marks (Stage 15): every subject's card; a card's name opens the subject's page.
        self.marks_page = MarksPage(self.marks)
        self.marks_page.subject_requested.connect(self.show_subject)
        self.pages.addWidget(self.marks_page)
        # Q10: the automatic checks of the internet wait a few minutes after the PC woke (main.py starts it).
        self.wake = WakeWatch(self)
        # The Cyberlearn calendar (17a): read every 6 hours (main.py's timer), its dates join the others.
        self.calendar = CalendarControl(conn, self.config, self)
        self.calendar.waiting = self.wake.waiting
        self.calendar.changed.connect(self._calendar_changed)
        self.calendar.message.connect(self.show_done)
        # "Download from Cyberlearn" (17c): your courses' files, with the login's session.
        self.cyberlearn = CyberlearnControl(conn, etudes, self.crawl_settings, self.login, self,
                                            moodle.pause_of(self.config.get("cyberlearn")))
        self.cyberlearn.finished.connect(self._cyberlearn_downloaded)
        self.cyberlearn.message.connect(self.show_done)
        self.cyberlearn.anyway_finished.connect(self._anyway_done)
        self.cyberlearn.courses_changed.connect(self._cyberlearn_courses)
        self.cyberlearn.courses_ended.connect(self._cyberlearn_courses_ended)
        self.cyberlearn.settings_requested.connect(self._cyberlearn_settings)
        self.show_report = lambda dialog: dialog.exec()   # the tests replace it (they answer the window)
        # The fix round, F2: the downloads' progress goes around their buttons (no window), and what they
        # download shows during the download (a quiet search for files, at most every few seconds).
        self.update_ring = WorkRing(self.update_button, self.site_work)
        self.update_ring.opened.connect(self._site_details_opened)
        self.cyberlearn_ring = WorkRing(self.cyberlearn_button, self.cyberlearn.work)
        self.live_scan_timer = QTimer(self)
        self.live_scan_timer.setSingleShot(True)
        self.live_scan_timer.setInterval(LIVE_SCAN_MS)
        self.live_scan_timer.timeout.connect(self._live_scan)
        for work in (self.site_work, self.cyberlearn.work):
            work.changed.connect(self._work_changed)
        # Settings (Stage 14) and the switches of Stage 16.
        self.connection = ConnectionControl(self.analysis, self)   # L1: Claude Code's state, for free
        # P14: read once at the start, in the background, so the run's first call need not wait for it. Once the
        # window is built (the tests put their own reader first).
        QTimer.singleShot(0, self.connection, self.connection.check)
        self.popups.claude_login_requested.connect(self.connection.log_in)
        self.popups.claude_change_requested.connect(self.connection.change_account)
        self.tools = ToolControl(self.analysis, self)   # R4: the other AIs' own tools (ChatGPT's Codex CLI)
        self.popups.tool_login_requested.connect(self.tools.log_in)
        self.popups.tool_change_requested.connect(self.tools.change_account)
        self.settings_page = SettingsPage(conn, self.config, config_path, calendar=self.calendar, login=self.login,
                                          cyberlearn=self.cyberlearn, connection=self.connection, tools=self.tools)
        self.settings_page.changed.connect(self._setting_changed)
        self.today_page.keep = self.deadlines_page.keep = self.settings_page.keep   # N4: "List | Month"
        self.today_page.layout_editor.keep = self.subject_page.layout_editor.keep = self.settings_page.keep   # N2
        self.settings_page.new_subject_requested.connect(self.add_subject_for_course)
        self.settings_page.saved.connect(self.show_done)
        self.settings_page.restart_requested.connect(self.restart_requested)
        self.study.message.connect(self.show_done)
        self.pages.addWidget(self.settings_page)
        self.ai_page = AiPage(self.analysis, self.study, self.config, self.settings_page.store)
        self.study.languages = self.ai_page.chosen_languages   # I5: "Make it again" uses the AI page's languages
        self.pages.addWidget(self.ai_page)
        # R8: "Make everything again…" (Settings): its window, the copy of the database, then the AI page's queue.
        self.remake = RemakeControl(conn, self.analysis, self.study, self)
        self.settings_page.remake_requested.connect(self.remake.open)
        self.remake.done.connect(self.show_done)
        # O13: a similar exam's page ("← Back" returns to its exam).
        self.mock_page = MockExamPage(conn)
        self.mock_page.show_translation = self.show_translation
        self.mock_page.back_requested.connect(partial(self.show_page, PAGE_EXAM))
        self.mock_page.hard_requested.connect(self._mock_hard)
        self.mock_page.done.connect(self.show_done)
        self.study.mock_ready.connect(self._mock_ready)
        self.pages.addWidget(self.mock_page)
        self.analysis.page_requested.connect(self.show_ai_page)
        self.ai_page.section_requested.connect(self.ai_section)   # K10, a lecture's tools on the AI page
        self.analysis.changed.connect(self._show_ai_count)        # K23: the queue's count beside "AI"
        self.study.changed.connect(self._show_ai_count)
        self.analysis.new_waiting.connect(lambda count: self.show_done(t("ai_new_files", count=count)))
        self._page_shown = PAGE_TODAY
        # The pages start under the strip where Windows draws the title and the 3 buttons.
        content = QVBoxLayout()
        content.setContentsMargins(0, theme.size("titlebar-height"), 0, 0)
        content.addWidget(self.pages)
        central = QWidget()
        row = QHBoxLayout(central)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.sidebar)
        row.addLayout(content, stretch=1)
        self.setCentralWidget(central)
        # The small "done" message, at the bottom of the pages (part D1): see show_done().
        self.toast = Toast(self.pages)
        # M4: the quick search at the top of the sidebar; Ctrl+F puts the cursor in it.
        self.search_box = SearchBox(conn)
        self.search_box.chosen.connect(self.open_hit)
        self.sidebar.set_top(self.search_box)
        find_key = QShortcut(QKeySequence(QKeySequence.StandardKey.Find), self)
        find_key.activated.connect(self.focus_search)
        self.dates.undoable.connect(self.offer_undo)   # M3
        self.today_page.undoable.connect(self.toast.show_message)   # R7: "Done" and "Hide" of "You are behind"
        self.today_page.plan_changed.connect(self.lecture_page.refresh)   # R7: "Do not plan it" shows on its page
        self.lecture_page.planned_again.connect(self._planned_again)
        undo_key = QShortcut(QKeySequence(QKeySequence.StandardKey.Undo), self)
        undo_key.activated.connect(self.toast.undo_now)

        # V6 (Revi): a page's tour the first time it opens; its "?" shows it again ("Take the tour again").
        tours = self.config.setdefault("tours", copy.deepcopy(DEFAULTS["tours"]))
        self.tours = TourControl(self, tours, TOURS, self.shown_page)
        self.tours.keep = self.settings_page.keep
        self.pages.currentChanged.connect(self._page_opened)
        for key in TOURS:
            for button in self.pages.widget(PAGES.index(key)).findChildren(QPushButton, "page_help"):
                button.tour = partial(self.tours.replay, key)

        self.show_page(PAGE_TODAY)
        self.refresh()
        # Light <-> dark: redraw what was painted with the old colours (the subject dots).
        theme.current().changed.connect(self._theme_changed)

    # ----- building the pages -----

    def _subjects_page(self) -> QWidget:
        page, layout, self.greeting_label, _heading, actions = page_layout(t("nav_subjects"),
                                                                           t("page_help_subjects_sites"))

        # The page's buttons: check the websites, Cyberlearn (17c), analyze, and the main one, "Add subject".
        # R1 (stage 7): its words say it checks the public websites only (no account; the school account has its own).
        self.update_button = update_button = icon_button(t("check_public_sites_now"), "refresh-cw")
        update_button.setObjectName("check_updates_now")
        update_button.setToolTip(t("check_public_sites_tip"))
        update_button.clicked.connect(self.check_updates)
        self.cyberlearn_button = icon_button(t("cyberlearn_download"), "download")
        self.cyberlearn_button.setObjectName("cyberlearn_download")
        self.cyberlearn_button.clicked.connect(self.download_cyberlearn)
        self.cyberlearn_button.hide()
        self.analyze_button = icon_button("", "sparkles")
        self.analyze_button.clicked.connect(self.analyze_waiting)
        self.add_subject_button = add_button = primary_button(t("add_subject"), default=False, icon_name="plus")
        add_button.setObjectName("subjects_add")   # V6: a step of the page's tour
        add_button.clicked.connect(self.add_subject)
        for button in (update_button, self.cyberlearn_button, self.analyze_button, add_button):
            actions.addWidget(button)

        # The subject cards, two per row, in a scrolling area that goes up to the window's edges:
        # the cards' shadows have room there.
        self.subject_grid, _scroll = scroll_body(layout, theme.size("space-lg"), kind=QGridLayout)
        for column in range(CARDS_PER_ROW):
            self.subject_grid.setColumnStretch(column, 1)  # cards of the same width
        return page

    def _files_page(self) -> QWidget:
        page, layout, folder_label, _heading, actions = page_layout(t("nav_files"), t("page_help_files"))
        folder_label.set_full_text(t("folder_label", path=self.etudes))

        # The page's buttons; the main one searches for new files.
        self.external_button = icon_button("", "external-link")
        self.external_button.clicked.connect(self.show_external_files)
        self.deleted_button = icon_button("", "undo")
        self.deleted_button.setObjectName("deleted_files")
        self.deleted_button.clicked.connect(self.show_deleted)
        open_button = icon_button(t("open_folder"), "folder-open")
        open_button.clicked.connect(self.open_folder)
        scan_button = primary_button(t("menu_scan"), default=False, icon_name="search")
        scan_button.clicked.connect(self.scan_requested)
        for button in (self.deleted_button, self.external_button, open_button, scan_button):
            actions.addWidget(button)

        body = QVBoxLayout()
        side_margins(body, bottom=theme.size("space-xxl"))
        body.setSpacing(theme.size("space-lg"))
        layout.addLayout(body, stretch=1)

        # The result of the last search, and what Windows OCR is reading now.
        self.summary_label = QLabel()
        self.summary_label.setWordWrap(True)
        self.summary_label.setProperty("role", "muted")
        body.addWidget(self.summary_label)
        self.ocr_label = QLabel()
        self.ocr_label.setWordWrap(True)
        self.ocr_label.setProperty("role", "muted")
        body.addWidget(self.ocr_label)

        # The Files card: a filter, the buttons for the selected file, and the table.
        # A long list: no shadow on this card (shadows slow down scrolling).
        files_card = Card(shadow=False)
        self.subject_filter = hand(QComboBox())
        self.subject_filter.currentIndexChanged.connect(lambda _index: self.refresh())
        self.show_text_button = icon_button(t("show_text"), "file-text")
        self.show_text_button.clicked.connect(self.show_text)
        self.show_analysis_button = icon_button(t("show_analysis"), "eye")
        self.show_analysis_button.clicked.connect(self.show_analysis)
        self.analyze_file_button = icon_button(t("analyze_file"), "sparkles")
        self.analyze_file_button.clicked.connect(self.analyze_file)
        self.edit_name_button = icon_button(t("edit_name"), "pencil")
        self.edit_name_button.clicked.connect(self.edit_name)
        self.delete_file_button = icon_button(t("delete_file"), "trash")
        self.delete_file_button.setObjectName("delete_file")
        self.delete_file_button.clicked.connect(self.delete_selected_file)
        file_row = QHBoxLayout()
        file_row.addWidget(self.subject_filter, alignment=Qt.AlignmentFlag.AlignTop)
        file_row.addStretch()
        # O24: the buttons go on to a second line when the window is narrow.
        file_buttons = FlowLayout(spacing=theme.size("space-sm"), one_line=True)
        for button in (self.show_text_button, self.show_analysis_button, self.analyze_file_button, self.edit_name_button,
                       self.delete_file_button):
            file_buttons.addWidget(button)
        file_row.addLayout(file_buttons)
        files_card.layout().addLayout(file_row)

        # The table of files (read-only)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            [t("col_subject"), t("col_file"), t("col_status"), t("col_analysis"), t("col_when")]
        )
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        # One line per name; only a translation adds a second line (no surprise wrapping).
        self.table.setWordWrap(False)
        # The two status columns are drawn as badges.
        self.badges = BadgeDelegate(self.table)
        self.table.setItemDelegateForColumn(2, self.badges)
        self.table.setItemDelegateForColumn(3, self.badges)
        # The file name: French title, and its translation under it in a lighter colour.
        self.names = TwoLineDelegate(self.table)
        self.table.setItemDelegateForColumn(1, self.names)
        # The row under the mouse changes colour a little (part D1).
        self.row_hover = RowHover(self.table)
        header = self.table.horizontalHeader()
        # O3: the other columns are as wide as their contents, measured by _fill_files only when a column gets a value
        # it did not have (Qt's ResizeToContents measured every row again at each change).
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        # The file column gets the free space.
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        files_card.layout().addWidget(self.table, stretch=1)

        # Shown instead of the table while there are no files.
        self.empty_label = QLabel(t("empty_hint"))
        self.empty_label.setWordWrap(True)
        self.empty_label.setProperty("role", "muted")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignTop)
        files_card.layout().addWidget(self.empty_label, stretch=1)
        body.addWidget(files_card, stretch=1)
        return page

    def _ai_card(self) -> QFrame:
        """The card at the bottom of the sidebar: what the AI does now. K26: shown only while it matters (the AI
        works, Claude stopped, today's calls nearly used); the week's numbers are on the AI page."""
        box = ClickableFrame()   # H3: a click shows the details on the AI page
        box.clicked.connect(self.show_ai_page)
        box.setCursor(Qt.CursorShape.PointingHandCursor)
        box.setToolTip(t("ai_card_tip"))
        box.setProperty("role", "sidecard")
        layout = QVBoxLayout(box)
        padding = theme.size("space-md")
        layout.setContentsMargins(padding, padding, padding, padding)
        layout.setSpacing(theme.size("space-sm"))
        # What the AI does now (or the calls used today).
        self.ai_label = QLabel()
        self.ai_label.setProperty("role", "small")
        self.stop_button = icon_button(t("stop_analysis"), "circle-stop")
        self.stop_button.clicked.connect(self.analysis.stop)
        self.try_button = icon_button(t("ai_try_now"), "refresh-cw")
        self.try_button.setObjectName("ai_try_now")
        self.try_button.clicked.connect(self.analysis.try_now)
        self.ai_label.setWordWrap(True)  # the sidebar is narrow
        for widget in (self.ai_label, self.try_button, self.stop_button):
            layout.addWidget(widget)
        return box

    def shown_page(self) -> str:
        """The key of the page shown now."""
        return PAGES[self.pages.currentIndex()]

    def _page_opened(self, index: int) -> None:
        self.tours.page_shown(PAGES[index])   # V6: its tour, the first time

    def show_page(self, key: str) -> None:
        """Show one page. A subject's or a lecture's page keeps "Subjects" selected in the sidebar;
        exam mode keeps the item of the page it was opened from."""
        chosen = self._before_exam if key in (PAGE_EXAM, PAGE_MOCK) else key
        self.sidebar.select(chosen if chosen in self.sidebar.buttons else PAGE_SUBJECTS)
        leaving, self._page_shown = self._page_shown, key
        if leaving == PAGE_INBOX and key != PAGE_INBOX:
            # You looked at the Inbox: its messages are read now (they stay bold while you look).
            popups.mark_all_read(self.conn, datetime.now())
            self._popups_changed()
        index = PAGES.index(key)
        if index != self.pages.currentIndex():
            # Another page opens (part D1): its rings and bars fill up from 0 again, and the page
            # fades in (the old page fades away over it). With the movements off, or while the
            # window is hidden, cross_fade() only changes the page.
            motion.restart()
            motion.cross_fade(self.pages, partial(self.pages.setCurrentIndex, index))
        if key in (PAGE_DEADLINES, PAGE_ACTIVITIES, PAGE_PRACTICE, PAGE_TODAY, PAGE_EXAM, PAGE_INBOX, PAGE_MARKS,
                   PAGE_SETTINGS, PAGE_AI, PAGE_SUBJECT, PAGE_LECTURE):
            # Up to date: "Tomorrow" may be "Today" now; C2c: a change while it was hidden (_refresh_pages()).
            self.pages.currentWidget().refresh()
        if key == PAGE_FILES and self._table_dirty:
            self._fill_files()
        if key == PAGE_SUBJECTS and self._cards_dirty:
            self._fill_subject_cards(db.list_subjects(self.conn), db.list_files(self.conn))

    def _refresh_pages(self, *pages) -> None:
        """C2c: the pages that show what changed: the one shown is built again now, the others when they open
        (show_page()). 32c: hidden in the tray, the one shown when the window shows again (a test's hidden window:
        all of them now)."""
        for page in pages:
            if self.isVisible():
                if self.pages.currentWidget() is page:
                    page.refresh()
            elif self.build_while_hidden:
                page.refresh()
            else:
                self._stale_pages.add(page)

    def _builds_now(self, key: str) -> bool:
        """O3, 32c: whether the Subjects' cards or the Files' table (`key`) is built at a change, or waits for its
        page or the window to show."""
        return self._page_shown == key if self.isVisible() else self.build_while_hidden

    def _build_what_waited(self) -> None:
        """32c: back from the tray: what changed on the page shown while the window was hidden is built now."""
        if self._page_shown == PAGE_SUBJECTS and self._cards_dirty:
            self._fill_subject_cards(db.list_subjects(self.conn), db.list_files(self.conn))
        if self._page_shown == PAGE_FILES and self._table_dirty:
            self._fill_files()
        stale, self._stale_pages = self._stale_pages, set()
        if self.pages.currentWidget() in stale:
            self.pages.currentWidget().refresh()   # the others are built again when they open (show_page())

    # ----- the pop-ups (Stage 10) -----

    def _popups_changed(self) -> None:
        """A message was made, answered or deleted: the Inbox's count, and the Inbox if shown."""
        self.sidebar.set_count(PAGE_INBOX, popups.unread_count(self.conn))
        if self.pages.currentWidget() is self.inbox_page:
            self.inbox_page.refresh()
        self._show_update_badge()

    def _popup_dates(self) -> None:
        self.show_and_raise()
        self.show_page(PAGE_DEADLINES)

    def _popup_exam(self, item) -> None:
        self.show_and_raise()
        self.show_exam(item)

    def _popup_continue(self, file_id: int, section_id: int, page: int) -> None:
        self.show_and_raise()
        self.continue_at(file_id, section_id, page)

    def _popup_section(self, file_id: int, section_id: int) -> None:
        self.show_and_raise()
        self.open_section(file_id, section_id)

    def _popup_week(self) -> None:
        self.show_and_raise()
        self.show_page(PAGE_TODAY)
        self.today_page.show_view(1)

    def _popup_page(self, key: str) -> None:
        """A click on a pop-up card (G2): its page."""
        self.show_and_raise()
        self.show_page({"files": PAGE_FILES, "settings": PAGE_SETTINGS, "settings_ai": PAGE_SETTINGS, "ai": PAGE_AI,
                        "marks": PAGE_MARKS, "settings_my_ais": PAGE_SETTINGS}.get(key, PAGE_TODAY))
        if key == "settings_ai":   # R3: "Choose another model": its section
            self.settings_page.show_section("web")
        elif key == "settings_my_ais":   # R4b: "Open My AIs": a key to save
            self.settings_page.show_section("ai_connection")

    def _popup_marks(self, subject_id: int) -> None:
        """O15: a click on a mark's card: the Marks page at the subject's card (N1: a subject's page has no marks)."""
        self.show_and_raise()
        self.show_page(PAGE_MARKS)
        self.marks_page.show_subject(subject_id)

    def _popup_subject(self, subject_id: int) -> None:
        row = self.conn.execute("SELECT name FROM subjects WHERE id = ?", (subject_id,)).fetchone()
        self.show_and_raise()
        if row is None:
            self.show_page(PAGE_SUBJECTS)
        else:
            self.show_subject(row["name"])

    def show_exam(self, item) -> None:
        """Exam mode for one exam or test (12d); "← Back" returns to the page it came from."""
        if self.pages.currentWidget() is not self.exam_page:
            self._before_exam = PAGES[self.pages.currentIndex()]
        self.exam_page.provider = self.practice.provider_name
        self.exam_page.show_exam(item)
        self.show_page(PAGE_EXAM)

    def _back_from_exam(self) -> None:
        self.show_page(self._before_exam)

    # ----- the old exams (O13) -----

    def add_old_exams(self, subject: str) -> None:
        """"Add old exams…": choose the files, then their years and corrections; they are copied into the subject's
        "Anciens examens" and the search for files finds them (their analysis waits for "Analyze" on the exam page)."""
        paths = self.pick_old_exams()
        if not paths:
            return
        dialog = OldExamsDialog(subject, paths, self)
        try:
            if not self.ask_old_exams(dialog):
                return
            items = dialog.result_items()
        finally:
            done_with(dialog)
        try:
            old_exams.add_files(self.etudes, subject, items)
        except OSError as error:
            self.show_done(t("old_exams_copy_failed", error=error.strerror or error))
            return
        self.show_done(t("old_exams_added", count=len(items)))
        self.scan_requested.emit()   # main.py searches at once: the files get their rows
        self.refresh()
        self._refresh_pages(self.subject_page)
        if self.pages.currentWidget() is self.exam_page:
            self.exam_page.refresh()

    def show_mock(self, mock_id: int) -> None:
        """A similar exam's page, from exam mode."""
        item = self.exam_page.item
        if item is None:
            return
        self.mock_page.show_mock(mock_id, item.title, item.subject, item.color)
        self.show_page(PAGE_MOCK)

    def show_exercises(self, file_id: int) -> None:
        """O14, from exam mode: a lecture's exercises like the exam on its page ("← Exam mode" comes back; no question
        about its study pack)."""
        if study_store.document(self.conn, file_id) is None:
            return
        self.lecture_page.chosen[file_id] = EXERCISES
        self.lecture_page.show_document(file_id, back_page=PAGE_EXAM)
        self.show_page(PAGE_LECTURE)

    def _mock_ready(self, mock_id: int) -> None:
        if self.pages.currentWidget() is self.exam_page:
            self.exam_page.refresh()

    def _mock_hard(self, section_ids: list) -> None:
        """O13: your points under half an exercise's: its parts are "Hard" (said once, for all of them)."""
        count = self.progress.set_hard_many(section_ids)
        if count:
            self.show_done(t("mock_hard_marked", count=count))

    def show_dates_day(self, day) -> None:
        """N4: a click on a day of Today's month: Deadlines & Exams on that day, in Month (every subject)."""
        self.deadlines_page.show_day(day)
        self.show_page(PAGE_DEADLINES)

    # ----- the settings (Stage 14) -----

    def _setting_changed(self, path: tuple) -> None:
        """A setting was saved on the Settings page: the parts of the app that use it follow at once.
        (Those read only at the start, like the language, wait for "Restart now".)"""
        group = path[0]
        if group == "theme":
            current = theme.current()
            current.setting = self.config["theme"]
            current.apply()
        elif group == "look" and path[1:] == ("accent",):
            theme.current().set_accent(self.config["look"].get("accent"))   # N3: the sizes wait for a restart
        elif group == "movements":
            motion.set_enabled(self.config.get("movements", True) is not False)
        elif group == "practice":
            self.practice.limit = practice.reviews_per_day(self.config["practice"])
            self._practice_changed()
        elif group == "popups":
            self.popups.settings = popups.make_settings(self.config)
        elif group == "marks":
            self.marks.settings = marks.make_settings(self.config)
            self._marks_changed()
        elif group == "websites":
            self.crawl_settings = CrawlSettings.from_config(self.config["websites"])
            self.cyberlearn.settings = self.crawl_settings   # P43: your school account's next download too
        elif group == "ai":
            settings = self.config["ai"]
            try:
                self.analysis.max_calls = max(1, int(settings.get("max_calls_per_day", 15)))
            except (TypeError, ValueError):
                pass
            self.analysis.choice.follow(settings)   # Q2, R3, R4: each AI's models and efforts for each group
            if path[1:2] and path[1] in catalog.KNOWN:
                self.analysis.model_changed()   # R3: what stopped for a model or an effort tries again
                self.study.model_changed()
            if path[1:2] and path[1] in ("my_ais", "split", "one_ai", "use"):
                self.analysis.ais_changed()   # R4: another AI makes a group's requests now
                self.study.go_on()
            self._fill_ai_card()
        elif group in ("planner", "vacations"):
            self._refresh_today()
        elif group == "calendar":
            self._dates_changed()   # a Cyberlearn course was linked to a subject (17a)
        elif path == ("cyberlearn", "delay_seconds"):
            self.cyberlearn.pause = moodle.pause_of(self.config.get("cyberlearn"))   # Q8c: the next download
        elif path == ("cyberlearn", "site"):
            self._school_site_changed()

    def _school_site_changed(self) -> None:
        """41g: a session of another site is forgotten (also after "Back to the defaults", which tells every setting
        of the card, changed or not: a session of the same site stays)."""
        session = self.login.session
        if session is not None and (urlsplit(self.login.site()).hostname or "") != session.host:
            self.login.expire()

    def _login_changed(self) -> None:
        """Logged in to Cyberlearn or out (17b)."""
        self.settings_page._fill_login()
        self._show_cyberlearn_button()
        self._show_update_badge()

    def download_cyberlearn(self) -> None:
        """"Download from Cyberlearn" (17c): the files of every course linked to a subject."""
        self.cyberlearn.download()

    def _show_cyberlearn_button(self) -> None:
        """The button shows once Cyberlearn is used: a calendar address, a course, or a login."""
        group = settings_group(self.config, "cyberlearn")
        used = bool(group.get("calendar_url")) or self.login.logged_in() or bool(cyberlearn.courses(self.conn))
        self.cyberlearn_button.setVisible(used)

    def _cyberlearn_courses(self) -> None:
        """Your course list was read (17c): the Settings page and the Add subject window follow."""
        self.settings_page._fill_calendar()
        if self.add_dialog is not None:
            self.add_dialog.set_courses(cyberlearn.free_courses(self.conn))
        self._show_cyberlearn_button()

    def _cyberlearn_courses_ended(self) -> None:
        if self.add_dialog is not None:
            self.add_dialog.reading_ended()

    def _cyberlearn_settings(self) -> None:
        self.show_and_raise()
        self.show_page(PAGE_SETTINGS)

    def _cyberlearn_downloaded(self, results: list) -> None:
        """The courses' files are downloaded: search for them, then show the result with the AI offer
        for the new files (Analyze all / Choose / Later), as after a website's download."""
        self.analysis.quiet = True
        offer = []
        try:
            self.scan_requested.emit()
            offer = self.analysis.offer_rows(sorted({subject["id"] for subject, _report in results}))
            offer_text = self.analysis.offer_text(offer) if offer else ""
            dialog = CrawlReportDialog(self.conn, self.etudes, self.crawl_settings, results, offer_text, self,
                                       anyway=self.download_anyway)
            dialog.setWindowTitle(t("cyberlearn_report_title"))
            dialog.downloaded.connect(self.scan_requested)
            self.show_report(dialog)
        finally:
            self.analysis.quiet = False
        if offer:
            self.analysis.answer_offer(offer, dialog.choice)
        done_with(dialog)
        self.settings_page._fill_calendar()
        self.refresh()
        self.offer_already_studied()

    def _popup_login(self) -> None:
        self.show_and_raise()
        self.login.login()

    def _popup_update(self, subject_id: int) -> None:
        """"Download" on an announced day's card (17d): this subject's Cyberlearn courses (the login first)."""
        self.cyberlearn.download([subject_id])

    def _show_update_badge(self) -> None:
        """The tray's mark while an announced day waits for your Cyberlearn login (17d)."""
        waiting = any(item.channel == "cyberlearn" for item in announced.due(self.conn, self.popups.clock()))
        self.update_badge.emit(waiting and not self.login.logged_in())

    def _calendar_changed(self) -> None:
        """A reading of the Cyberlearn calendar started or ended (17a)."""
        self._dates_changed()
        self.settings_page._fill_calendar()

    def show_unexpected_error(self, error: BaseException) -> None:
        """A bug (Stage 16): main.py wrote it into the log; a small message says so, at most one every
        30 seconds (the same bug can repeat). With the window closed, a Windows notification: P40, at most one an
        hour (a bug of the minute's check gave one with its sound every minute); the others are in the log only."""
        now = time.monotonic()
        visible = self.isVisible()
        if now - self._last_error_at < 30 or (not visible and now - self._last_error_notified < ERROR_NOTICE_GAP):
            return
        self._last_error_at = now
        text = t("unexpected_error", error=(str(error) or type(error).__name__)[:150])
        if visible:
            self.show_done(text)
        else:
            self._last_error_notified = now
            self.notification.emit(t("app_name"), text)

    def ai_notice(self, text: str) -> None:
        """R4 (L4, the user's answer: "with telling the user"): in the window, else as a Windows notification."""
        if self.isVisible() and not self.isMinimized():
            self.show_done(text)
        else:
            self.notification.emit(t("app_name"), text)

    def copy_to_second_folder(self) -> None:
        """M7's copy into the second folder whenever it can be reached (main.py: at each search for files, a stick put
        in later); 41j: in the background."""
        folder = str(self.config.get("second_backup_folder") or "").strip()
        if folder:
            self.settings_page.copy_elsewhere(Path(folder))

    def running_threads(self) -> list[str]:
        """P43: the works still running in the background once the app has closed (each control waited a few seconds
        for its own when the app began to close). main.py then ends the process without Qt's last cleaning: a thread
        destroyed while it runs stops Python with a crash."""
        threads = {"calendar": self.calendar.thread, "connection": self.connection.thread, "ocr": self.ocr.thread,
                   "analysis": self.analysis.thread, "cyberlearn": self.cyberlearn.job,
                   "website": self.downloader.thread if self.downloader is not None else None,
                   "second backup": self.settings_page.second.job}
        names = [name for name, thread in threads.items() if thread is not None and thread.isRunning()]
        if any(thread.isRunning() for thread in self.tools.running_threads()):
            names.append("tools")
        if any(thread.isRunning() for thread in self.study.running.values()):
            names.append("study")
        if any(job.thread.isRunning() for job in self.anyway_jobs):
            names.append("download anyway")
        return names

    # ----- the marks (Stage 15) -----

    def _marks_changed(self) -> None:
        """A grade or a part was saved: the pages that show them, and the sidebar's count; O15: a mark's question whose
        date got its grade on the Marks card is answered (its card goes)."""
        self._refresh_pages(self.subject_page)
        if self.pages.currentWidget() in (self.marks_page, self.exam_page, self.inbox_page):
            self.pages.currentWidget().refresh()
        self.sidebar.set_count(PAGE_MARKS, self.marks.waiting_count())
        self.popups.close_solved()

    def _refresh_today(self) -> None:
        """The Today page follows your changes, and the clock; only while it is shown (it is
        computed again when it opens)."""
        if self.pages.currentWidget() is self.today_page:
            self.today_page.refresh()

    def _today_tick(self) -> None:
        """The clock's refresh every 5 minutes. P43: never while the window is in the tray or minimized (the plan was
        made every 5 minutes for nobody): the window does it when it comes back (showEvent, changeEvent)."""
        if self.isVisible() and not self.isMinimized():
            self._refresh_today()

    # ----- studying (Stage 8) -----

    def focus_search(self) -> None:
        """M4, Ctrl+F."""
        self.show_and_raise()
        self.search_box.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search_box.selectAll()

    def open_hit(self, hit) -> None:
        """M4: a search result: its place. A date or an activity without a sheet: its page, its subject chosen."""
        if hit.kind == "subject":
            self.show_subject(hit.subject)
        elif hit.kind == "lecture":
            self.show_document(hit.file_id)
        elif hit.kind == "section" or (hit.kind == "note" and hit.section_id):
            self.open_section(hit.file_id, hit.section_id)
        elif hit.kind == "note":
            self.lecture_page.chosen[hit.file_id] = NOTES
            self.show_document(hit.file_id)
        elif hit.kind == "activity" and hit.file_id:
            self.open_activity(hit.file_id)
        else:
            page = self.deadlines_page if hit.kind == "date" else self.activities_page
            page.cards.choose(hit.subject_id)
            self.show_page(PAGE_DEADLINES if hit.kind == "date" else PAGE_ACTIVITIES)

    def show_subject(self, name: str) -> None:
        """A subject card was clicked: its page, with its lectures as cards."""
        self.subject_page.show_subject(name)
        self.show_page(PAGE_SUBJECT)

    def show_document(self, file_id: int) -> None:
        """A document card was clicked: its page. The first time a lecture opens, the app asks to
        prepare its study pack."""
        self.lecture_page.show_document(file_id)
        self.show_page(PAGE_LECTURE)
        self.lecture_page.offer_pack()

    def open_activity(self, file_id: int) -> None:
        """K3, a click on an activity: its own sheet's page (the TP's PDF or page), whose back link
        returns to the Activities page. Without the study pack's question: a sheet is not a lecture."""
        if study_store.document(self.conn, file_id) is None:
            return   # its file is gone
        self.lecture_page.show_document(file_id, back_page=PAGE_ACTIVITIES)
        self.show_page(PAGE_LECTURE)

    def continue_at(self, file_id: int, section_id: int = 0, page: int = 0) -> None:
        """"Continue" on a subject page or on a document's row (part D2): the document's page at
        this section, and for a PDF you were reading, the reader at the page you reached."""
        if section_id:
            self.lecture_page.chosen[file_id] = f"section:{section_id}"
        self.show_document(file_id)
        if page:
            self.open_reader(file_id, page)

    def open_reader(self, file_id: int, page: int) -> None:
        """Open a PDF in the in-app reader at this page (or bring its window to the front)."""
        reader = self.readers.get(file_id)
        if reader is None:
            row = study_store.document(self.conn, file_id)
            if row is None:
                return
            try:
                reader = ReaderWindow(self.conn, file_id, self.etudes / row["rel_path"], study_store.name_of(row), page,
                                      self)
            except CannotOpen as problem:
                self._cannot_read(row, problem.reason)
                return
            reader.destroyed.connect(partial(self.readers.pop, file_id, None))
            reader.finished.connect(self._reader_closed)
            self.readers[file_id] = reader
            reader.show()
        else:
            reader.go_to(page)
        reader.raise_()
        reader.activateWindow()

    def _cannot_read(self, row, reason: str) -> None:
        """P37: a PDF that moved, has a password or is damaged says why (it gave an "unexpected error")."""
        name = study_store.name_of(row)
        if reason == "password":
            buttons = [("open", t("reader_open_outside"), True), ("close", t("close"), False)]
        else:
            buttons = [("close", t("close"), True)]
        if self.ask_reader(t("reader_cannot_title"), t(f"reader_{reason}_text", name=name), buttons) == "open":
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.etudes / row["rel_path"])))

    def show_explanation(self, section_id: int, language: str) -> None:
        """An explanation is ready (or was saved before): the lecture page shows it in its section
        (chosen on 2026-11-09: inside the page, not in a window of its own)."""
        self.lecture_page.show_explanation(section_id, language)

    def _reader_closed(self) -> None:
        """The reader remembers the page you reached: the lecture page shows "Continue reading"."""
        self._refresh_pages(self.lecture_page)

    def _study_changed(self) -> None:
        self.practice.sync()  # a new study pack: its questions become cards (Stage 9b)
        # K4: Activities' lines of what to do, its button.
        self._refresh_pages(self.lecture_page, self.subject_page, self.practice_page, self.activities_page)
        if self.pages.currentWidget() is self.exam_page:
            self.exam_page.refresh()   # O13: an old exam analyzed, a similar exam being made
        self._show_practice_count()
        self._fill_ai_card()  # a study call counts in this week's AI use
        self._refresh_today()

    def _progress_changed(self) -> None:
        """Your progress changed (Stage 9): the lecture and subject pages and the rings follow.
        The Practice page too: the questions of a section you studied join the reviews (Stage 9b)."""
        self._refresh_pages(self.lecture_page, self.subject_page, self.practice_page)
        self.refresh()

    def _progress_done(self, what: str, section_id: int, minutes: int) -> None:
        """You marked a section as studied, added time or marked a hard part: say it (part D1)."""
        text = done_text(self.conn, what, section_id, minutes)
        if text:
            self.show_done(text)
        if what == "studied" and self.pages.currentWidget() is self.lecture_page:
            self.lecture_page.part_studied(section_id)   # O11: the last part: the goals' checklist opens

    def show_done(self, text: str) -> None:
        """The small "done" message at the bottom of the window (part D1). It goes away by itself,
        and never takes the keyboard. Any part of the app can say what it just did with it."""
        self.toast.show_message(text)

    def _planned_again(self, file_id: int) -> None:
        """R7: "Plan it again" on a document's page (after "Do not plan it" on Today)."""
        row = study_store.document(self.conn, file_id)
        if row is not None:
            self.show_done(t("toast_plan_again", name=study_store.name_of(row)))
        self._refresh_today()

    def offer_undo(self, text: str, rows: list) -> None:
        """M3: after a tick, "Mark the past ones done" or a delete: the message with "Undo" (10 s, Ctrl+Z)."""
        self.toast.show_message(text, lambda: self.dates.undo(rows))

    # ----- practising (Stage 9b) -----

    def start_practice(self, file_id: int, section_id: int = 0) -> None:
        """"Practise" on a lecture page: the questions of the lecture (or of one section), by hand,
        on the Practice page. The session's back link comes back to the lecture."""
        self.show_page(PAGE_PRACTICE)
        self.practice_page.start_hand(file_id, section_id)

    def show_lecture(self, file_id: int) -> None:
        """A lecture's page, without asking about its study pack (the Practice page's "Open", and
        the end of a session started on the lecture's page)."""
        self.lecture_page.show_document(file_id)
        self.show_page(PAGE_LECTURE)

    def _practice_changed(self) -> None:
        """An answer was saved, or a question removed or put back: the count in the sidebar, the
        lecture page (its questions) and the subject page (hard parts) follow."""
        self._show_practice_count()
        self._refresh_pages(self.lecture_page, self.subject_page, self.practice_page)
        self._refresh_today()

    def _show_practice_count(self) -> None:
        """The sidebar's count: the questions the daily reviews still ask today."""
        self.sidebar.set_count(PAGE_PRACTICE, self.practice.numbers().today)

    def open_section(self, file_id: int, section_id: int, language: str = "") -> None:
        """A hard part's "Open" or "Explain" (subject page): its section on its lecture page, and
        for "Explain" the usual question first."""
        self.lecture_page.chosen[file_id] = f"section:{section_id}"
        self.show_document(file_id)
        if language:
            row = study_store.document(self.conn, file_id)
            section = next((item for item in study_store.sections_of(self.conn, file_id) if item["id"] == section_id),
                           None)
            if row is not None and section is not None:
                self.study.explain(row, section, language)

    def _dates_changed(self) -> None:
        """You changed a date or an activity (Stage 8b): the pages that show them, the subject
        cards ("Exam in 12 days") and the Fiche de cours follow; K12: a message about a date you
        ticked is done (its card leaves)."""
        self.popups.close_solved()
        self._refresh_pages(self.deadlines_page, self.activities_page, self.subject_page)
        self.refresh()
        self.update_fiches()

    # ----- showing -----

    def refresh(self, pages: bool = True) -> None:
        """Reload the subjects and files from the database. `pages`: also the page shown when it is built from the
        analysis' results (O3: not when a job only started)."""
        subjects = db.list_subjects(self.conn)
        self.greeting_label.set_full_text(greeting_line(datetime.now()))
        self.external_button.setText(t("external_files_button", count=sites.count_waiting_external(self.conn)))
        deleted = deleting.count(self.conn)
        self.deleted_button.setText(t("deleted_button", count=deleted))
        self.deleted_button.setVisible(deleted > 0)
        self._show_cyberlearn_button()
        self._show_update_badge()
        all_files = db.list_files(self.conn)
        if self._builds_now(PAGE_SUBJECTS):
            self._fill_subject_cards(subjects, all_files)
        else:
            self._cards_dirty = True   # O3, 32c: built when the Subjects page opens or the window shows on it
        self._fill_filter(subjects)

        if self._builds_now(PAGE_FILES):
            self._fill_files(all_files)
        else:
            self._table_dirty = True   # O3, 32c: built when the Files page opens or the window shows on it
        self.ocr_label.setText(self.ocr.status_text())
        self.ocr_label.setVisible(bool(self.ocr_label.text()))
        self._fill_ai_card()
        self._show_waiting(sum(1 for row in all_files if self.analysis.state(row) == "waiting"))
        # The subject and lecture pages follow new analyses too (they rebuild only when needed).
        if self.pages.currentWidget() is self.subject_page:
            self.subject_page.refresh()
        elif self.pages.currentWidget() is self.lecture_page:
            self.lecture_page.refresh()
        elif pages and self.pages.currentWidget() in (self.deadlines_page, self.activities_page, self.practice_page,
                                                      self.today_page, self.exam_page, self.marks_page):
            self.pages.currentWidget().refresh()
        self._show_practice_count()  # at midnight, new reviews are due
        self.sidebar.set_count(PAGE_INBOX, popups.unread_count(self.conn))
        self.sidebar.set_count(PAGE_MARKS, self.marks.waiting_count())  # a date that passed waits for its grade
        self._update_buttons()

    def _fill_files(self, all_files: list | None = None) -> None:
        """The Files page's table. O3: with the same rows as before, only the rows whose look changed are written again
        (a big analysis changes a few rows at a time, the table has hundreds)."""
        all_files = db.list_files(self.conn) if all_files is None else all_files
        shown_subject = self.subject_filter.currentData()
        files = [row for row in all_files if shown_subject is None or row["subject"] == shown_subject]
        lines = [self._table_line(row) for row in files]
        selected = self.selected_file()   # keep the selected file selected
        same_rows = [row["id"] for row in files] == [row["id"] for row in self.files] and \
            len(self._table_lines) == len(files)
        self.files, self._table_dirty = files, False
        if not same_rows:
            self.table.clearSelection()
            self.table.setRowCount(len(files))
            self._table_lines = [None] * len(files)
        for number, line in enumerate(lines):
            if line != self._table_lines[number]:
                self._write_row(number, line)
                self._table_lines[number] = line
                self.table.resizeRowToContents(number)   # a row with a translation needs two lines
            if not same_rows and selected is not None and files[number]["id"] == selected["id"]:
                self.table.selectRow(number)
        for column in FITTED_COLUMNS:
            values = frozenset(line[0][column] for line in lines)
            if values != self._column_values.get(column):
                self._column_values[column] = values
                self.table.resizeColumnToContents(column)
        self.table.setVisible(bool(files))
        self.empty_label.setVisible(not files)

    def _table_line(self, row) -> tuple:
        """Everything one row of the files table shows."""
        # A scan being read by Windows OCR shows "Reading text…".
        state = "reading" if row["id"] in self.ocr.reading else self.analysis.state(row)
        name = study_store.name_of(row)
        if self.show_translation and row["name_translated"]:
            name += "\n" + row["name_translated"]   # the French name, with its translation under it
        cells = (row["subject"], name, t("status_" + row["event"]), t("analysis_" + state), format_date(row["event_at"]))
        why = t("analysis_failed_why", reason=row["analysis_note"]) if state == "failed" and row["analysis_note"] else ""
        return cells, row["subject_color"], file_tooltip(row), row["event"], state, why

    def _write_row(self, number: int, line: tuple) -> None:
        cells, color, tip, event, state, why = line
        for column, text in enumerate(cells):
            item = QTableWidgetItem(text)
            if column == 0:
                item.setIcon(subject_dot(color))
            if column == 1:
                item.setToolTip(tip)   # point at the name to see the real file
            if column == 2:
                item.setData(BADGE_ROLE, event)
            if column == 3 and state != "missing":   # a missing file just shows "—"
                item.setData(BADGE_ROLE, state)
                if why:
                    item.setToolTip(why)
            self.table.setItem(number, column, item)

    def _analysis_changed(self) -> None:
        """O3: a job started or ended. The first change refreshes at once, the ones that follow within REFRESH_GAP_MS
        together at its end. Hidden (in the tray, or the tests): at once (32c: the tray's cards and table wait)."""
        if not self.isVisible():
            self.refresh()
        elif self.refresh_timer.isActive():
            self._refresh_waiting = True
        else:
            self._refresh_after_analysis()
            self.refresh_timer.start(REFRESH_GAP_MS)

    def _refresh_gap_over(self) -> None:
        if self._refresh_waiting:
            self._refresh_waiting = False
            self._refresh_after_analysis()
            self.refresh_timer.start(REFRESH_GAP_MS)

    def _refresh_after_analysis(self) -> None:
        """O3: the pages built from the analysis' results (Today's plan, the dates, the activities...) are built again
        only when new results were saved, not when a job only started."""
        new = self.analysis.saved_results != self._results_seen
        self._results_seen = self.analysis.saved_results
        self.refresh(pages=new)

    def _theme_changed(self) -> None:
        """Light <-> dark: every row of the table is written again (its subject dot has the old colour)."""
        self._table_lines, self._column_values = [], {}
        self.refresh()

    def _fill_ai_card(self) -> None:
        """The sidebar's AI card (K26: only while it matters), and the dot beside "AI" while Claude is stopped."""
        stopped = self.analysis.is_paused()
        working = bool(self.analysis.running or self.study.running)
        nearly = self.analysis.calls_used() >= max(1, math.ceil(NEARLY_USED * self.analysis.max_calls_of()))
        self.ai_card.setVisible(working or stopped or nearly)
        self.ai_label.setText(self.analysis.status_text())
        self.try_button.setVisible(stopped)
        self.stop_button.setVisible(self.analysis.is_busy())
        self.sidebar.set_alert(PAGE_AI, self.analysis.status_text() if stopped else "")
        if self.pages.currentWidget() is self.ai_page:
            self.ai_page.refresh_status()   # its line of this week's use

    def _fill_subject_cards(self, subjects: list, all_files: list) -> None:
        """One card per subject: its colour, name, how much is analyzed and the next date found.
        A click shows its files. The cards are only rebuilt when what they show changed
        (refresh() runs very often)."""
        self._cards_dirty = False
        today = date.today()
        soonest = analysis_store.next_dates(self.conn, today)
        cards = []
        for subject in subjects:
            files = [row for row in all_files if row["subject"] == subject["name"] and row["event"] != "missing"]
            states = [self.analysis.state(row) for row in files]
            path = fiche.existing_fiche(self.conn, self.etudes, subject["name"])
            next_date = soonest.get(subject["id"])
            cards.append(CardData(
                subject["name"], subject["start_url"] or "", subject["color"] or 0, len(files),
                states.count("done"), states.count("waiting"), str(path) if path else "",
                next_date["kind"] if next_date else "", next_date["due_date"] if next_date else "",
                next_date["title_fr"] if next_date else "",
                progress_store.subject_progress(self.conn, subject["id"]).percent,
            ))
        # "In 3 days" changes at midnight: the date is part of what the cards show.
        shown = (theme.current().mode, i18n.LANGUAGE, today, tuple(cards))
        if shown == self._cards_shown:
            return
        self._cards_shown = shown

        while self.subject_grid.count():
            widget = self.subject_grid.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        for number, info in enumerate(cards):
            self.subject_grid.addWidget(self._subject_card(info, today), number // CARDS_PER_ROW, number % CARDS_PER_ROW)
        if not subjects:
            hint = QLabel(t("subjects_empty"))
            hint.setWordWrap(True)
            hint.setProperty("role", "muted")
            self.subject_grid.addWidget(hint, 0, 0, 1, CARDS_PER_ROW)

    def _subject_card(self, info: CardData, today: date) -> Card:
        """One subject card (like the cards of the reference image)."""
        box = Card(clickable=True)
        box.setObjectName(f"subject:{info.name}")
        # Its page, with its lectures as cards (Stage 8).
        box.clicked.connect(partial(self.show_subject, info.name))
        # Point at the card to see its numbers.
        box.setToolTip(t("subject_numbers", files=info.files, done=info.done, waiting=info.waiting))
        box.layout().setSpacing(theme.size("space-md"))
        percent = round(100 * info.done / info.files) if info.files else 0

        # The top row: the coloured chip, the name with a small line under it, and on the other
        # side the big number: how much of the subject is analyzed.
        # A long name or website is shortened with "…" (the card never gets wider).
        title = ElidedLabel(info.name)
        title.setProperty("role", "card_title")
        subtitle = ElidedLabel(subject_subtitle(info.files, info.start_url))
        subtitle.setProperty("role", "small")
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(title)
        names.addWidget(subtitle)
        # How much of its lectures you studied (Stage 9): a ring in the subject's colour.
        # Its name lets it fill up when the page opens, and move when the % changes (part D1).
        studied = info.studied or 0
        ring = ProgressRing(info.studied, info.color, t("percent_value", value=studied), name=f"ring:{info.name}")
        ring.setObjectName("studied_ring")
        word = QLabel(t("studied_label"))
        word.setProperty("role", "small")
        numbers = QVBoxLayout()
        numbers.setSpacing(theme.size("space-xs"))
        # Right in English and French, left in Arabic: Qt mirrors "right" by itself.
        numbers.addWidget(ring, alignment=Qt.AlignmentFlag.AlignRight)
        numbers.addWidget(word, alignment=Qt.AlignmentFlag.AlignHCenter)
        top = QHBoxLayout()
        top.setSpacing(theme.size("space-md"))
        top.addWidget(SubjectChip(info.color), alignment=Qt.AlignmentFlag.AlignTop)
        top.addLayout(names, stretch=1)
        top.addLayout(numbers)
        box.layout().addLayout(top)
        # How much is analyzed: now a small line (it was the big number before Stage 9).
        analyzed = QLabel(t("analyzed_line", percent=percent))
        analyzed.setProperty("role", "small")
        box.layout().addWidget(analyzed)

        # The next date found by the analysis ("Exam in 12 days").
        soon = QLabel(next_date_text(info.next_kind, info.next_due, today))
        soon.setProperty("role", "muted")
        if info.next_due:
            soon.setToolTip(t("next_date_tooltip", title=info.next_title, date=fiche.swiss_date(info.next_due)))
        box.layout().addWidget(soon)

        # Its buttons: the Fiche de cours (once it exists) and "Check for updates".
        buttons = QHBoxLayout()
        if info.fiche_path:
            fiche_button = icon_button(t("open_fiche"), "book-open")
            fiche_button.clicked.connect(partial(self.open_file, Path(info.fiche_path)))
            buttons.addWidget(fiche_button)
        check_button = icon_button(t("check_subject"), "refresh-cw")
        check_button.clicked.connect(partial(self.check_subject, info.name))
        buttons.addWidget(check_button)
        buttons.addStretch()
        delete_button = icon_button("", "trash")
        delete_button.setObjectName(f"delete_subject:{info.name}")
        delete_button.setToolTip(t("delete_subject"))
        delete_button.clicked.connect(partial(self.delete_subject, info.name))
        buttons.addWidget(delete_button)
        box.layout().addLayout(buttons)
        return box

    def _fill_filter(self, subjects: list) -> None:
        """The "All subjects" list above the table, keeping your choice."""
        shown = (theme.current().mode, i18n.LANGUAGE, tuple((row["name"], row["color"]) for row in subjects))
        if shown == self._filter_shown:
            return
        self._filter_shown = shown
        chosen = self.subject_filter.currentData()
        self.subject_filter.blockSignals(True)
        self.subject_filter.clear()
        self.subject_filter.addItem(t("all_subjects"), None)
        for subject in subjects:
            self.subject_filter.addItem(subject_dot(subject["color"] or 0), subject["name"], subject["name"])
        index = self.subject_filter.findData(chosen) if chosen is not None else 0
        self.subject_filter.setCurrentIndex(max(0, index))
        self.subject_filter.blockSignals(False)

    def show_subject_files(self, name: str) -> None:
        """A subject card was clicked: show the Files page with only its files."""
        index = self.subject_filter.findData(name)
        self.subject_filter.setCurrentIndex(max(0, index))
        self.show_page(PAGE_FILES)

    def show_scan_result(self, result: ScanResult) -> None:
        """Show what the last search found, then refresh the table."""
        lines = [
            t(
                "scan_summary",
                time=result.scanned_at.strftime("%H:%M"),
                new=len(result.new),
                changed=len(result.changed),
                moved=len(result.moved),
                missing=len(result.missing),
            )
        ]
        if result.renamed:
            lines.append(t("scan_renamed", count=len(result.renamed)))   # K22
        self.last_renamed = len(result.renamed)
        for old, new in result.renamed_subjects:   # P31
            lines.append(t("scan_subject_renamed", old=old, new=new))
            if self.subject_page.subject == old:
                self.subject_page.subject = new
        if result.busy:
            lines.append(t("scan_busy", count=len(result.busy)))
        if result.unsupported:
            lines.append(t("unsupported_note", count=result.unsupported))
        if result.outside_subjects:
            lines.append(t("outside_note", count=result.outside_subjects))
        self.summary_label.setText("\n".join(lines))
        self.refresh()

    def show_error(self, message: str) -> None:
        """Show a problem where the search result usually is."""
        self.summary_label.setText(message)

    # ----- subjects and websites -----

    def add_subject(self) -> None:
        """Open the "Add subject" window, then create the subject (and download its website)."""
        self._add_subject()

    def add_subject_for_course(self, course: str) -> None:
        """"New subject…" beside a Cyberlearn course in Settings: the same window, with that course chosen."""
        self._add_subject(course)

    def _add_subject(self, course: str = "") -> None:
        subjects = db.list_subjects(self.conn)
        existing = {row["name"]: row["start_url"] for row in subjects}
        colors = {row["name"]: row["color"] for row in subjects if row["color"] is not None}
        dialog = AddSubjectDialog(self.etudes, existing, self.crawl_settings.delay_seconds, self,
                                  colors, db.suggest_color(self.conn), cyberlearn.free_courses(self.conn), course,
                                  school_pause=self.cyberlearn.pause)
        dialog.courses_requested.connect(self.cyberlearn.read_courses)
        self.add_dialog = dialog
        try:
            accepted = self.ask_add_subject(dialog)
        finally:
            self.add_dialog = None
        choice = dialog.choice() if accepted else None
        done_with(dialog)
        if choice is None:
            return  # you clicked Cancel
        self.create_subject(choice)
        if choice.url:
            self.download_sites([sites.subject_by_name(self.conn, choice.name)])
        if choice.source == SOURCE_CYBERLEARN:
            self.cyberlearn.download([sites.subject_by_name(self.conn, choice.name)["id"]])

    def create_subject(self, choice: SubjectChoice) -> None:
        """Make the folder (if it is new) and remember the website (if there is one), or link the
        Cyberlearn course (17c) to the new subject."""
        if choice.source != SOURCE_BOTH:
            (self.etudes / choice.name).mkdir(parents=True, exist_ok=True)
        sites.set_start_url(self.conn, choice.name, choice.url or None)
        db.set_subject_color(self.conn, choice.name, choice.color)
        if choice.source == SOURCE_CYBERLEARN and choice.course:
            cyberlearn.link(self.conn, choice.course, sites.subject_by_name(self.conn, choice.name)["id"])
            self.settings_page._fill_calendar()
        self.scan_requested.emit()  # the new folder appears in the list

    def check_updates(self) -> None:
        """"Check for updates now", for all subjects: the websites are downloaded again (only
        what changed is replaced, and their files on other sites are asked whether they changed),
        then the folders are searched."""
        subjects = sites.subjects_with_sites(self.conn)
        if subjects:
            self.download_sites(subjects)  # a search for files follows the download
        else:
            self.scan_requested.emit()

    def check_subject(self, name: str) -> None:
        """"Check for updates" on one subject card: its website, and (O23) its courses of your school account
        (the login first, as the big button does); a subject with neither: the search of the folders."""
        subject = sites.subject_by_name(self.conn, name)
        website = subject is not None and bool(subject["start_url"])
        courses = subject is not None and bool(cyberlearn.to_download(self.conn, [subject["id"]]))
        if website:
            self.download_sites([subject])
        if courses:
            self.cyberlearn.download([subject["id"]])
        if not website and not courses:
            self.scan_requested.emit()

    def check_sites_automatically(self) -> None:
        """Called by a timer: download, quietly, the websites not checked for a while
        ("check_every" in config.json, daily by default). Q10: not in the minutes after the PC woke, or after a start
        by Windows (`wake`)."""
        if self.downloader is not None or self.analysis.asking or self.wake.waiting():
            return
        due = sites.due_for_check(self.conn, self.crawl_settings.check_every_hours)
        if due:
            self.download_sites(due, quiet=True)

    def download_sites(self, subjects: list, quiet: bool = False) -> None:
        """Start downloading these subjects' websites in the background (one download at a time).
        `quiet=True`: an automatic check, with no progress window and no result window."""
        if self.downloader is not None:
            if not quiet and self.downloader.quiet:
                # A quiet check runs in the background: show it, with the subjects you asked for,
                # and its result window at the end (your click is never lost).
                self.downloader.make_visible(subjects)
            return
        self.downloader = SiteDownloader(self.conn, self.etudes, self.crawl_settings, subjects, self, quiet,
                                         self.site_work)
        self.downloader.finished.connect(self._sites_downloaded)
        self.downloader.start()

    def _site_details_opened(self) -> None:
        """You opened the details of a quiet check: like "Check for updates now", its result shows at the end."""
        if self.downloader is not None and self.downloader.quiet:
            self.downloader.make_visible(sites.subjects_with_sites(self.conn))

    def _work_changed(self) -> None:
        if (self.site_work.busy or self.cyberlearn.work.busy) and not self.live_scan_timer.isActive():
            self.live_scan_timer.start()

    def _live_scan(self) -> None:
        """A quiet search for files during a download, so its files show at once. The question about
        analyzing them still comes at the end, with the download's result."""
        if not (self.site_work.busy or self.cyberlearn.work.busy):
            return   # it ended: its own search ran
        quiet = self.analysis.quiet
        self.analysis.quiet = True
        try:
            self.scan_requested.emit()
        finally:
            self.analysis.quiet = quiet

    def _sites_checked_quietly(self, results: list) -> None:
        """After an automatic check: save what changed and search for the files. If pages changed,
        the usual question asks you before analyzing them. No window if nothing changed. A site that
        could not be reached is tried again in an hour (O22: save_report)."""
        for subject, report in results:
            sites.save_report(self.conn, subject["id"], report)
        self.scan_requested.emit()
        self.refresh()

    def _sites_downloaded(self, results: list) -> None:
        """The downloads are finished: save what happened, search for the new files, then show the
        result with the AI offer for the new pages (Analyze all / Choose pages / Later)."""
        quiet = self.downloader.quiet
        self.downloader = None
        if quiet:
            self._sites_checked_quietly(results)
            return
        for subject, report in results:
            sites.save_report(self.conn, subject["id"], report)
        # The result window makes its own offer, so the search must not ask a second time.
        self.analysis.quiet = True
        try:
            self.last_renamed = 0
            self.scan_requested.emit()
            offer = self.analysis.offer_rows([subject["id"] for subject, _report in results])
            offer_text = self.analysis.offer_text(offer) if offer else ""
            dialog = CrawlReportDialog(self.conn, self.etudes, self.crawl_settings, results, offer_text, self,
                                       renamed=self.last_renamed, anyway=self.download_anyway)
            dialog.downloaded.connect(self.scan_requested)
            dialog.exec()
        finally:
            self.analysis.quiet = False
        if offer:
            self.analysis.answer_offer(offer, dialog.choice)
        done_with(dialog)
        self.refresh()
        self.offer_already_studied()

    def download_anyway(self, subject, report, results: list) -> None:
        """O18's "Download it anyway" in a download's result: its files that were too big, once, in the
        background; a small message says how it went, and the search for files shows them."""
        course_id = getattr(report, "course_id", 0)
        if course_id:
            self.cyberlearn.download_anyway(subject["id"], course_id, results)
            return
        row = self.conn.execute("SELECT id, name, start_url FROM subjects WHERE id = ?", (subject["id"],)).fetchone()
        if row is None or not row["start_url"]:
            return
        job = AnywayDownload(self.conn, self.etudes, self.crawl_settings, row, [result.url for result in results],
                             self)
        job.finished.connect(self._anyway_done)
        self.anyway_jobs.append(job)
        job.start()

    def _anyway_done(self, text: str) -> None:
        for job in [job for job in self.anyway_jobs if not job.thread.isRunning()]:
            self.anyway_jobs.remove(job)
            job.deleteLater()
        self.show_done(text)
        self.scan_requested.emit()

    # ----- starting in the middle of the year (the fix round, F3) -----

    def offer_already_studied(self) -> None:
        """"Where are you in your subjects?" by itself, once per subject that got many documents at once.
        Asked after a search for files (main.py) and after a download, only while this window is open
        and nothing else is being asked or downloaded."""
        if not self.isVisible() or self.isMinimized() or QApplication.activeModalWidget() is not None:
            return
        # A download's own search runs with the analysis quiet: its result window comes first.
        if self.site_work.busy or self.cyberlearn.work.busy or self.analysis.asking or self.analysis.quiet:
            return
        subjects = already_studied.subjects_to_ask(self.conn, date.today())
        if subjects:
            self.show_already_studied(subjects, by_itself=True)

    def show_already_studied(self, subjects: list[str], by_itself: bool = False) -> None:
        dialog = AlreadyStudiedDialog(self.conn, subjects, date.today(), self)
        saved = self.ask_already_studied(dialog)
        now = datetime.now()
        ticked, shown = dialog.ticked(), dialog.shown()
        done_with(dialog)
        if saved:
            already_studied.save(self.conn, ticked, shown, now)
        if saved or by_itself:
            already_studied.mark_asked(self.conn, subjects, now)   # it does not open by itself again
        if saved:
            self.show_done(t("already_saved", count=len(ticked)))
            self._progress_changed()

    # ----- the delete buttons (2026-11-18) -----

    def delete_subject(self, name: str) -> None:
        """"Delete subject": its folder goes to the Recycle Bin after "are you sure?"; what the app knows
        about it is kept (hidden), so a restore brings everything back."""
        row = sites.subject_by_name(self.conn, name)
        if row is None or not self.confirm(t("delete_subject_title"), t("delete_subject_ask", name=name)):
            return
        for (file_id,) in self.conn.execute("SELECT id FROM files WHERE subject_id = ?", (row["id"],)).fetchall():
            self._close_reader(file_id)
        if not deleting.delete_subject(self.conn, self.etudes, row["id"], datetime.now()):
            self.show_error(t("delete_failed", name=name))
            return
        self.show_done(t("deleted_done", name=name))
        if self.pages.currentWidget() in (self.subject_page, self.lecture_page) and self.subject_page.subject == name:
            self.show_page(PAGE_SUBJECTS)
        self._after_delete()

    def delete_file(self, file_id: int) -> None:
        """A file's "Delete": to the Recycle Bin after "are you sure?"; its data is kept (hidden)."""
        row = self.conn.execute("SELECT files.rel_path, subjects.name AS subject FROM files JOIN subjects"
                                " ON subjects.id = files.subject_id WHERE files.id = ?", (file_id,)).fetchone()
        if row is None:
            return
        name = PurePosixPath(row["rel_path"]).name
        if not self.confirm(t("delete_file_title"), t("delete_file_ask", name=name)):
            return
        self._close_reader(file_id)
        if not deleting.delete_file(self.conn, self.etudes, file_id, datetime.now()):
            self.show_error(t("delete_failed", name=name))
            return
        self.show_done(t("deleted_done", name=name))
        if self.pages.currentWidget() is self.lecture_page and self.lecture_page.file_id == file_id:
            self.show_subject(row["subject"])
        self._after_delete()

    def delete_selected_file(self) -> None:
        row = self.selected_file()
        if row is not None:
            self.delete_file(row["id"])

    def show_deleted(self) -> None:
        """"Deleted (N)": what you deleted, to restore it."""
        dialog = DeletedDialog(self.conn, self.etudes, self)
        dialog.restored.connect(self._after_delete)
        self.show_deleted_window(dialog)
        done_with(dialog)
        self._after_delete()

    def _close_reader(self, file_id: int) -> None:
        reader = self.readers.pop(file_id, None)
        if reader is not None:
            reader.close()

    def _after_delete(self) -> None:
        """Something was deleted or restored: search for files, and every page follows."""
        self.scan_requested.emit()
        self._refresh_pages(self.subject_page)
        self._dates_changed()

    def show_external_files(self) -> None:
        """The list of files on other sites, each with a Download button."""
        dialog = ExternalFilesDialog(self.conn, self.etudes, self.crawl_settings, self)
        dialog.downloaded.connect(self.scan_requested)
        dialog.exec()
        done_with(dialog)
        self.refresh()

    # ----- the selected file -----

    def selected_file(self) -> sqlite3.Row | None:
        """The file selected in the table, or None."""
        rows = sorted({item.row() for item in self.table.selectedItems()})
        return self.files[rows[0]] if rows else None

    def show_text(self) -> None:
        """Open the window with the text of the selected file."""
        row = self.selected_file()
        if row is not None:
            ocr_read = ocr_store.result_for(self.conn, row["sha256"])  # a scan's text
            dialog = TextDialog(self.etudes / row["rel_path"], study_store.name_of(row), self, ocr_read)
            dialog.exec()
            done_with(dialog)

    def show_analysis(self) -> None:
        """What the AI found in the selected file."""
        row = self.selected_file()
        if row is not None:
            dialog = AnalysisDialog(self.conn, row["id"], study_store.name_of(row), self.show_translation, self)
            dialog.exec()
            done_with(dialog)

    def analyze_file(self) -> None:
        """Ask to analyze the selected file (also one marked "not analyzed" or "failed"). A scan
        Windows OCR could not read gets the question about sending its page images."""
        row = self.selected_file()
        if row is not None:
            self.analysis.ask_files([row["id"]])

    def analyze_waiting(self) -> None:
        """The files waiting for analysis: the AI page (G3)."""
        self.show_ai_page()

    def _make_pending_products(self) -> None:
        """H2: the study products asked for files that were not analyzed then: their analysis is done now (P9: as
        many as today's calls allow; P11: they never undo "Remind me next time")."""
        self.study.make_pending()

    def show_ai_page(self, ticked: list | None = None) -> None:
        """The AI page; `ticked`: only these files come ticked (a file's "Analyze…", a download's "Choose…"). K21:
        an empty list ticks nothing (it never means "every waiting file")."""
        self.show_and_raise()
        self.show_page(PAGE_AI)
        if ticked is not None:
            self.ai_page.refresh(ticked)

    def ai_section(self, file_id: int, section_id: int, language: str, what: str) -> None:
        """K10, "Explain the part" / "Summary of the part" on the AI page: the lecture page at that part, then the
        usual question (the result shows there)."""
        if what == "explain":
            self.open_section(file_id, section_id, language)
            return
        self.open_section(file_id, section_id)
        row = study_store.document(self.conn, file_id)
        section = next((item for item in study_store.sections_of(self.conn, file_id) if item["id"] == section_id), None)
        if row is not None and section is not None:
            self.study.summarize_part(row, section, language)

    def edit_name(self) -> None:
        """Ask for a new display name for the selected file (the real file is not renamed)."""
        row = self.selected_file()
        if row is None:
            return
        text, ok = QInputDialog.getText(
            self, t("edit_name_title"), t("edit_name_prompt"), QLineEdit.EchoMode.Normal, study_store.name_of(row)
        )
        if ok:
            self.set_name(row["id"], text)

    def set_name(self, file_id: int, text: str) -> None:
        """Save your display name (empty = automatic name again), then refresh."""
        db.set_manual_name(self.conn, file_id, text)
        self.refresh()

    def update_fiches(self) -> None:
        """Rebuild the Fiche de cours of every subject whose data changed (no AI). Not while an
        analysis runs: its "What changed" box would then miss the rest of the run."""
        if self.analysis.thread is not None:
            return  # done when the run ends (results_saved)
        if fiche.update_all(self.conn, self.etudes, self.show_translation, self.analysis.provider.name):
            self.refresh()  # the cards show the "Fiche de cours" button

    def open_file(self, path: Path) -> None:
        """Open a file (the fiche PDF) in its usual program."""
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def open_folder(self) -> None:
        """Open the Etudes folder in Windows Explorer."""
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.etudes)))

    def working(self) -> bool:
        """K20: something runs that a restart would cut: an AI call, a study product, OCR, a download, a reading
        of the calendar."""
        return bool(self.analysis.running or self.study.running or self.ocr.is_busy() or self.downloader is not None
                    or self.cyberlearn.busy() or self.calendar.busy())

    def show_and_raise(self) -> None:
        """Show the window in front of the other windows, up to date (the greeting, "in 3 days"). 42a: also in
        front of the other programs' windows (from a pop-up card, Windows left it behind them)."""
        self.refresh()
        if not self.isVisible():
            motion.restart()  # the window opens: its rings and bars fill up again (D1)
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()
        to_front(self)
        self.keep_on_screen()

    # ----- the window stays reachable (2026-11-19) -----

    def keep_on_screen(self) -> None:
        """The window's top strip (where Windows draws its 3 buttons) always on the screen. On 2026-11-19 the
        window was found with its top above the screen: it could no longer be moved, minimized or closed.
        A window larger than the screen's free area is made smaller first."""
        if self.isMaximized() or self.isFullScreen() or self.isMinimized() or not self.isVisible():
            return
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        area, frame = screen.availableGeometry(), self.frameGeometry()
        extra_width, extra_height = frame.width() - self.width(), frame.height() - self.height()
        width, height = min(frame.width(), area.width()), min(frame.height(), area.height())
        if (width, height) != (frame.width(), frame.height()):
            self.resize(width - extra_width, height - extra_height)
            frame = self.frameGeometry()
        x = min(max(frame.left(), area.left()), area.left() + area.width() - frame.width())
        y = min(max(frame.top(), area.top()), area.top() + area.height() - frame.height())
        if (x, y) != (frame.left(), frame.top()):
            self.move(x, y)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not getattr(self, "_watching_screens", False):
            # Another screen, another size or a taskbar that moved: the window is checked again.
            self._watching_screens = True
            handle = self.windowHandle()
            if handle is not None:
                handle.screenChanged.connect(self._screen_changed)
            for screen in QApplication.screens():
                screen.availableGeometryChanged.connect(self._screen_changed)
        self._build_what_waited()   # 32c: before the first paint, so no old content shows
        QTimer.singleShot(0, self.keep_on_screen)
        QTimer.singleShot(0, self._refresh_today)   # P43: back from the tray: Today follows the clock again

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            QTimer.singleShot(0, self.keep_on_screen)   # back from maximized or minimized
            QTimer.singleShot(0, self._refresh_today)

    def _screen_changed(self, *_arguments) -> None:
        QTimer.singleShot(0, self.keep_on_screen)

    def _show_waiting(self, count: int) -> None:
        self.analyze_button.setText(t("analyze_waiting", count=count))
        self._waiting_count = count
        self._show_ai_count()

    def _show_ai_count(self) -> None:
        """K23: beside "AI", what is in the queue while something is (it runs or waits); else the files waiting."""
        queued = (self.analysis.queued_count() + len(self.analysis.running) + len(self.study.product_queue)
                  + study_store.pending_count(self.conn))
        self.sidebar.set_count(PAGE_AI, queued or getattr(self, "_waiting_count", 0))

    def _update_buttons(self) -> None:
        """The file buttons only work when a file is selected (and when they make sense for it)."""
        row = self.selected_file()
        state = self.analysis.state(row) if row is not None else ""
        rules = (
            (self.show_text_button, row is not None, "select_file_hint"),
            (self.edit_name_button, row is not None, "select_file_hint"),
            (self.delete_file_button, row is not None, "select_file_hint"),
            (self.show_analysis_button, state == "done", "hint_not_analyzed"),
            (self.analyze_file_button, state in ("waiting", "skipped", "failed", "needs_images"), "hint_cannot_analyze"),
        )
        for button, enabled, hint in rules:
            button.setEnabled(enabled)
            button.setToolTip("" if enabled else t("select_file_hint" if row is None else hint))


def subject_subtitle(files: int, start_url: str) -> str:
    """The small line under a subject's name: '12 file(s) · elearning.hefr.ch' (the website's
    name, if the subject has one)."""
    site = urlsplit(start_url).hostname if start_url else None
    if site:
        return t("subject_files_site", count=files, site=site)
    return t("subject_files", count=files)


def done_text(conn: sqlite3.Connection, what: str, section_id: int, minutes: int = 0) -> str:
    """The text of the small "done" message (part D1) after a progress click:
      "studied"  'Section studied · 3 of 8 · about 25 min left in this lecture'
      "time"     '15 min added · 35 min on this section'
      "hard"     'Marked as a hard part'"""
    if what == "studied":
        numbers = progress_store.document_left(conn, section_id)
        if numbers is None:
            return t("toast_studied")
        kind, studied, count, left = numbers
        where = "lecture" if kind == "cours" else "document"
        if studied >= count:
            rest = t("toast_finished_" + where)
        else:
            rest = t("toast_left_" + where, time=study_time(left)) if left else ""
        return i18n.facts(t("toast_studied"), t("toast_count", studied=studied, count=count), rest)
    if what == "time":
        mine = progress_store.section_progress(conn, [section_id]).get(section_id, SectionProgress())
        return i18n.facts(t("toast_time_added", time=study_time(minutes)),
                          t("toast_time_total", time=study_time(mine.seconds // 60)))
    if what == "hard":
        return t("toast_hard")
    return ""


def file_tooltip(row: sqlite3.Row) -> str:
    """'Real file: Analyse/C1.pdf' (+ a note if you edited the name)."""
    tooltip = t("tooltip_real_file", path=row["rel_path"])
    if row["name_source"] == "manual":
        tooltip += "\n" + t("name_edited")
    elif row["name_source"] == "ai":
        tooltip += "\n" + t("name_from_ai")
    return tooltip


def format_date(iso_text: str) -> str:
    """'2026-11-07T14:10:00' -> '07.11.2026 14:10' (Swiss style)."""
    return datetime.fromisoformat(iso_text).strftime("%d.%m.%Y %H:%M")
