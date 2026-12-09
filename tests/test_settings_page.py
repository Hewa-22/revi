"""Checks for Stage 14 (the Settings page: saved by itself, the parts of the app follow at once,
"Back to the defaults", "Restart now", the day rows, vacations, "Translate existing titles") and
Stage 16 (the shortcuts, the daily backup, an unexpected error)."""
import json
import sqlite3
import threading
from datetime import date, datetime
from pathlib import Path

from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QLineEdit, QPushButton, QToolTip, QWidget

from app import autostart, backup, db, planner, program, titles
from app.config import DEFAULTS, load_config
from app.i18n import t
from app.ui.login_control import Session
from app.ui.main_window import PAGE_SETTINGS, MainWindow
from app.ui.settings_page import DAYS, SettingsPage
from app.ui.theme import theme
from app.ui.widgets import ElidedLabel
from tests.test_planner import MONDAY, add_date, add_document, add_subject
from tests.test_study import wait_until
from tests.test_today_page import MADE, visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)


def make_window(conn, tmp_path) -> MainWindow:
    config_path = tmp_path / "config.json"
    config = load_config(config_path)   # written with the defaults
    window = MainWindow(conn, tmp_path, config=config, config_path=config_path)
    MADE.append(window)
    window.settings_page.ask = lambda parent, title, text, yes: True
    window.show_page(PAGE_SETTINGS)
    return window


def field(page, name: str):
    return next(found for kind in (QLineEdit, QComboBox, QCheckBox) for found in visible(page, kind, name))


def type_in(edit: QLineEdit, text: str) -> None:
    edit.setText(text)
    edit.editingFinished.emit()


def on_disk(window) -> dict:
    return json.loads((window.settings_page.config_path).read_text(encoding="utf-8"))


def test_a_change_is_saved_and_the_app_follows_at_once(qapp, tmp_path):
    # The "Works when" of Stage 14: changes apply without editing JSON.
    conn = db.connect(":memory:")
    window = make_window(conn, tmp_path)
    page = window.settings_page
    type_in(field(page, "per_day"), "5")
    assert window.config["popups"]["per_day"] == 5 and on_disk(window)["popups"]["per_day"] == 5
    assert window.popups.settings.per_day == 5
    type_in(field(page, "reviews_per_day"), "35")
    assert window.practice.limit == 35
    type_in(field(page, "max_calls_per_day"), "9")
    assert window.analysis.max_calls == 9
    field(page, "rounding").setCurrentIndex(1)              # to the half point
    assert window.marks.settings.rounding == 0.5 and on_disk(window)["marks"]["rounding"] == 0.5
    type_in(field(page, "block_minutes"), "45")
    # The plan reads the same group: the Today page's next plan uses 45 minutes.
    assert planner.make_settings(window.today_page.config).block == 45
    # A wrong value is not saved; the field says why.
    type_in(field(page, "gap_minutes"), "900")
    edit = field(page, "gap_minutes")
    assert edit.property("problem") == "true" and window.config["popups"]["gap_minutes"] == 45
    assert t("settings_range", lowest="0", highest="600") == edit.toolTip()
    assert not page.restart_row.isVisibleTo(page)
    window.close()


def test_restart_now_and_back_to_the_defaults(qapp, tmp_path):
    conn = db.connect(":memory:")
    window = make_window(conn, tmp_path)
    page = window.settings_page
    restarts = []
    window.restart_requested.connect(lambda: restarts.append(True))
    field(page, "interface_language").setCurrentIndex(1)    # Français: read at the start only
    assert window.config["interface_language"] == "fr" and page.restart_row.isVisibleTo(page)
    visible(page, QPushButton, "restart")[0].click()
    assert restarts == [True]
    group = window.config["popups"]
    type_in(field(page, "per_day"), "6")
    visible(page, QPushButton, "defaults:popups")[0].click()
    # Back to 3, in the same dict the pop-ups hold.
    assert window.config["popups"] is group and group["per_day"] == DEFAULTS["popups"]["per_day"]
    assert window.popups.settings.per_day == 3 and on_disk(window)["popups"]["per_day"] == 3
    window.close()


def test_the_days_of_the_plan_and_the_vacations(qapp, tmp_path):
    conn = db.connect(":memory:")
    window = make_window(conn, tmp_path)
    page = window.settings_page
    start, end, meals = field(page, "mon:from"), field(page, "mon:to"), field(page, "mon:meals")
    start.setText("20:00")
    type_in(end, "19:00")
    assert start.property("problem") == "true" and window.config["planner"]["days"]["mon"]["free"] == ["19:00", "22:00"]
    start.setText("18:00")
    end.setText("22:00")
    type_in(meals, "19:00-19:30")
    assert window.config["planner"]["days"]["mon"] == {"free": ["18:00", "22:00"], "meals": [["19:00", "19:30"]],
                                                     "max_blocks": 2}
    type_in(meals, "lunch")
    assert meals.property("problem") == "true"

    def fill(dialog) -> bool:
        dialog.name_edit.setText("Noël")
        return True

    page.ask_window = fill
    visible(page, QPushButton, "add_vacation")[0].click()
    (vacation,) = conn.execute("SELECT * FROM vacations").fetchall()
    assert vacation["title"] == "Noël"
    visible(page, QPushButton, f"delete_vacation:{vacation['id']}")[0].click()
    assert conn.execute("SELECT COUNT(*) FROM vacations").fetchone()[0] == 0
    window.close()


def test_the_shortcuts(qapp, tmp_path, monkeypatch):
    conn = db.connect(":memory:")
    window = make_window(conn, tmp_path)
    page = window.settings_page
    made = []

    def fake_powershell(command, environment) -> None:
        made.append(environment)
        open(environment["SA_LINK"], "w").close()

    monkeypatch.setattr(autostart, "run", fake_powershell)
    monkeypatch.setattr(autostart, "icon_file", lambda: None)
    page.startup_folder = lambda: tmp_path / "Startup"
    page.start_menu_folder = lambda: tmp_path / "Programs"
    field(page, "autostart").setChecked(True)
    assert made[0]["SA_ARGUMENTS"].endswith('main.py" --autostart')
    assert made[0]["SA_TARGET"].lower().endswith("pythonw.exe")
    assert autostart.is_on(tmp_path / "Startup")
    field(page, "start_menu").setChecked(True)
    assert not made[1]["SA_ARGUMENTS"].endswith("--autostart")
    field(page, "autostart").setChecked(False)
    assert not autostart.is_on(tmp_path / "Startup") and autostart.is_on(tmp_path / "Programs")
    # 41l: an installed copy has no "In the Start menu" switch (that shortcut is the setup's).
    monkeypatch.setattr(program, "frozen", lambda: True)
    page.build()
    window.show_page(PAGE_SETTINGS)
    assert visible(page, QCheckBox, "autostart") and not visible(page, QCheckBox, "start_menu")
    window.close()


def test_translate_existing_titles(qapp, tmp_path, monkeypatch):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    lecture = add_document(conn, subject, "C1.pdf", "cours", [30])
    add_date(conn, lecture, "examen", date(2026, 12, 1), "Examen écrit")
    conn.execute("UPDATE files SET ai_name = 'Cours 1 - HTTP'")
    assert titles.titles(conn) == ["Cours 1 - HTTP", "Section 1", "Examen écrit"]
    window = make_window(conn, tmp_path)
    from tests.test_study import Answers
    answers = Answers(monkeypatch)
    messages = []
    window.study.message.connect(messages.append)
    # K10: the translation of the titles moved to the AI page ("More AI tools"); Settings says where.
    assert t("settings_translate_moved") in [label.text() for label in window.settings_page.findChildren(QLabel)]
    assert not visible(window.settings_page, QPushButton, "translate_titles")
    window.show_ai_page()
    window.ai_page.findChild(QPushButton, "translate_titles").click()
    wait_until(qapp, lambda: messages)
    assert answers.asked == [t("ask_translate_title")]
    assert messages == [t("translate_done", count=3)]
    assert conn.execute("SELECT ai_name_translated FROM files").fetchone()[0] == "[fake] Cours 1 - HTTP"
    assert conn.execute("SELECT title_translated FROM deadlines").fetchone()[0] == "[fake] Examen écrit"
    window.close()


def test_the_daily_backup(tmp_path):
    database = tmp_path / "study.db"
    conn = db.connect(database)
    add_subject(conn, "Web")
    conn.commit()
    config = tmp_path / "config.json"
    config.write_text("{}", encoding="utf-8")
    folder = tmp_path / "backups"
    first = backup.daily_backup(database, config, folder, MONDAY)
    copy = sqlite3.connect(first)
    assert copy.execute("SELECT name FROM subjects").fetchall() == [("Web",)]
    copy.close()
    assert (folder / "config-2026-11-16.json").exists()
    assert backup.daily_backup(database, config, folder, MONDAY) is None     # once a day
    for day in range(17, 25):
        backup.daily_backup(database, config, folder, date(2026, 11, day))
    kept = sorted(path.name for path in folder.glob("study-*.db"))
    assert len(kept) == 7 and kept[0] == "study-2026-11-18.db"
    assert not (folder / "config-2026-11-17.json").exists()
    conn.close()


def test_an_unexpected_error_is_said_once_in_a_while(qapp, tmp_path):
    conn = db.connect(":memory:")
    window = make_window(conn, tmp_path)
    notes = []
    window.notification.connect(lambda title, text: notes.append(text))
    window.show_unexpected_error(ValueError("bad value"))
    window.show_unexpected_error(ValueError("bad value"))   # within 30 seconds: said once
    assert notes == [t("unexpected_error", error="bad value")]
    window.close()


def test_a_page_without_a_config_file_saves_nothing(qapp, tmp_path):
    conn = db.connect(":memory:")
    config = json.loads(json.dumps(DEFAULTS))
    page = SettingsPage(conn, config, None)
    MADE.append(page)
    type_in(field(page, "per_day"), "4")
    assert config["popups"]["per_day"] == 4 and not list(tmp_path.iterdir())
    assert t("settings_not_saved") in page.eyebrow.full_text


def test_the_delay_of_a_closed_urgent_card_is_an_advanced_setting(qapp, tmp_path):
    """K18: in the Advanced part; the pop-ups' "Back to the defaults" leaves it alone."""
    conn = db.connect(":memory:")
    window = make_window(conn, tmp_path)
    page = window.settings_page
    assert not visible(page, QComboBox, "remind_minutes")
    page._toggle_advanced()
    box = field(page, "remind_minutes")
    assert box.currentData() == 60 and box.count() == 6
    box.setCurrentIndex(box.findData(30))
    assert window.config["popups"]["remind_minutes"] == 30 and window.popups.settings.remind_minutes == 30
    assert on_disk(window)["popups"]["remind_minutes"] == 30
    visible(page, QPushButton, "defaults:popups")[0].click()
    assert window.config["popups"]["remind_minutes"] == 30
    visible(page, QPushButton, "defaults:advanced")[0].click()
    assert window.config["popups"]["remind_minutes"] == 60 and window.popups.settings.remind_minutes == 60
    window.close()


def test_the_school_account_card_holds_its_address_first_and_all_its_settings(qapp, tmp_path):
    """38b: its platform's address first (Cyberlearn's by default, https only, empty is Cyberlearn's again, a new one
    forgets the old site's session), then the login, its reminder, the pause (no longer in Advanced) and the
    calendar; its "Back to the defaults" puts Cyberlearn's address back."""
    def in_order(layout) -> list[str]:
        """The object names of a layout's widgets, in the layout's order (inner layouts too)."""
        names = []
        for index in range(layout.count()):
            item = layout.itemAt(index)
            if item.widget() is not None:
                names.append(item.widget().objectName())
            elif item.layout() is not None:
                names += in_order(item.layout())
        return names

    window = make_window(db.connect(":memory:"), tmp_path)
    page = window.settings_page
    site = field(page, "school_site")
    assert site.text() == DEFAULTS["cyberlearn"]["site"] == "https://cyberlearn.hes-so.ch"
    assert visible(page, QLineEdit, "school_delay_seconds") and visible(page, QLineEdit, "calendar_url")
    card = page.findChildren(QWidget, "settings:cyberlearn")[0]
    wanted = ["school_site", "login_state", "login_reminder_days", "school_delay_seconds", "calendar_url"]
    assert [name for name in in_order(card.layout()) if name in wanted] == wanted
    type_in(site, "http://moodle.example.ch")
    assert window.config["cyberlearn"]["site"] == "https://cyberlearn.hes-so.ch"   # not https: refused
    # 41f: the calendar's address pasted here: refused, and its key leaves the field.
    type_in(site, "https://cyberlearn.hes-so.ch/calendar/export_execute.php?userid=1&authtoken=secret")
    assert window.config["cyberlearn"]["site"] == "https://cyberlearn.hes-so.ch" == site.text()
    assert site.toolTip() == t("settings_site_only")
    assert "secret" not in window.settings_page.config_path.read_text(encoding="utf-8")
    type_in(site, "https://moodle.example.ch/#top")
    assert window.config["cyberlearn"]["site"] == "https://cyberlearn.hes-so.ch"
    window.login.session = Session("cyberlearn.hes-so.ch", [], "Mozilla/5.0", datetime(2026, 12, 8, 9))
    type_in(site, "https://moodle.example.ch/")
    assert window.config["cyberlearn"]["site"] == "https://moodle.example.ch" == window.login.site()
    assert on_disk(window)["cyberlearn"]["site"] == "https://moodle.example.ch" and window.login.session is None
    type_in(site, "")
    assert window.config["cyberlearn"]["site"] == "https://cyberlearn.hes-so.ch" and site.text() == window.login.site()
    # 41g: "Back to the defaults" forgets a session of another site, and keeps one of the same site.
    window.login.session = Session("cyberlearn.hes-so.ch", [], "Mozilla/5.0", datetime(2026, 12, 8, 9))
    visible(page, QPushButton, "defaults:cyberlearn")[0].click()
    assert window.login.session is not None
    window.config["cyberlearn"]["site"] = "https://moodle.example.ch"
    window.login.session = Session("moodle.example.ch", [], "Mozilla/5.0", datetime(2026, 12, 8, 9))
    visible(page, QPushButton, "defaults:cyberlearn")[0].click()
    assert window.config["cyberlearn"]["site"] == "https://cyberlearn.hes-so.ch" and window.login.session is None
    page._toggle_advanced()
    assert not [found for found in page.findChildren(QWidget, "settings:advanced")[0].findChildren(
        QLineEdit, "school_delay_seconds")]
    window.close()


def test_advanced_opens_and_closes_alone(qapp, tmp_path):
    """C2d: opening or closing Advanced builds that card again in its place; the others stay as they were."""
    window = make_window(db.connect(":memory:"), tmp_path)
    page = window.settings_page
    from app.ui.widgets import Card

    def cards() -> list:
        """The page's cards in their layout's order."""
        return [item.widget() for item in (page.body.itemAt(index) for index in range(page.body.count()))
                if isinstance(item.widget(), Card)]

    before = cards()
    page._toggle_advanced()
    assert visible(page, ElidedLabel, "etudes_path")
    page._toggle_advanced()
    assert not visible(page, ElidedLabel, "etudes_path")
    after = cards()
    assert [card.objectName() for card in after] == [card.objectName() for card in before]
    assert [card is old for card, old in zip(after, before)] == [card.objectName() != "settings:advanced"
                                                                for card in before]
    window.close()


def test_every_setting_has_a_question_mark_that_explains_it(qapp, tmp_path, monkeypatch):
    """K19: a "?" beside every setting (the Advanced part too); its words under the mouse and on a click."""
    conn = db.connect(":memory:")
    window = make_window(conn, tmp_path)
    page = window.settings_page
    page._toggle_advanced()
    helps = {button.objectName().split(":", 1)[1]: button for button in visible(page, QPushButton)
             if button.objectName().startswith("help:")}
    day_fields = {f"{day}:{part}" for day in (*DAYS, "free_day") for part in ("from", "to", "blocks", "meals")}
    # R3: a row of several fields (a model and an effort) has one "?" for them all.
    fields = {widget.property("explained_by") or widget.objectName() for kind in (QLineEdit, QComboBox, QCheckBox)
              for widget in visible(page, kind) if widget.objectName()} - day_fields
    assert len(fields) > 30 and fields <= set(helps), fields - set(helps)
    assert {"days", "vacations", "login", "etudes_folder", "level:TBA"} <= set(helps)
    assert t("help_per_day") in helps["per_day"].toolTip()
    shown = []   # a real tooltip would stay open for the next tests
    monkeypatch.setattr(QToolTip, "showText", lambda *values: shown.append(values[1]))
    helps["per_day"].click()
    assert shown == [helps["per_day"].toolTip()]
    # Every explanation exists in the three languages.
    texts_of = {language: json.loads((Path("app/i18n") / f"{language}.json").read_text(encoding="utf-8"))
                for language in ("en", "fr", "ar")}
    for name in set(helps) - {"level:TBA", "level:A", "level:NA"}:
        assert all(texts_of[language].get(f"help_{name}") for language in texts_of), name
    window.close()


def test_a_second_backup_copy_in_a_folder_you_choose(qapp, tmp_path):
    """M7: the newest daily copy also in a folder you chose (once); a USB stick that is out: it waits; the last 7
    days there too. Settings: "Choose…" copies at once and says how it goes; "Stop"."""
    from app.ui.date_rows import local_date

    backups = tmp_path / "backups"
    backups.mkdir()
    for day in range(10, 20):
        (backups / f"study-2026-11-{day}.db").write_bytes(b"db")
        (backups / f"config-2026-11-{day}.json").write_text("{}", encoding="utf-8")
    stick = tmp_path / "stick"
    assert backup.second_copy(backups, stick) == "missing"
    stick.mkdir()
    assert backup.second_copy(backups, stick) == "done"
    assert (stick / "study-2026-11-19.db").exists() and (stick / "config-2026-11-19.json").exists()
    assert backup.second_copy(backups, stick) == "had" and backup.last_copy(stick) == date(2026, 11, 19)
    for day in range(1, 9):
        (stick / f"study-2026-11-0{day}.db").write_bytes(b"old")
    (backups / "study-2026-11-20.db").write_bytes(b"db")
    assert backup.second_copy(backups, stick) == "done" and len(list(stick.glob("study-*.db"))) == 7
    assert not list(stick.glob("*.part"))
    (tmp_path / "no-copies").mkdir()
    assert backup.second_copy(tmp_path / "no-copies", stick) == "none"
    window = make_window(db.connect(":memory:"), tmp_path)
    page = window.settings_page
    page.second.backups = backups
    page.pick_folder = lambda start: str(stick)
    page._toggle_advanced()
    (backups / "study-2026-11-21.db").write_bytes(b"db")
    visible(page, QPushButton, "second_backup_choose")[0].click()
    assert window.config["second_backup_folder"] == stick.as_posix() and page.second.busy()   # 41j: in the background
    assert on_disk(window)["second_backup_folder"] == stick.as_posix()
    wait_until(qapp, lambda: not page.second.busy())
    assert (stick / "study-2026-11-21.db").exists()
    state = visible(page, QLabel, "second_backup_state")[0].text()
    assert state == t("settings_second_backup_last", date=local_date(date(2026, 11, 21), "ddd d MMM"))
    # The checks of 2026-11-21: the two folders' paths had no width at all (the row keeps its natural width).
    window.resize(1400, 900)
    window.show()
    for _ in range(3):
        qapp.processEvents()
    for name in ("etudes_path", "second_backup_path"):
        assert visible(page, ElidedLabel, name)[0].width() >= theme.size("path-width")
    visible(page, QPushButton, "second_backup_stop")[0].click()
    assert window.config["second_backup_folder"] == "" and not visible(page, QLabel, "second_backup_state")
    window.close()

def test_the_second_copy_never_makes_the_window_wait(qapp, tmp_path, monkeypatch):
    """41j: a folder of the network that is offline can take a minute to answer: the copy waits in its own thread,
    one at a time, and the Settings card shows what it found, never looking at the folder itself."""
    from app.ui import second_copy

    window = make_window(db.connect(":memory:"), tmp_path)
    page = window.settings_page
    share = tmp_path / "share"
    window.config["second_backup_folder"] = share.as_posix()
    release, calls = threading.Event(), []

    def slow(backups, folder):
        calls.append(folder)
        release.wait(10)
        return "missing"

    monkeypatch.setattr(second_copy.backup, "second_copy", slow)
    window.copy_to_second_folder()
    window.copy_to_second_folder()
    assert page.second.busy() and "second backup" in window.running_threads()
    page._toggle_advanced()
    assert not visible(page, QLabel, "second_backup_state")
    release.set()
    wait_until(qapp, lambda: not page.second.busy())
    assert calls == [share]
    assert visible(page, QLabel, "second_backup_state")[0].text() == t("settings_second_backup_missing")
    window.close()
