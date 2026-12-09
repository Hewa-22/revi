"""V4 (Revi, round 4 part 2): an installed copy (Revi.exe, made by PyInstaller) starts itself and its small programs
as one program; its shortcuts start Revi.exe; its first start offers the data of the copy that ran from the project
folder, before the welcome (the installer noted that folder). No test runs PyInstaller, Inno Setup or Revi.exe."""
import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QLockFile

import main
from app import autostart, db, earlier_copy, paths, program, reading
from app.ui import ocr_control
from tools import build_installer

PROJECT = Path(__file__).resolve().parent.parent
REAL_RUN = reading.run_program   # tests/conftest.py replaces it in every test


@pytest.fixture
def installed(monkeypatch, tmp_path):
    """An installed copy: frozen, its program Revi.exe in its own folder."""
    exe = tmp_path / "Programs" / "Revi" / "Revi.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    monkeypatch.setattr(program, "frozen", lambda: True)
    monkeypatch.setattr(sys, "executable", str(exe))
    return exe


class FakeProcess:
    """A small program that answers at once; it records its command."""

    commands: list = []

    def __init__(self, command, **options):
        FakeProcess.commands.append((command, options.get("cwd")))
        self.returncode = 0

    def communicate(self, request=None, timeout=None):
        if request is not None:   # app.read: one JSON request on stdin
            return json.dumps({"files": [{"status": "ok", "text": "x", "scanned": False}]}).encode(), b""
        return json.dumps({"status": "ok", "text": "y", "pages": 1}).encode(), b""

    def poll(self):
        return 0


def test_from_the_project_python_with_main_py_and_its_modules():
    target, values, folder = program.start_command(("--restarted",))
    assert target.name.lower() in ("pythonw.exe", "python.exe") and values == [str(PROJECT / "main.py"), "--restarted"]
    assert folder == PROJECT
    assert program.helper_command(program.READ) == ([sys.executable, "-m", "app.read"], PROJECT)
    assert program.helper_command(program.OCR, "a.pdf") == ([sys.executable, "-m", "app.ocr", "a.pdf"], PROJECT)


def test_an_installed_copy_starts_its_own_program(installed):
    assert program.start_command(("--restarted",)) == (installed, ["--restarted"], installed.parent)
    assert program.start_command() == (installed, [], installed.parent)
    assert program.helper_command(program.READ) == ([str(installed), "--read"], installed.parent)
    assert program.helper_command(program.OCR, "C:/a b/scan.pdf") == (
        [str(installed), "--ocr", "C:/a b/scan.pdf"], installed.parent)
    assert program.icon_location() == f"{installed},0"


def test_restart_now_starts_revi_exe(installed, monkeypatch):
    started = []

    class FakeQProcess:
        @staticmethod
        def startDetached(target, values, folder):
            started.append((target, values, folder))
            return True, 7

    monkeypatch.setattr(main, "QProcess", FakeQProcess)
    assert main.start_new_copy(("--restarted",))
    assert started == [(str(installed), ["--restarted"], str(installed.parent))]


def test_an_installed_copys_shortcuts_start_revi_exe(installed, monkeypatch, tmp_path):
    made = []

    def fake_powershell(command, environment) -> None:
        made.append(environment)
        Path(environment["SA_LINK"]).write_bytes(b"link")

    monkeypatch.setattr(autostart, "run", fake_powershell)
    autostart.switch(tmp_path / "Startup", True, True)
    autostart.switch(tmp_path / "Start", True, False)
    assert [(item["SA_TARGET"], item["SA_ARGUMENTS"], item["SA_FOLDER"], item["SA_ICON"]) for item in made] == [
        (str(installed), "--autostart", str(installed.parent), f"{installed},0"),
        (str(installed), "", str(installed.parent), f"{installed},0")]
    # One name for both copies (V4): switching on in one takes the other's place, never both.
    assert sorted(path.name for path in (tmp_path / "Startup").iterdir()) == ["Revi.lnk"]


def test_the_small_programs_of_an_installed_copy(installed, monkeypatch, tmp_path):
    FakeProcess.commands = []
    monkeypatch.setattr(reading.subprocess, "Popen", FakeProcess)
    monkeypatch.setattr(ocr_control.subprocess, "Popen", FakeProcess)
    assert reading.Reader(run=REAL_RUN).texts([tmp_path / "a.pdf"])[0]["text"] == "x"
    assert ocr_control.HelperRunner()(tmp_path / "scan.png")["text"] == "y"
    assert FakeProcess.commands == [([str(installed), "--read"], installed.parent),
                                    ([str(installed), "--ocr", str(tmp_path / "scan.png")], installed.parent)]


def test_the_programs_start_file_runs_its_small_programs_first(monkeypatch):
    spec = importlib.util.spec_from_file_location("revi_start", PROJECT / "packaging" / "revi.py")
    start = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(start)
    assert (start.READ, start.OCR) == (program.READ, program.OCR)
    from app import ocr, read

    ran = []
    monkeypatch.setattr(read, "main", lambda: ran.append("read") or 0)
    monkeypatch.setattr(ocr, "main", lambda arguments: ran.append(("ocr", arguments)) or 0)
    monkeypatch.setattr(main, "main", lambda: ran.append("app") or 0)
    monkeypatch.setattr(start, "check_web", lambda: ran.append("web") or 0)
    assert start.run(["Revi.exe", "--read"]) == 0
    assert start.run(["Revi.exe", "--ocr", "C:/scan.png"]) == 0
    assert start.run(["Revi.exe", "--check-web"]) == 0
    assert start.run(["Revi.exe", "--autostart"]) == 0
    assert ran == ["read", ("ocr", ["C:/scan.png"]), "web", "app"]


def earlier(tmp_path) -> Path:
    """A copy that ran from a project folder: its config.json, database and a daily copy."""
    folder = tmp_path / "project"
    (folder / "data" / "backups").mkdir(parents=True)
    (folder / "config.json").write_text('{"interface_language": "ar", "theme": "dark"}', encoding="utf-8")
    conn = db.connect(folder / "data" / "study.db")
    conn.execute("INSERT INTO subjects (name) VALUES ('Analyse')")
    conn.commit()
    conn.close()
    (folder / "data" / "backups" / "study-2026-11-30.db").write_bytes(b"copy")
    return folder


def test_the_installers_note_finds_the_earlier_copy(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    assert earlier_copy.found(home) is None
    folder = earlier(tmp_path)
    (home / earlier_copy.NOTE).write_text(str(folder) + "\r\n", encoding="utf-8")
    assert earlier_copy.found(home) == folder
    (home / earlier_copy.NOTE).write_text(str(tmp_path / "gone"), encoding="utf-8")
    assert earlier_copy.found(home) is None   # nothing of a copy there
    (home / earlier_copy.NOTE).write_text(str(home), encoding="utf-8")
    assert earlier_copy.found(home) is None   # never itself
    earlier_copy.forget(home)
    assert not (home / earlier_copy.NOTE).exists()


def test_a_running_earlier_copy_holds_its_lock(tmp_path):
    folder = earlier(tmp_path)
    assert not earlier_copy.running(folder)
    lock = QLockFile(str(folder / "data" / "app.lock"))
    assert lock.tryLock(0)
    try:
        assert earlier_copy.running(folder)
    finally:
        lock.unlock()
    assert not earlier_copy.running(folder)


def test_bringing_copies_the_settings_the_database_and_the_daily_copies(tmp_path):
    folder = earlier(tmp_path)
    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    (home / "config.json").write_text("{}", encoding="utf-8")   # the defaults the first start wrote
    before = {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}
    earlier_copy.bring(folder, home)
    assert json.loads((home / "config.json").read_text(encoding="utf-8"))["interface_language"] == "ar"
    conn = sqlite3.connect(home / "data" / "study.db")
    assert conn.execute("SELECT name FROM subjects").fetchall() == [("Analyse",)]
    conn.close()
    assert (home / "data" / "backups" / "study-2026-11-30.db").read_bytes() == b"copy"
    assert not (home / "data" / "study.db.part").exists()
    assert {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()} == before   # unchanged


def test_the_first_start_asks_and_brings_or_starts_empty(tmp_path, monkeypatch):
    folder = earlier(tmp_path)
    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    asked = []
    answers = ["empty"]
    monkeypatch.setattr(main, "ask_about_earlier_data", lambda where, busy: asked.append((where, busy)) or answers.pop(0))
    assert not main.bring_earlier_data(home)   # no note: no question
    assert asked == []
    (home / earlier_copy.NOTE).write_text(str(folder), encoding="utf-8")
    assert not main.bring_earlier_data(home)   # "Start without them": the welcome follows
    assert asked == [(folder, False)] and not (home / earlier_copy.NOTE).exists()
    assert not (home / "config.json").exists()
    # It still runs: "Try again" once it was quit, then "Bring my data".
    (home / earlier_copy.NOTE).write_text(str(folder), encoding="utf-8")
    lock = QLockFile(str(folder / "data" / "app.lock"))
    assert lock.tryLock(0)
    asked.clear()

    def answer(where, busy):
        asked.append(busy)
        if busy:
            lock.unlock()
            return "again"
        return "bring"

    monkeypatch.setattr(main, "ask_about_earlier_data", answer)
    assert main.bring_earlier_data(home)
    assert asked == [True, False] and (home / "config.json").exists() and (home / "data" / "study.db").exists()
    assert not (home / earlier_copy.NOTE).exists()


def test_the_app_holds_a_mutex_the_setup_sees(monkeypatch):
    from app import windows_id

    made = []

    class Function:
        def __call__(self, security, owned, name):
            made.append((security, owned, name))
            return 1234

    class Kernel:
        CreateMutexW = Function()

    class Refusing:
        CreateMutexW = Function()

    monkeypatch.setattr(windows_id, "_held", [])
    assert windows_id.hold_mutex(Kernel())
    assert made == [(None, False, "Revi")] and windows_id._held == [1234]
    Refusing.CreateMutexW.__class__ = type("Refused", (), {"__call__": lambda self, *values: 0})
    assert not windows_id.hold_mutex(Refusing()) and windows_id._held == [1234]


def test_the_setup_script_agrees_with_the_app():
    """packaging/revi.iss names what the app names: the mutex, the id for Windows, the shortcuts, the note."""
    from app import windows_id

    script = (PROJECT / "packaging" / "revi.iss").read_bytes()
    assert script.startswith(b"\xef\xbb\xbf")   # UTF-8 with its mark: Inno Setup 7 reads the French and Arabic
    text = script.decode("utf-8-sig")
    assert f"AppMutex={windows_id.MUTEX}" in text
    assert text.count(f'AppUserModelID: "{windows_id.APP_ID}"') == 2
    assert r'{userprograms}\Revi"' in text and r'{userstartup}\Revi"' in text and autostart.NAME == "Revi.lnk"
    assert f"NoteName = '{earlier_copy.NOTE}'" in text
    assert "PrivilegesRequired=lowest" in text and r"{localappdata}\Revi" in text
    assert "DelTree" not in text and "[UninstallDelete]" not in text   # the uninstall keeps your data (2026-12-01)
    # 41l: "Start Revi with Windows" ticked only as it is now (Inno Setup remembers the last setup's choice).
    assert "StartsThisCopy(StartupLink('Revi.lnk'))" in text and "WizardSelectTasks('!startup')" in text


def test_the_setup_first_deletes_only_the_folders_it_writes_whole(tmp_path):
    """32a: a setup over an earlier one deletes the folders it writes whole first (1.0.1 kept 55 MB of 1.0.0's):
    inside the program's folder only, never that folder itself (the uninstall's files) nor your data."""
    text = (PROJECT / "packaging" / "revi.iss").read_bytes().decode("utf-8-sig").replace("\r\n", "\n")
    section = text.split("\n[InstallDelete]\n", 1)[1].split("\n[", 1)[0]
    assert [line for line in section.splitlines() if line and not line.startswith(";")] == [
        r'Type: filesandordirs; Name: "{app}\_internal"', r'Type: filesandordirs; Name: "{app}\licenses"']
    # PyInstaller's folder, and the licenses' (tools/build_installer.py): each comes back whole with the new version.
    assert {Path(target).parts[0] for _source, target in build_installer.LICENSES if "/" in target} == {"licenses"}
    # For this user only, {app} is %LOCALAPPDATA%\Programs\Revi ({autopf}); your data are in %LOCALAPPDATA%\Revi.
    assert r"DefaultDirName={autopf}\Revi" in text and "PrivilegesRequired=lowest" in text
    local = tmp_path / "Local"
    home = paths.home_of(True, {"LOCALAPPDATA": str(local)})
    for folder in ("_internal", "licenses"):
        deleted = local / "Programs" / "Revi" / folder
        assert not deleted.is_relative_to(home) and not home.is_relative_to(deleted)


def test_the_source_file_builds_without_git(tmp_path):
    """41m: the source file unpacked has no git history: the build skips git's steps there."""
    assert build_installer.with_git() == (build_installer.PROJECT / ".git").exists()
    assert not build_installer.with_git(tmp_path)
    (tmp_path / ".git").mkdir()
    assert build_installer.with_git(tmp_path)
