"""
Revi (called Study Assistant until round 4): the starting point of the app.

Run it from the project folder with:
    .venv\\Scripts\\python main.py
Windows starts it with "--autostart" (Stage 16: only the tray icon then); "Restart now" on the
Settings page starts it again with "--restarted". K20: a start again because of the screen's scale adds
"--screen" (and "--hidden": only the tray icon, as nothing was open). V5: "--welcome" shows the first start's welcome
again (quit the running copy first: a second start only opens its window). V4: an installed copy is Revi.exe
(packaging/revi.py starts this file); "--moved" is its start again once your earlier data were brought.
"""
import copy
import logging
import os
import signal
import sys
import time
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QLockFile, QProcess, Qt, QTimer
from PySide6.QtWidgets import QApplication

from app import (ai, autostart, backup, db, display_name, earlier_copy, i18n, program, scanner, single_copy, versions,
                 windows_id)
from app.config import ConfigError, DEFAULTS, load_config, settings_group
from app.i18n import t
from app.logs import setup_logging
from app.paths import CONFIG_PATH, DATA_DIR, DB_PATH, HOME_DIR, LOCK_PATH, LOG_PATH
from app.ui import app_icon, motion, title_buttons, welcome, window_cursor
from app.ui.date_rows import local_date
from app.ui.main_window import PAGE_SETTINGS, MainWindow
from app.ui.screen_watch import ScreenWatch
from app.ui.theme import theme
from app.ui.tray import TrayIcon
from app.ui.widgets import SoftToolTips, question
from app.web.crawler import CrawlSettings

logger = logging.getLogger("main")
# K20: started by Windows, the app waits this long first: right after the logon (or a new display driver) Windows
# may still be setting the screen's scale, and Qt reads it once, when the app begins.
AUTOSTART_WAIT_SECONDS = 20
# P5: True once the app runs (its event loop): an error after that is not a failed start.
_running = False
# V4: an installed copy starts again with your earlier data (it waits for the lock, as "--restarted").
MOVED = "--moved"


def main() -> int:
    """P5: a start that fails says why, in the log at once and in one plain message: a start from the Start menu or
    by Windows has no console where Python's own message could be read."""
    windows_id.set_app_id()   # V3: before any window, so the taskbar shows Revi's icon, not Python's
    windows_id.hold_mutex()   # V4: the installer asks to quit a running Revi first
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)   # V4: an installed copy's %LOCALAPPDATA%\Revi too
        setup_logging()
    except OSError as error:
        start_failed(error)
        return 1
    sys.excepthook = log_only   # until the window's own one (below)
    try:
        return _run()
    except Exception as error:
        if _running:
            logger.exception("The app ended with an error")
        else:
            logger.exception("The app could not start")
            start_failed(error)
        return 1


def log_only(kind, error, trace) -> None:
    """An unexpected error before the window exists: into the log (P5)."""
    if issubclass(kind, KeyboardInterrupt):
        sys.__excepthook__(kind, error, trace)
        return
    logger.error("Unexpected error", exc_info=(kind, error, trace))


def start_failed(error: BaseException) -> None:
    """P5: what stopped the start, and where the details and the newest daily copy are."""
    try:
        app = QApplication.instance() or QApplication(sys.argv)
        newest = backup.last_copy(DATA_DIR / "backups")
        question(None, t("start_failed_title"), t("start_failed_text", error=str(error)[:300]),
                 t("start_failed_details", log=str(LOG_PATH), backups=str(DATA_DIR / "backups"),
                   day=local_date(newest, "ddd d MMM") if newest else t("start_failed_no_copy")),
                 [("close", t("close"), True)], safe="close", icon="triangle-alert")
        del app
    except Exception:
        logger.exception("The message about the failed start failed")


def ask_about_settings(problem: str, newest: tuple[Path, date] | None) -> str:
    """P4: config.json cannot be read: "copy" (the newest daily copy takes its place) or "defaults"."""
    if newest is None:
        buttons, details = [("defaults", t("config_start_defaults"), True)], t("config_broken_none")
    else:
        day = local_date(newest[1], "ddd d MMM")
        buttons = [("defaults", t("config_start_defaults"), False), ("copy", t("config_use_copy", day=day), True)]
        details = t("config_broken_copy", day=day)
    return question(None, t("config_broken_title"), t("config_broken_text", error=problem), details, buttons,
                    safe="defaults", icon="triangle-alert")


def ask_about_earlier_data(folder: Path, busy: bool) -> str:
    """V4: "bring", "again" (that copy still ran) or "empty". (The tests replace this function.)"""
    if busy:
        text, main = t("earlier_running", folder=str(folder)), ("again", t("earlier_again"), True)
    else:
        text, main = t("earlier_text", folder=str(folder)), ("bring", t("earlier_bring"), True)
    return question(None, t("earlier_title"), text, t("earlier_details"), [("empty", t("earlier_empty"), False), main],
                    safe=main[0], escape="empty", icon="folder-open")


def bring_earlier_data(home: Path) -> bool:
    """V4 (the answer of 2026-11-30): an installed copy's first start offers the data of the copy that ran from the
    project folder (the installer noted it). True when they were brought: the app then starts again with them."""
    folder = earlier_copy.found(home)
    while folder is not None:
        busy = earlier_copy.running(folder)
        answer = ask_about_earlier_data(folder, busy)
        if answer == "bring" and not earlier_copy.running(folder):
            break
        if answer not in ("bring", "again"):
            folder = None
    earlier_copy.forget(home)
    if folder is None:
        return False
    try:
        earlier_copy.bring(folder, home)
    except Exception as error:
        logger.exception("The earlier copy's data could not be brought")
        question(None, t("earlier_title"), t("earlier_failed", error=str(error)[:200]), "",
                 [("close", t("close"), True)], safe="close", icon="triangle-alert")
        return False
    return True


def start_new_copy(arguments: tuple) -> bool:
    """Start the app again without a black window ("Restart now", K20, P4's copy of the settings; V4: an installed
    copy's own Revi.exe)."""
    target, values, folder = program.start_command(arguments)
    started = QProcess.startDetached(str(target), values, str(folder))
    return started[0] if isinstance(started, tuple) else bool(started)


def _run() -> int:
    global _running
    started_by_windows = autostart.AUTOSTART in sys.argv
    restarted = "--restarted" in sys.argv
    moved = MOVED in sys.argv                         # V4: an installed copy with your earlier data
    screen_restart = "--screen" in sys.argv          # K20
    tray_only = started_by_windows or "--hidden" in sys.argv
    if started_by_windows:
        logger.info("Started by Windows: waiting %d s for the screen", AUTOSTART_WAIT_SECONDS)
        time.sleep(AUTOSTART_WAIT_SECONDS)

    # QtWebEngine (the Cyberlearn login window, 17b) needs this before the application is made.
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv)
    app.setApplicationName("Revi")

    # A tray app must keep running even when all its windows are closed.
    app.setQuitOnLastWindowClosed(False)

    # 1. Settings (config.json). V5: none yet in the data folder is the first start (load_config writes them).
    first_start = not CONFIG_PATH.exists()
    config_problem = None
    try:
        config = load_config(CONFIG_PATH)
    except ConfigError as error:
        # Broken config.json: use the default values for now, and tell you below.
        logger.warning("config.json could not be read: %s", error)
        # A copy: the Settings page changes its groups, and DEFAULTS must stay as it is.
        config = copy.deepcopy(DEFAULTS)
        config_problem = str(error)

    i18n.set_language(config["interface_language"])
    if i18n.is_rtl():
        # Arabic is written right-to-left, so menus and windows are mirrored.
        app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

    # The look: theme.qss in light or dark mode ("theme" in config.json), the fonts, and the icon.
    # The app follows Windows live when "theme" is "system".
    theme.setup(app, config["theme"], config["interface_language"], config.get("look"))   # N3: the look
    tooltips = SoftToolTips(app)
    app.installEventFilter(tooltips)   # J2: tooltips in the app's look
    _cursor_keeper = window_cursor.install(app)   # O25: kept alive while the app runs
    _title_buttons = title_buttons.install(app)   # R11: the title bar's 3 buttons act once, on the release
    # O10: no sliding or fading tooltip: Qt would first draw its own box at the mouse, then ours would jump into place.
    for effect in (Qt.UIEffect.UI_AnimateTooltip, Qt.UIEffect.UI_FadeTooltip):
        app.setEffectEnabled(effect, False)
    app.setWindowIcon(app_icon.icon())   # V2: Revi's book, every size of revi.ico
    # The small movements (part D1) can be switched off: "movements": false in config.json.
    motion.set_enabled(config.get("movements", True) is not False)

    # 2. Only ONE copy may run (otherwise every pop-up would appear twice).
    # We "lock" a small file; if another copy holds the lock, we stop.
    lock = QLockFile(str(LOCK_PATH))

    # 0 = never treat the lock as "too old" just because of its age.
    # Qt still frees it if the copy that made it crashed (its process is gone).
    lock.setStaleLockTime(0)

    # After "Restart now" the old copy may still be closing: wait for it a little.
    if not lock.tryLock(15000 if restarted or moved else 100):
        # Windows started it while you had opened it already: nothing to say. P43: else the first copy opens its
        # window and this one quits quietly; only a first copy that cannot be reached is said.
        if not started_by_windows and not single_copy.ask_first_copy(LOCK_PATH):
            question(None, t("app_name"), t("already_running"), "", [("close", t("close"), True)], safe="close")
        return 0
    first_copy = single_copy.FirstCopy(LOCK_PATH, app)
    # V1 (Revi): a shortcut of the app's old name becomes Revi's (once; PowerShell only when there is one).
    autostart.rename_old()

    if config_problem:
        # P4: the newest daily copy may take the unreadable file's place (that file is kept beside it, renamed).
        newest = backup.newest_settings(DATA_DIR / "backups")
        if ask_about_settings(config_problem, newest) == "copy":
            backup.restore_settings(newest[0], CONFIG_PATH, datetime.now())
            lock.unlock()
            if start_new_copy(("--restarted",)):
                return 0   # the new copy reads the copy's settings, then opens Settings
            lock.tryLock(100)
            logger.warning("The new copy did not start: the default settings are used until the next start")

    # V4 (Revi): an installed copy's first start offers your data of the project's copy, before the welcome; brought,
    # the app starts again with them (their language and look from the start).
    if not config_problem and first_start and program.frozen() and bring_earlier_data(HOME_DIR):
        lock.unlock()
        if start_new_copy((MOVED,)):
            return 0
        question(None, t("app_name"), t("earlier_start_again"), "", [("close", t("close"), True)], safe="close")
        return 0

    # V5 (Revi): the welcome at the first start, or again with "--welcome" (before any page is built: its language).
    if not config_problem and (first_start or welcome.ARGUMENT in sys.argv):
        welcome.run(app, config, CONFIG_PATH, first_start)

    # 3. Database, window and tray icon. Once a day, first a copy of the database (Stage 16): made
    # before the database is opened, it also keeps the state from before a new database step.
    def backup_today() -> None:
        """The day's copy (P2: also when the app keeps running for days), and M7's second folder (OneDrive, a USB
        stick) whenever it can be reached: now, and at each search for files (a stick put in later)."""
        try:
            backup.daily_backup(DB_PATH, CONFIG_PATH, DATA_DIR / "backups", date.today())
        except Exception:
            logger.exception("The daily backup failed")
        folder = str(config.get("second_backup_folder") or "").strip()
        if folder:
            try:
                backup.second_copy(DATA_DIR / "backups", Path(folder))
            except Exception:
                logger.exception("The second backup copy failed")

    backup_today()
    conn = db.connect(DB_PATH)
    etudes = Path(config["etudes_folder"])
    logger.info("App started. Etudes folder: %s", etudes)

    # How politely and how much to download course websites ("websites" in config.json).
    crawl_settings = CrawlSettings.from_config(config.get("websites"))

    # The AIs chosen in config.json ("ai"): R4, the AIs of My AIs (Claude, ChatGPT...), or "provider": "fake" to try
    # the app for free.
    ai_settings = settings_group(config, "ai", DEFAULTS["ai"])
    provider = ai.get_choice(config)
    logger.info("AIs: %s", ", ".join(provider.listed()))
    # The study plan (Stage 12): free time, blocks, holidays ("planner" in config.json).
    planner_settings = settings_group(config, "planner", DEFAULTS["planner"])
    # The window reads every other group (practice, pop-ups, marks...) from `config` itself.
    window = MainWindow(conn, etudes, crawl_settings, ai_settings, config["translation_language"], provider,
                        planner_settings=planner_settings, config=config,
                        config_path=None if config_problem else CONFIG_PATH)

    # An unexpected error (a bug) anywhere (Stage 16): into the log, and a small message; the app goes on.
    def unexpected(kind, error, trace) -> None:
        if issubclass(kind, KeyboardInterrupt):
            sys.__excepthook__(kind, error, trace)
            return
        logger.error("Unexpected error", exc_info=(kind, error, trace))
        try:
            window.show_unexpected_error(error)
        except Exception:
            logger.exception("The message about an unexpected error failed")

    sys.excepthook = unexpected

    # "Restart now" (Stage 14): free the lock, start a new copy without a black window, and stop.
    def restart(extra: tuple = ()) -> None:
        lock.unlock()
        if not start_new_copy(("--restarted", *extra)):
            # The new copy did not start: this one goes on (and keeps the lock).
            lock.tryLock(100)
            logger.warning("Restart failed: the new copy did not start")
            window.show_done(t("restart_failed"))
            return
        app.quit()

    window.restart_requested.connect(restart)
    first_copy.open_requested.connect(window.show_and_raise)   # P43: a second start opens this window
    tray = TrayIcon(app)
    tray.show()

    # 4. Searching for new or changed files (never calls Claude).
    def analysis_step() -> None:
        """New or changed files: ask before analyzing them (and continue the accepted queue)."""
        try:
            window.analysis.after_scan()
            # Files waiting for your answer: the pop-up that offers the analysis comes now (Stage 10).
            window.popups.check()
            # Missing files or removed pages also change a fiche.
            window.update_fiches()
        except Exception as error:
            logger.exception("Analysis step failed")
            window.show_error(t("analysis_error", error=error))

    def run_scan() -> None:
        backup_today()
        try:
            result = scanner.scan(conn, etudes)
            # K22: files a website renamed are new versions of the old ones (the old copies to the Recycle Bin).
            result.renamed = versions.join_renamed(conn, etudes, datetime.now())
            joined = {new for _old, new in result.renamed}
            result.new = [rel_path for rel_path in result.new if rel_path not in joined]
            # Give new, changed and renamed files a readable name (free, on this PC).
            display_name.refresh_auto_names(conn, etudes, result.moved + result.renamed)
            # New subject folders get their own colour.
            db.assign_colors(conn)
        except Exception as error:
            # One failed search must not crash the app: the details go to data/app.log.
            logger.exception("Scan failed")
            window.show_error(t("scan_error", error=error))
            return
        window.show_scan_result(result)
        tray.set_last_scan(result.scanned_at.strftime("%H:%M"))
        # Many documents of a subject at once (F3): what did you study before the app? Asked before
        # the question about analyzing them.
        window.offer_already_studied()
        # New scans and photos are read first (Windows OCR, free, in the background): the question
        # about analyzing then includes their text. Without scans to read, it comes at once.
        try:
            window.ocr.start()
        except Exception:
            logger.exception("OCR step failed")
        if not window.ocr.is_busy():
            analysis_step()

    # Connect the "doorbells" to the actions.
    window.ocr.finished.connect(analysis_step)
    tray.open_requested.connect(window.show_and_raise)
    tray.scan_requested.connect(run_scan)
    tray.analyze_requested.connect(window.analyze_waiting)
    window.analysis.waiting_changed.connect(tray.set_waiting)
    window.update_badge.connect(tray.set_update)
    window.scan_requested.connect(run_scan)
    # The focus timer's notifications (Stage 9): a normal Windows notification, with its sound.
    window.notification.connect(tray.notify)

    # Search again every N minutes ("scan_interval_minutes" in config.json, at least 5).
    try:
        minutes = max(5, int(config["scan_interval_minutes"]))
    except (TypeError, ValueError):
        minutes = DEFAULTS["scan_interval_minutes"]
    timer = QTimer()
    timer.timeout.connect(run_scan)
    timer.start(minutes * 60 * 1000)

    # Course websites are checked automatically when they are due ("check_every" in config.json).
    # We look every 10 minutes, and once 1 minute after the start.
    site_timer = QTimer()
    site_timer.timeout.connect(window.check_sites_automatically)
    # The Cyberlearn calendar too (17a): read when its last reading is old enough (every 6 hours).
    site_timer.timeout.connect(window.calendar.check_if_due)
    site_timer.start(10 * 60 * 1000)
    QTimer.singleShot(60 * 1000, window.check_sites_automatically)
    QTimer.singleShot(30 * 1000, window.calendar.check_if_due)
    # Q10: they wait 8 minutes after the PC woke, after a start by Windows, and after K20's start again (it comes right
    # after a sleep); then they go at once.
    window.wake.waited.connect(window.check_sites_automatically)
    window.wake.waited.connect(window.calendar.check_if_due)
    window.wake.start("the app was started by Windows" if started_by_windows
                      else "the app started again after a sleep (K20)" if screen_restart else "")

    # First search right after the start (0 ms = as soon as the app is ready).
    QTimer.singleShot(0, run_scan)
    # The pop-ups (Stage 10): checked now, then every minute; the analysis question becomes one of them.
    window.popups.start()

    # K20: the app keeps its size after a sleep or a new display driver (Qt's scale checked against Windows').
    screen_watch = ScreenWatch(window, allow_quiet_restart=not screen_restart)
    screen_watch.restart_requested.connect(lambda hidden: restart(("--screen", "--hidden") if hidden else ("--screen",)))
    window.popups.restart_requested.connect(lambda: restart(("--screen",)))
    screen_watch.start()

    # Started by you: the window opens too; by Windows: only the tray icon (Stage 16). After "Restart
    # now", the Settings page again.
    if not tray_only:
        window.show_and_raise()
        if restarted and not screen_restart:
            window.show_page(PAGE_SETTINGS)

    # Let Ctrl+C in the terminal stop the app (handy while developing).
    signal.signal(signal.SIGINT, signal.SIG_DFL)

    # Start Qt's "event loop": from now on the app waits for clicks and timers.
    _running = True
    exit_code = app.exec()
    # The filter on the whole app leaves while Python is whole: else PySide ends Qt at Python's exit and sends its
    # last events through it when parts are gone already ("Exception ignored in atexit callback", 2026-11-21).
    app.removeEventFilter(tooltips)
    left = window.running_threads()
    conn.close()
    if left:
        # P43: a work that did not end in time (an AI call can take minutes): Python's last cleaning would destroy its
        # thread while it runs and stop with a crash (0xC0000409). What it finished is saved; the rest is queued.
        logger.warning("Still running at quit: %s; the app ends without its last cleaning", ", ".join(left))
        logging.shutdown()
        os._exit(exit_code)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
