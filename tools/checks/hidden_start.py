"""TEMPLATE of the batch of checks (STATUS.md, "Checks and tidying that wait"). Last used on 2026-12-01 for the
round of points 38 to 40: CheckedWindow.check() below holds THAT batch's checks; for a new batch, replace them, keep
the rest (Q8's replay of the real websites, offline, is in git: commit bb3ea23; R4's checks: commit 932cee6; round 1's:
commit 0426126; round 2's: commit 011512c; round 3's: commit 98ba1f3; round 4 part 1's: commit 5107f39; round 4 part
2's: commit 166e5bd; C1's: ecbbbe4; C2's: c8aa794; C3's: f65e256; the round of points 32 to 37's: 7156eb7). The installed program (Revi.exe) has its own
check: tools/checks/frozen_start.py.
Since round 1 every other window shown as a plain window (a part of a page with no parent: R9) is kept off the screen
and said. A second argument "look" starts the copy with N3's other look (purple, large text, compact, less round);
"first" starts on an EMPTY work folder instead of the copies (a first start: the welcome, V5, answered in Arabic;
none of the user's data is read). Since round 4 the shortcut folders and PowerShell are pretend ones (V1 makes old
shortcuts again at a start).
One real start of the app, hidden, on COPIES of the user's data, in dark mode and Arabic. Nothing on the screen (the
tooltips too), no internet, no AI, no sound, no real Recycle Bin, no start again, no real `claude` command; the
calendar's address (it holds a key) is left out of the copy.
Run (the user's own copy of the app may stay open: the copies have their own lock):
    .venv/Scripts/python tools/checks/hidden_start.py <work folder OUTSIDE the project, e.g. in a temp folder>
Since C1 the user's data are the installed Revi's (`%LOCALAPPDATA%\\Revi`: config.json and data\\study.db, read only;
the project has none since 2026-12-01). It copies the database (SQLite's own copy) and the whole Etudes folder (about
250 MB) into the work folder, and deletes those copies at the end (P7); the pictures stay in <work folder>/shots:
delete them once looked at. A work folder that is not safe to empty is refused (tools/checks/work_folder.py). Check
at the end that the real database kept its step."""
import gc
import json
import logging
import os
import shutil
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT))
os.chdir(PROJECT)
os.environ.pop("QT_QPA_PLATFORM", None)
from app.paths import home_of  # noqa: E402
from tools.checks.work_folder import MARK, refused  # noqa: E402

HOME = home_of(True, os.environ)   # the installed Revi's data folder, %LOCALAPPDATA%\Revi
WORK = Path(sys.argv[1])
SHOTS = WORK / "shots"
BIN = WORK / "bin"
SECOND = WORK / "second"
REAL_DB = f"file:{quote((HOME / 'data' / 'study.db').as_posix(), safe='/:')}?mode=ro"   # read only, never written

# ----- the copies -----
config = json.loads((HOME / "config.json").read_text(encoding="utf-8"))
etudes = Path(config["etudes_folder"])
problem = refused(WORK, PROJECT, etudes, Path.home()) or refused(WORK, HOME, etudes, Path.home())
if problem:
    raise SystemExit(f"refused work folder {WORK}: {problem}")
real_version = sqlite3.connect(REAL_DB, uri=True).execute("PRAGMA user_version").fetchone()[0]
REAL_CONFIG = (HOME / "config.json").read_bytes()   # compared at the end: the real settings never change
MODE = sys.argv[2] if len(sys.argv) > 2 else ""
LOOK, FIRST = MODE == "look", MODE == "first"
if WORK.exists():
    shutil.rmtree(WORK)
(WORK / "data").mkdir(parents=True)
(WORK / MARK).write_text("made by tools/checks/hidden_start.py: the next run may empty this folder\n", encoding="utf-8")
for folder in (SHOTS, BIN, SECOND):
    folder.mkdir()
if FIRST:   # V5: no settings, no database, an empty course folder: none of the user's data
    (WORK / "data").rmdir()
    (WORK / "Etudes").mkdir()
else:
    # SQLite's own copy: a copy of the file itself could catch the user's running app in the middle of a write.
    source, copy = sqlite3.connect(REAL_DB, uri=True), sqlite3.connect(WORK / "data" / "study.db")
    source.backup(copy)
    copy.close()
    source.close()
    started = time.monotonic()
    shutil.copytree(config["etudes_folder"], WORK / "Etudes")
    print(f"copied the course folder in {time.monotonic() - started:.0f} s")
    config.update({"etudes_folder": str(WORK / "Etudes"), "theme": "dark", "interface_language": "ar",
                   "movements": False, "second_backup_folder": str(SECOND)})
    if LOOK:   # N3: the other look, read at the start
        config["look"] = {"accent": "purple", "text_size": "large", "spacing": "compact", "corners": "less"}
    if isinstance(config.get("cyberlearn"), dict):
        config["cyberlearn"]["calendar_url"] = ""   # it holds a key: never copied
    (WORK / "config.json").write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")

# ----- nothing on the screen, no internet, no AI, no sound, no Recycle Bin, no start again, no claude command -----
import main  # noqa: E402
from PySide6.QtCore import QEvent, QObject, QTimer, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

main.CONFIG_PATH, main.DATA_DIR = WORK / "config.json", WORK / "data"
main.DB_PATH, main.LOCK_PATH = WORK / "data" / "study.db", WORK / "data" / "app.lock"
if FIRST:   # V5: the settings a first start writes, but in dark mode and without movements, as the copies have
    from app import config as settings

    settings.DEFAULTS.update({"theme": "dark", "movements": False})

# V1: never the real Startup folder, Start menu or PowerShell: pretend ones (with an old shortcut in each, but at a
# first start), and the shortcuts "made" are listed.
from app import autostart, windows_id  # noqa: E402

SHORTCUTS = WORK / "shortcuts"
for folder in ("Startup", "Programs"):
    (SHORTCUTS / folder).mkdir(parents=True)
    if not FIRST:
        (SHORTCUTS / folder / autostart.OLD_NAMES[0]).write_bytes(b"an old shortcut, made by the check")
autostart.startup_folder = lambda: SHORTCUTS / "Startup"
autostart.start_menu_folder = lambda: SHORTCUTS / "Programs"
links_made: list[dict] = []


def pretend_powershell(command, environment) -> None:
    links_made.append({key: environment[key] for key in ("SA_LINK", "SA_TARGET", "SA_ARGUMENTS", "SA_ICON")})
    Path(environment["SA_LINK"]).write_bytes(b"made by the check's pretend PowerShell")


autostart.run = pretend_powershell
# V3: the id is given to this check's own process (its windows are never on the screen); what Windows answers is said.
real_set_app_id = windows_id.set_app_id
app_id: list = []
windows_id.set_app_id = lambda: app_id.append(real_set_app_id()) or app_id[-1]


def logs() -> None:
    logging.basicConfig(level=logging.WARNING, stream=sys.stdout, format="LOG %(name)s: %(message)s")
    for name in ("app.ui.screen_watch", "app.versions", "main", "app.backup", "app.ui.wake_watch"):
        logging.getLogger(name).setLevel(logging.INFO)


main.setup_logging = logs

from app import deleting  # noqa: E402
from app.ai import connection  # noqa: E402
from app.ai.provider import NotAvailable  # noqa: E402
from app.ui import calendar_control, popup_card, popup_control, screen_watch, study_control, tray  # noqa: E402
from app.ui.analysis_control import AnalysisController  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402

report: list[str] = []
pictures: list[str] = []   # the names of the next windows' pictures: each one drawn hidden, then answered by Esc
tray.TrayIcon.show = lambda self: None
tray.TrayIcon.showMessage = lambda self, *args, **kwargs: None
AnalysisController.after_scan = lambda self: None
asked: list = []   # the questions before the AI: (title, text, details); every one answered "no" (nothing is sent)


def record_ask(_parent, title, text, details, _yes, _no) -> bool:
    asked.append((title, text, details))
    return False


study_control.ask_first = record_ask
popup_control.play_sound = lambda: None
screen_watch.ScreenWatch._start_again = lambda self: report.append("WOULD START AGAIN (screen)")
SUBSCRIPTION = connection.ClaudeState(True, True, True, "pro", datetime.now() + timedelta(days=28),
                                       email="student@example.org")   # made up: never the user's own
connection.check = lambda program, run=None, **_options: SUBSCRIPTION


def pretend_bin(path: Path) -> str:
    target = BIN / f"$R{path.name}"   # Windows' name for an item of the Recycle Bin (P6 restores only those)
    shutil.move(str(path), str(target))
    return str(target)


deleting.move_to_trash = pretend_bin


def no_internet(*_args, **_kwargs):
    raise OSError("no internet in a check")


calendar_control.fetch = no_internet
MainWindow.check_sites_automatically = lambda self: None
MainWindow.offer_already_studied = lambda self: None
original_card_init = popup_card.PopupCard.__init__


def hidden_card(self, *args, **kwargs):
    original_card_init(self, *args, **kwargs)
    self.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)


popup_card.PopupCard.__init__ = hidden_card


def no_dialog(self):
    name = pictures.pop(0) if pictures else ""
    report.append(f"a window would have opened: {type(self).__name__} {self.windowTitle()!r}")
    if name:   # drawn hidden, as it would look, then closed like Esc
        self.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        self.show()
        shoot(self, name)
        self.hide()
    return QDialog.DialogCode.Rejected


QDialog.exec = no_dialog


class HiddenTips(QObject):
    """Installed after SoftToolTips, so it sees a tooltip first: never on the screen."""

    def eventFilter(self, watched, event) -> bool:
        if (event.type() == QEvent.Type.Polish and watched.isWidgetType()
                and watched.metaObject().className() == "QTipLabel"):
            watched.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        return False


def shoot(widget, name: str, wait: bool = True) -> None:
    for _ in range(8 if wait else 0):
        QApplication.processEvents()
    widget.grab().save(str(SHOTS / f"{name}.png"))
    report.append(f"picture {name} ({widget.width()}x{widget.height()})")


# V5: the welcome's windows, drawn hidden; at a first start answered in Arabic (the course folder: the empty copy, your
# first language changed, ChatGPT as the AI), on the copies of the user's data closed (it must not come at all).
from app.ui import welcome  # noqa: E402

welcomed: list[str] = []


def answer_welcome(dialog) -> bool:
    from PySide6.QtWidgets import QPushButton

    dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    dialog.show()
    if isinstance(dialog, welcome.LanguageDialog):
        shoot(dialog, "welcome_1_language")
        welcomed.append(f"the language window (Enter keeps {dialog.chosen!r})")
        if not FIRST:
            dialog.hide()
            return False
        dialog.findChild(QPushButton, "welcome_language:ar").click()
        return True
    shoot(dialog, "welcome_2_choices")
    shown = dialog.chosen()
    dialog.pick_folder = lambda start: str(WORK / "Etudes")
    dialog.findChild(QPushButton, "welcome_choose_folder").click()
    dialog.fields["student_language"].setText("Kurdish")
    dialog.ai_buttons["chatgpt"].setChecked(True)
    shoot(dialog, "welcome_2_filled")
    welcomed.append(f"the choices window: shown {shown}; Start with {dialog.chosen()}")
    dialog.hide()
    return True


welcome.ask_window = answer_welcome


class CheckedWindow(MainWindow):
    def __init__(self, *args, **kwargs):
        QApplication.instance().installEventFilter(stray_windows)   # R9: before the pages are built
        super().__init__(*args, **kwargs)
        self.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        self.hidden_tips = HiddenTips(self)
        QApplication.instance().installEventFilter(self.hidden_tips)
        provider = self.analysis.provider
        for name in ("extract", "extract_images"):
            if hasattr(provider, name):
                setattr(provider, name, lambda *args, **kwargs: (_ for _ in ()).throw(NotAvailable("offline", "check")))
        # R4: every AI made later never sends either, and no AI's own tool, key or model on this PC is read for real.
        make = self.analysis.choice.make

        def never_sends(name, settings):
            made = make(name, settings)
            for method in ("extract", "extract_images"):
                setattr(made, method, lambda *args, **kwargs: (_ for _ in ()).throw(NotAvailable("offline", "check")))
            return made

        self.analysis.choice.make = never_sends
        self.pretend_states = {"chatgpt": connection.ClaudeState(True, True, True),
                               "gemini": connection.ClaudeState(True, True, True)}
        from app.ai.ollama import LocalState

        self.pretend_states["ollama"] = LocalState(True, True, True, models=("gemma3:12b",))
        for name in list(self.tools.readers):
            self.tools.readers[name] = lambda program, name=name: self.pretend_states[name]
        # After the first search (and K20's first checks); a first start's empty folder is searched at once.
        QTimer.singleShot(12000 if FIRST else 25000, self.check)

    def settle(self, done, seconds: float = 30) -> bool:
        """Let Qt work until `done()` (a background thread's message), at most `seconds`."""
        deadline = time.monotonic() + seconds
        while not done() and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.02)
        return done()

    def check(self) -> None:
        """The checks of the round of points 38 to 40 (2026-12-08), in dark Arabic at the real scale, on copies of the
        installed Revi's data: the database's step (no new one); every page opens (the sidebar's, each subject, three
        lectures with their parts, the week and the months, exam mode and a similar exam, "Deleted (N)") with no error
        of the app (C1's); 40: a clock on every card on the screen, its menu's four times; 38b: the school account's
        card, its address first; 39: the panels, the done message and a question are pop-up cards, a panel's card
        under its button; pictures to look at; no welcome; no plain window but the main window (R9). No internet, no
        AI. (The previous round's checks: commit 7156eb7.)"""
        steps = ([self.check_first_start] if FIRST else
                 [self.check_database, self.check_pages, self.check_round])
        steps += [self.check_welcome, self.check_stray_windows]
        self.resize(1463, 866)
        for step in steps:
            try:
                step()
            except Exception as error:  # the report must come out anyway, and the next steps still run
                import traceback
                report.append(f"ERROR in {step.__name__}: {error!r}\n{traceback.format_exc()}")
        report.append(f"V3: Windows took the app's id: {app_id}")
        report.append(f"C1: the app's own errors (sys.excepthook): {app_errors or 'none'}")
        report.append(f"the questions before the AI (all answered no): {[title for title, _text, _details in asked]}")
        QApplication.quit()

    def check_database(self) -> None:
        """C1 has no new step: the copy stays at the step of round 2 (41)."""
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        files = sum(1 for path in (WORK / "Etudes").rglob("*") if path.is_file())
        known = self.conn.execute("SELECT COUNT(*) FROM files WHERE deleted_at IS NULL").fetchone()[0]
        report.append(f"database: the copy at step {version}; the copied course folder holds {files} files, the"
                      f" database knows {known}")

    def name_report(self) -> str:
        """V1: the application's name, the window's (Qt's, the one the app writes in Arabic, Windows'), the tray's."""
        from PySide6.QtWidgets import QLabel, QSystemTrayIcon

        written = self.findChild(QLabel, "title_strip_name")
        trays = QApplication.instance().findChildren(QSystemTrayIcon)
        return (f"the application {QApplication.applicationName()!r}; the window: Qt's {self.windowTitle()!r}, the"
                f" app's {written.text() if written is not None else None!r}, Windows' {self.accessibleName()!r};"
                f" the tray {[tray.toolTip() for tray in trays]}")

    def show_unexpected_error(self, error: BaseException) -> None:
        """C1: every error main.py's sys.excepthook hands the window is said in the report."""
        app_errors.append(repr(error))
        super().show_unexpected_error(error)

    def opens(self, name: str, opener) -> None:
        """One page opened (or one view of it), the events let through; an exception is said and the others go on."""
        try:
            opener()
            for _ in range(4):
                QApplication.processEvents()
            pages_opened.append(name)
        except Exception as error:
            report.append(f"C1: {name} did not open: {error!r}")

    def check_pages(self) -> None:
        """C1 changed no look and no behaviour: every page opens on the copies of the user's own data, the parts the
        round touched among them (the lecture page's list, header button, parts and questions; the study blocks of
        Today, the week and exam mode; the months; "Deleted (N)")."""
        from datetime import date

        from app import dates_store
        from app.ui import main_window
        from app.ui.lecture_page import NOTES, OVERVIEW

        for key in main_window.PAGES:
            if key not in (main_window.PAGE_SUBJECT, main_window.PAGE_LECTURE, main_window.PAGE_EXAM,
                           main_window.PAGE_MOCK):
                self.opens(key, lambda key=key: self.show_page(key))
        self.opens("today, the week", lambda: (self.show_page(main_window.PAGE_TODAY), self.today_page.show_view(1)))
        shoot(self, "today_week")
        self.opens("today, the week's month", lambda: self.today_page.set_dates_view("month"))
        self.opens("today, one day again", lambda: (self.today_page.set_dates_view("list"),
                                                     self.today_page.show_view(0)))
        self.opens("deadlines, the month", lambda: self.show_dates_day(date.today()))
        self.opens("deadlines, the list", lambda: self.deadlines_page.set_view("list"))
        subjects = [row["name"] for row in self.conn.execute(
            "SELECT name FROM subjects WHERE active = 1 AND deleted_at IS NULL ORDER BY name")]
        for name in subjects:
            self.opens(f"subject {name}", lambda name=name: self.show_subject(name))
        shoot(self, "subject")
        lectures = [row[0] for row in self.conn.execute(
            "SELECT files.id FROM files WHERE files.document_type = 'cours' AND files.deleted_at IS NULL"
            " AND EXISTS (SELECT 1 FROM sections WHERE sections.file_id = files.id) ORDER BY files.id LIMIT 3")]
        for file_id in lectures:
            self.opens(f"lecture {file_id}", lambda file_id=file_id: self.show_lecture(file_id))
            keys = [key for key in self.lecture_page.list.items if key.startswith("section:")][:2]
            for key in [OVERVIEW, NOTES] + keys:
                if key in self.lecture_page.list.items:
                    self.opens(f"lecture {file_id}, {key}", lambda key=key: self.lecture_page.choose(key))
        if lectures:
            self.opens("a lecture's first part", lambda: self.lecture_page.choose(
                next(key for key in self.lecture_page.list.items if key.startswith("section:"))))
            shoot(self, "lecture")
        exams = [item for item in dates_store.deadline_items(self.conn) if item.kind == "examen"]
        if exams:
            self.opens("exam mode", lambda: self.show_exam(exams[0]))
        mock = self.conn.execute("SELECT id FROM mock_exams ORDER BY id LIMIT 1").fetchone()
        if mock is not None:
            self.opens("a similar exam", lambda: self.show_mock(mock[0]))
        self.opens("Deleted (N)", self.show_deleted)
        report.append(f"C1: {len(pages_opened)} pages and views opened ({len(subjects)} subjects, {len(lectures)}"
                      f" lectures, exam mode {bool(exams)}, a similar exam {mock is not None}):")
        report.append("    " + "; ".join(pages_opened))

    def check_round(self) -> None:
        """40: every pop-up card on the screen has its clock (`popup_snooze`), whose menu holds four times. 38b: the
        school account's card in Settings: its address (the copy's) first, then the login, its reminder, the pause
        (no longer in Advanced) and the calendar. 39: the help and work panels, the done message and a question are
        pop-up cards (`Card`); the help panel's card right under Today's "?"; pictures."""
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QDialog, QLineEdit, QPushButton

        from app.ui import main_window, widgets
        from app.ui.popup_card import PopupCard
        from app.ui.work_progress import Work, WorkPanel

        cards = list(self.popups.cards.values())
        menus = []
        PopupCard.show_menu = lambda card, menu, button: menus.append([action.text() for action in menu.actions()])
        for card in cards:
            clock = card.findChild(QPushButton, "popup_snooze")
            if clock is not None:
                clock.click()
        report.append(f"40: {len(cards)} card(s) on the screen, with a clock: "
                      f"{[card.findChild(QPushButton, 'popup_snooze') is not None for card in cards]}; menus {menus}")
        if cards:
            shoot(cards[0], "popup_card_clock")
        self.opens("38b: Settings", lambda: self.show_page(main_window.PAGE_SETTINGS))
        card = self.settings_page.findChildren(widgets.Card, "settings:cyberlearn")[0]
        names = []

        def walk(layout) -> None:
            for index in range(layout.count()):
                item = layout.itemAt(index)
                if item.widget() is not None:
                    names.append(item.widget().objectName())
                elif item.layout() is not None:
                    walk(item.layout())

        walk(card.layout())
        wanted = ["school_site", "login_state", "login_reminder_days", "school_delay_seconds", "calendar_url"]
        site = card.findChild(QLineEdit, "school_site")
        report.append(f"38b: the school account's card, in order: {[name for name in names if name in wanted]};"
                      f" its address {site.text() if site is not None else None!r}")
        shoot(card, "school_account_card")
        self.opens("39: Today", lambda: self.show_page(main_window.PAGE_TODAY))
        button = self.today_page.findChild(QPushButton, "page_help")
        panel = widgets.HelpPanel(button.toolTip(), lambda: None, self)
        panel.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        panel.show_under(button)
        start = button.mapToGlobal(QPoint(0, 0))
        body = panel.body.geometry().translated(panel.pos())
        report.append(f"39: the help panel: a Card {isinstance(panel.body, widgets.Card)}; its card's top"
                      f" {body.top()} under the button's bottom {start.y() + button.height()}, its right"
                      f" {body.right() + 1} and the button's {start.x() + button.width()}")
        shoot(panel, "help_panel")
        panel.close()
        work = Work("39", self)
        work.begin(lambda: None, "39: " + "a long step of a long work, " * 3)
        panel = WorkPanel(work, self)
        panel.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        panel.show_under(button)
        report.append(f"39: a work's panel: a Card {isinstance(panel.body, widgets.Card)}")
        shoot(panel, "work_panel")
        work.end()
        self.show_done("39: the done message")
        for _ in range(4):
            QApplication.processEvents()
        report.append(f"39: the done message: a Card {isinstance(self.toast.card, widgets.Card)}, shown"
                      f" {self.toast.isVisible()}")
        found = []
        exec_ = QDialog.exec
        QDialog.exec = lambda dialog: found.append(dialog.findChild(widgets.Card, "question_card") is not None) or 0
        try:
            widgets.question(self, "Revi", "39?", "", [("no", "No", False), ("yes", "Yes", True)])
        finally:
            QDialog.exec = exec_
        report.append(f"39: a question in a pop-up card: {found}")

    def check_first_start(self) -> None:
        """V5: a first start answered in Arabic: what config.json holds, the app's language, direction and font, the
        new database, no shortcut made."""
        from app import i18n
        from app.ui.theme import theme

        saved = json.loads((WORK / "config.json").read_text(encoding="utf-8"))
        ai = saved["ai"]
        report.append(f"V5: config.json: language {saved['interface_language']!r}, translation"
                      f" {saved['translation_language']!r}, theme {saved['theme']!r}, accent {saved['look']['accent']!r},"
                      f" defaults_version {saved.get('defaults_version')!r}, school {ai['school']!r}, course files"
                      f" {ai['material_language']!r}, first language {ai['student_language']!r}, folder"
                      f" {saved['etudes_folder'] == (WORK / 'Etudes').as_posix()} (the empty copy), my AIs {ai['my_ais']},"
                      f" one AI {ai['one_ai']!r}, split {ai['split']}")
        report.append(f"V5: the app: language {i18n.LANGUAGE!r}, right to left"
                      f" {QApplication.layoutDirection() == Qt.LayoutDirection.RightToLeft}, font"
                      f" {theme.current().font().family()!r}, the AI of the analysis"
                      f" {self.analysis.choice.name_for('analysis')!r}")
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        report.append(f"V5: a new database at step {version}; shortcuts made {len(links_made)}")
        report.append(f"V1: {self.name_report()}")
        shoot(self, "first_main_window")

    def check_welcome(self) -> None:
        report.append(f"V5: the welcome's windows: {welcomed or 'none (the copy has its settings)'}")

    def check_stray_windows(self) -> None:
        """R9: the windows shown as plain windows since the start (a part of a page with no parent): none expected."""
        report.append(f"R9: plain windows shown other than the main window: {stray or 'none'}")


# R9: a plain window other than the main window (a part of a page with no parent) is kept off the screen and said.
stray: list[str] = []
app_errors: list[str] = []     # C1: what main.py's sys.excepthook handed the window
pages_opened: list[str] = []   # C1: the pages and views that opened


class StrayWindows(QObject):
    def eventFilter(self, watched, event) -> bool:
        if (event.type() in (QEvent.Type.Polish, QEvent.Type.Show) and watched.isWidgetType() and watched.isWindow()
                and watched.windowType() == Qt.WindowType.Window and type(watched).__name__ != "CheckedWindow"):
            watched.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            if event.type() == QEvent.Type.Show:
                stray.append(f"{type(watched).__name__} {watched.objectName()!r}")
        return False


stray_windows = StrayWindows()   # installed by CheckedWindow before the main window is built
# R11: the title bar's filter as main.py installs it; what it would do is noted, never done.
from app.ui import title_buttons  # noqa: E402

real_install = title_buttons.install


def noted_install(app):
    made = real_install(app)
    if made is not None:
        made.later = lambda action: report.append(f"R11: the filter WOULD {action.__name__}")
    return made


title_buttons.install = noted_install
# P43: the copy's own pipe (its name comes from the copy's lock): what reaches it is said in the report.
from app import single_copy  # noqa: E402

first_read = single_copy.FirstCopy._read


def heard(self, socket) -> None:
    report.append("P43: the copy's pipe got a message")
    first_read(self, socket)


single_copy.FirstCopy._read = heard
# P43: what still runs at quit is said; the check's own process must go on to its report and delete the copies, so
# main.py's last step (os._exit) is not taken here: the process's own exit code then shows whether Python's end
# still crashes (0xC0000409).
running = MainWindow.running_threads


def said_running(self) -> list[str]:
    left = running(self)
    report.append(f"P43: still running at quit: {left or 'nothing'}")
    return []


CheckedWindow.running_threads = said_running
main.MainWindow = CheckedWindow
code = main.main()
print("exit code", code)
print("\n".join(report))
copied = sqlite3.connect(str(WORK / "data" / "study.db"))
copy_version = copied.execute("PRAGMA user_version").fetchone()[0]
copied.close()
after = sqlite3.connect(REAL_DB, uri=True).execute("PRAGMA user_version").fetchone()[0]
print(f"the real database: step {real_version} before, {after} after; the copy: step {copy_version}")
print(f"the real config.json unchanged: {(HOME / 'config.json').read_bytes() == REAL_CONFIG} (the user's"
      f" own Revi may write it meanwhile)")
# P7: the copies hold the user's course files and data: deleted now; the pictures stay for the review. The log is
# closed first: Windows does not delete an open file (on 2026-11-25 the copy's data folder stayed behind). The
# window's database connection closes when Python collects it; a folder still held is tried once more.
logging.shutdown()
gc.collect()
MADE = (WORK / "Etudes", WORK / "data", BIN, SECOND, SHORTCUTS)
for attempt in range(2):
    for made in MADE:
        shutil.rmtree(made, ignore_errors=True)
    if not any(made.exists() for made in MADE):
        break
    time.sleep(2)
(WORK / "config.json").unlink(missing_ok=True)
left = [str(made) for made in MADE if made.exists()]
print(f"NOT DELETED, delete them by hand: {left}" if left else
      f"the copies were deleted; the pictures are in {SHOTS} (delete them once looked at)")
