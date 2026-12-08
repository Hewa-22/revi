"""Checks for part 5p1, your data on this PC: the daily copy without the calendar's key (P1), a copy that fails
halfway leaves nothing (P2), an unreadable config.json can take the newest copy's place (P4), and a start that fails
says why (P5)."""
import json
import sqlite3
from datetime import date, datetime

import pytest

import main
from app import backup, db
from app.i18n import t
from app.paths import LOG_PATH
from tests.test_planner import MONDAY, add_subject

KEY = "https://cyberlearn.hes-so.ch/calendar/export_execute.php?userid=1&authtoken=secret"


def settings_with_key(path):
    path.write_text(json.dumps({"interface_language": "fr", "cyberlearn": {"calendar_url": KEY, "calendar_hours": 6}}),
                    encoding="utf-8")


def make_database(tmp_path):
    path = tmp_path / "study.db"
    conn = db.connect(path)
    add_subject(conn, "Web")
    conn.commit()
    conn.close()
    return path


def test_the_copy_of_the_settings_never_holds_the_calendars_key(tmp_path):
    database, config, folder = make_database(tmp_path), tmp_path / "config.json", tmp_path / "backups"
    settings_with_key(config)
    backup.daily_backup(database, config, folder, MONDAY)
    copied = json.loads((folder / "config-2026-11-16.json").read_text(encoding="utf-8"))
    assert copied == {"interface_language": "fr", "cyberlearn": {"calendar_url": "", "calendar_hours": 6}}
    assert KEY in config.read_text(encoding="utf-8")   # your own file keeps it
    # A copy made before the key was left out loses it on its way to the second folder (M7).
    settings_with_key(folder / "config-2026-11-16.json")
    stick = tmp_path / "stick"
    stick.mkdir()
    assert backup.second_copy(folder, stick) == "done"
    assert KEY not in (stick / "config-2026-11-16.json").read_text(encoding="utf-8")


def test_an_unreadable_settings_file_is_not_copied(tmp_path):
    database, config, folder = make_database(tmp_path), tmp_path / "config.json", tmp_path / "backups"
    config.write_text('{"cyberlearn": {"calendar_url": "' + KEY + '"', encoding="utf-8")   # cut short
    assert backup.daily_backup(database, config, folder, MONDAY) is not None
    assert not list(folder.glob("config-*"))


def test_a_copy_that_fails_halfway_leaves_no_copy_of_the_day(tmp_path):
    config, folder = tmp_path / "config.json", tmp_path / "backups"
    config.write_text("{}", encoding="utf-8")
    broken = tmp_path / "study.db"
    broken.write_bytes(b"not a database " * 100)   # SQLite stops while it reads it
    with pytest.raises(sqlite3.DatabaseError):
        backup.daily_backup(broken, config, folder, MONDAY)
    assert not list(folder.glob("study-*")) and not list(folder.glob("config-*"))
    broken.unlink()
    database = make_database(tmp_path)
    copy = backup.daily_backup(database, config, folder, MONDAY)      # the same day, it is tried again
    assert copy is not None and not list(folder.glob("*.part"))
    with sqlite3.connect(copy) as copied:
        assert copied.execute("SELECT name FROM subjects").fetchall() == [("Web",)]


def test_the_newest_copy_of_the_settings_takes_the_unreadable_ones_place(tmp_path):
    folder = tmp_path / "backups"
    assert backup.newest_settings(folder) is None
    folder.mkdir()
    for day in (16, 18, 17):
        (folder / f"config-2026-11-{day}.json").write_text(json.dumps({"day": day}), encoding="utf-8")
    (folder / "config-notes.json").write_text("{}", encoding="utf-8")   # not a daily copy
    copy, day = backup.newest_settings(folder)
    assert (copy.name, day) == ("config-2026-11-18.json", date(2026, 11, 18))
    config = tmp_path / "config.json"
    config.write_bytes(b"\xff\xfe{\x00}\x00")   # saved as UTF-16
    kept = backup.restore_settings(copy, config, datetime(2026, 11, 25, 9, 30, 5))
    assert kept.name == "config.broken-20261125-093005.json" and kept.read_bytes() == b"\xff\xfe{\x00}\x00"
    assert json.loads(config.read_text(encoding="utf-8")) == {"day": 18}


def test_a_start_that_fails_says_why(qapp, tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(main, "question", lambda *args, **kwargs: asked.append((args, kwargs)) or "close")
    monkeypatch.setattr(main, "DATA_DIR", tmp_path / "data")
    main.start_failed(sqlite3.DatabaseError("database disk image is malformed"))
    (_parent, title, text, details, buttons), _options = asked[0]
    assert title == t("start_failed_title")
    assert text == t("start_failed_text", error="database disk image is malformed")
    assert details == t("start_failed_details", log=str(LOG_PATH), backups=str(tmp_path / "data" / "backups"),
                        day=t("start_failed_no_copy"))
    assert [key for key, _text, _main in buttons] == ["close"]


def test_main_says_a_failed_start_but_not_an_error_after_it(tmp_path, monkeypatch):
    failed = []
    monkeypatch.setattr(main, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(main, "setup_logging", lambda: None)
    monkeypatch.setattr(main, "start_failed", failed.append)
    monkeypatch.setattr(main.sys, "excepthook", main.sys.excepthook)   # main() sets its own: put back afterwards
    monkeypatch.setattr(main, "_running", False)

    def broken_start():
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(main, "_run", broken_start)
    assert main.main() == 1 and [str(error) for error in failed] == ["database is locked"]

    def broken_after_the_start():
        main._running = True
        raise RuntimeError("at the end")

    monkeypatch.setattr(main, "_run", broken_after_the_start)
    assert main.main() == 1 and len(failed) == 1   # logged only


def test_the_question_about_unreadable_settings(qapp, monkeypatch):
    asked = []
    monkeypatch.setattr(main, "question", lambda *args, **kwargs: asked.append((args, kwargs)) or "copy")
    assert main.ask_about_settings("config.json: not saved as UTF-8 text", None) == "copy"
    (_parent, _title, text, details, buttons), options = asked[-1]
    assert text == t("config_broken_text", error="config.json: not saved as UTF-8 text")
    assert details == t("config_broken_none") and [key for key, *_ in buttons] == ["defaults"]
    main.ask_about_settings("x", (None, date(2026, 11, 24)))
    (_parent, _title, _text, details, buttons), options = asked[-1]
    assert [key for key, *_ in buttons] == ["defaults", "copy"] and options["safe"] == "defaults"
    assert dict((key, main_button) for key, _text, main_button in buttons) == {"defaults": False, "copy": True}
