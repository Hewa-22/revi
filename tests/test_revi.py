"""Checks for round 4, part 1 (Revi, PLAN.md point 31): V1 the name, V2 the icon and the blue accent, V3 Windows'
id for the app, V5 the welcome at the first start, V4's app side (where the data lives)."""
import json
from pathlib import Path

import pytest
from PySide6.QtGui import QImage, QImageReader
from PySide6.QtWidgets import QLabel, QPushButton

from app import autostart, i18n, paths, windows_id
from app.config import DEFAULTS, load_config, save_config
from app.ui import app_icon, welcome
from app.ui.theme import theme
from tools import make_icon

OLD = "Study Assistant.lnk"


@pytest.fixture
def shortcuts(monkeypatch, tmp_path):
    """The test's Startup and Start menu folders, and a pretend PowerShell that records each shortcut it makes."""
    made: list[dict] = []

    def fake_powershell(command, environment) -> None:
        made.append(environment)
        open(environment["SA_LINK"], "w").close()

    monkeypatch.setattr(autostart, "run", fake_powershell)
    monkeypatch.setattr(autostart, "icon_file", lambda: None)
    return tmp_path / "Startup", tmp_path / "Programs", made


def test_the_apps_name_is_revi_in_every_language(monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", i18n.LANGUAGE)
    for language in ("en", "fr", "ar"):
        i18n.set_language(language)
        assert i18n.t("app_name") == "Revi"
        texts = i18n.load_texts(language)
        assert not [key for key, text in texts.items()
                    if any(old in text for old in ("Study Assistant", "ssistant d'études", "مساعد الدراسة"))]


def test_an_old_shortcut_becomes_revis(shortcuts):
    startup, programs, made = shortcuts
    for folder in (startup, programs):
        folder.mkdir()
        (folder / OLD).write_bytes(b"old")
    autostart.rename_old()
    assert sorted(path.name for path in startup.iterdir()) == ["Revi.lnk"]
    assert sorted(path.name for path in programs.iterdir()) == ["Revi.lnk"]
    by_link = {environment["SA_LINK"]: environment for environment in made}
    assert by_link[str(startup / "Revi.lnk")]["SA_ARGUMENTS"].endswith('main.py" --autostart')
    assert by_link[str(programs / "Revi.lnk")]["SA_ARGUMENTS"].endswith('main.py"')
    autostart.rename_old()   # once: nothing old is left, nothing is made again
    assert len(made) == 2


def test_nothing_old_no_powershell(shortcuts):
    startup, programs, made = shortcuts
    startup.mkdir()
    (startup / "Revi.lnk").write_bytes(b"new")
    autostart.rename_old()
    assert made == [] and autostart.is_on(startup) and not autostart.is_on(programs)


def test_a_shortcut_that_cannot_be_made_keeps_the_old_one(shortcuts, monkeypatch):
    startup, _programs, _made = shortcuts

    def failing(command, environment) -> None:
        raise OSError("PowerShell said no")

    monkeypatch.setattr(autostart, "run", failing)
    startup.mkdir()
    (startup / OLD).write_bytes(b"old")
    autostart.rename_old()
    assert (startup / OLD).exists() and not (startup / "Revi.lnk").exists()
    assert autostart.is_on(startup)   # Settings shows it on: it still starts the app


def test_switching_off_removes_the_old_name_too(shortcuts):
    startup, _programs, made = shortcuts
    startup.mkdir()
    (startup / OLD).write_bytes(b"old")
    autostart.switch(startup, False, True)
    assert not autostart.is_on(startup) and list(startup.iterdir()) == []
    (startup / OLD).write_bytes(b"old")
    autostart.switch(startup, True, True)   # on again: Revi's only, never two that start the app twice
    assert sorted(path.name for path in startup.iterdir()) == ["Revi.lnk"] and len(made) == 1


# ----- V2: the icon, and blue the default accent -----

def plain(image: QImage) -> QImage:
    return image.convertToFormat(QImage.Format.Format_ARGB32)


def test_the_ico_file_is_the_drawing_at_every_size(qapp):
    """revi.ico (the window, the tray, the shortcuts, the installer) holds every size, each one as `draw()` paints it
    now. If this fails after a change of the drawing or of @brand: `.venv\\Scripts\\python -m tools.make_icon`."""
    reader = QImageReader(str(app_icon.ICO_PATH))
    found = {}
    for _number in range(reader.imageCount()):
        image = reader.read()
        found[image.width()] = image
        reader.jumpToNextImage()
    assert sorted(found) == list(app_icon.SIZES)
    for size, image in found.items():
        assert image.height() == size and plain(image) == plain(app_icon.draw(size)), size
    assert make_icon.ico_bytes([app_icon.draw(size) for size in app_icon.SIZES]) == app_icon.ICO_PATH.read_bytes()


def test_the_icon_is_a_white_book_on_blue(qapp):
    image = app_icon.draw(64)
    brand, white = theme.color("brand"), theme.color("brand-text")
    assert image.pixelColor(0, 0).alpha() == 0                       # round corners
    assert image.pixelColor(7, 32).name() == brand.name()            # the blue square
    assert image.pixelColor(18, 40).name() == white.name()           # the left page
    assert image.pixelColor(46, 40).name() == white.name()           # the right page
    assert image.pixelColor(32, 40).name() != white.name()           # the gap at the spine
    small = app_icon.draw(16)
    assert small.pixelColor(4, 9).name() == white.name() and small.pixelColor(1, 8).name() == brand.name()


def test_the_window_the_tray_and_the_shortcut_use_it(qapp):
    from app.ui.tray import make_icon

    sizes = {size.width() for size in app_icon.icon().availableSizes()}
    assert sizes >= set(app_icon.SIZES)
    tray = make_icon(3, update=True).pixmap(64, 64).toImage()
    book = app_icon.image(64)
    for point in ((7, 20), (20, 27), (46, 40), (56, 50)):   # away from the badges: the icon as it is
        assert tray.pixelColor(*point) == book.pixelColor(*point), point
    badge = theme.color("tray-badge")
    for point in ((37, 17), (8, 47)):   # the count's badge, the update's (a text's soft edge may tint it a little)
        colour = tray.pixelColor(*point)
        assert max(abs(colour.red() - badge.red()), abs(colour.green() - badge.green()),
                   abs(colour.blue() - badge.blue())) <= 4, (point, colour.name())
    assert autostart.icon_file() == app_icon.ICO_PATH


def test_blue_is_the_default_accent():
    assert theme.DEFAULT_LOOK["accent"] == "blue" == DEFAULTS["look"]["accent"]
    blue = theme.values_for(theme.read_theme(theme.THEME_FILE.read_text(encoding="utf-8"))[0], "light",
                            {"accent": "blue"})["accent"]
    assert theme.Theme("light").value("accent") == blue


def test_an_old_settings_file_turns_blue_once(tmp_path):
    path = tmp_path / "config.json"
    old = json.loads(json.dumps(DEFAULTS))
    old["look"]["accent"] = "orange"
    del old["defaults_version"]
    path.write_text(json.dumps(old), encoding="utf-8")
    config = load_config(path)
    assert config["look"]["accent"] == "blue" and config["defaults_version"] == 1
    assert json.loads(path.read_text(encoding="utf-8"))["look"]["accent"] == "blue"
    config["look"]["accent"] = "orange"   # chosen again in Settings: it stays
    save_config(path, config)
    assert load_config(path)["look"]["accent"] == "orange"


def test_another_accent_and_a_new_file_keep_theirs(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"look": {"accent": "green"}}), encoding="utf-8")
    assert load_config(path)["look"]["accent"] == "green"
    new = tmp_path / "new.json"
    assert load_config(new) == DEFAULTS and list(json.loads(new.read_text(encoding="utf-8"))) == list(DEFAULTS)


# ----- V3: Windows' own id for the app -----

def test_the_process_gives_windows_revis_id():
    """The taskbar shows Revi's icon once the process has an id of its own (the real call is never made here)."""
    called = []

    class Shell:
        @staticmethod
        def SetCurrentProcessExplicitAppUserModelID(app_id):   # noqa: N802 (Windows' own name)
            called.append(app_id)

    assert windows_id.set_app_id(Shell()) and called == ["Revi"]

    class Refusing:
        @staticmethod
        def SetCurrentProcessExplicitAppUserModelID(app_id):   # noqa: N802
            raise OSError("refused")

    assert not windows_id.set_app_id(Refusing())


# ----- V5: the welcome at the first start -----

def answer_welcome(monkeypatch, language: str | None, fill=None) -> list:
    """The welcome's windows answered: the language's button (None: the first window closed), then `fill(dialog)`
    (None: the second window closed). The app's language itself never changes in a test: the calls are listed."""
    used: list[str] = []
    monkeypatch.setattr(welcome, "use_language", lambda app, code: used.append(code))

    def ask(dialog) -> bool:
        try:
            if isinstance(dialog, welcome.LanguageDialog):
                if language is None:
                    return False
                dialog.findChild(QPushButton, f"welcome_language:{language}").click()
                return dialog.chosen == language
            return fill is not None and fill(dialog) is not False
        finally:
            dialog.close()

    monkeypatch.setattr(welcome, "ask_window", ask)
    return used


def test_the_first_window_says_hello_in_each_language(qapp):
    dialog = welcome.LanguageDialog("ar")
    try:
        for code in ("en", "fr", "ar"):
            hello = dialog.findChild(QLabel, f"welcome_hello:{code}").text()
            assert hello == i18n.load_texts(code)["welcome_hello"]
            assert dialog.findChild(QPushButton, f"welcome_language:{code}").isDefault() == (code == "ar")
        assert not dialog.findChild(QLabel, "welcome_logo").pixmap().isNull()
    finally:
        dialog.deleteLater()


def test_a_first_start_in_french(qapp, tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    config = load_config(path)   # what main.py has at a first start: the defaults, just written
    folder = tmp_path / "Mes études"

    def fill(dialog) -> None:
        assert dialog.fields["student_language"].text() == "French"   # the app's language suggests it
        assert dialog.ai_buttons["claude"].isChecked()
        dialog.fields["school"].setText("  EPFL  ")
        dialog.fields["material_language"].setText("")
        dialog.pick_folder = lambda start: str(folder)
        dialog.findChild(QPushButton, "welcome_choose_folder").click()
        dialog.ai_buttons["chatgpt"].setChecked(True)

    used = answer_welcome(monkeypatch, "fr", fill)
    welcome.run(qapp, config, path, first=True)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert used == ["fr"] and saved == config
    assert (saved["interface_language"], saved["translation_language"]) == ("fr", "none")
    ai = saved["ai"]
    assert (ai["school"], ai["material_language"], ai["student_language"]) == ("EPFL", "French", "French")
    assert saved["etudes_folder"] == folder.as_posix()
    assert (ai["my_ais"], ai["one_ai"], ai["split"]) == (["chatgpt"], "chatgpt", False)


def test_closing_the_welcome_keeps_the_defaults(qapp, tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    config = load_config(path)
    answer_welcome(monkeypatch, None)
    welcome.run(qapp, config, path, first=True)
    assert json.loads(path.read_text(encoding="utf-8")) == DEFAULTS == config
    used = answer_welcome(monkeypatch, "ar")   # the language chosen, the second window closed: only the language
    welcome.run(qapp, config, path, first=True)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert used == ["ar"] and (saved["interface_language"], saved["translation_language"]) == ("ar", "ar")
    assert saved["ai"] == DEFAULTS["ai"] and saved["etudes_folder"] == DEFAULTS["etudes_folder"]


def test_the_welcome_again_shows_and_keeps_your_settings(qapp, tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    config = load_config(path)
    ai = config["ai"]
    ai.update({"my_ais": ["claude", "gemini"], "split": True, "student_language": "Arabic",
               "use": {"analysis": "gemini", "study": "claude", "exam": "claude"}})
    save_config(path, config)
    before = json.loads(path.read_text(encoding="utf-8"))

    def look(dialog) -> None:
        assert dialog.fields["student_language"].text() == "Arabic"   # yours, not the language's suggestion
        assert dialog.ai_buttons["gemini"].isChecked()                 # the analysis' AI

    used = answer_welcome(monkeypatch, "en", look)
    welcome.run(qapp, config, path, first=False)
    assert used == [] and json.loads(path.read_text(encoding="utf-8")) == before   # nothing changed

    def other_ai(dialog) -> None:
        dialog.ai_buttons["claude"].setChecked(True)

    answer_welcome(monkeypatch, "en", other_ai)
    welcome.run(qapp, config, path, first=False)
    saved = json.loads(path.read_text(encoding="utf-8"))["ai"]
    assert (saved["my_ais"], saved["one_ai"], saved["split"]) == (["claude", "gemini"], "claude", False)


# ----- V4, the app side: where the data lives -----

def test_run_from_the_project_the_data_stays_there():
    assert not paths.FROZEN and paths.HOME_DIR == paths.PROJECT_DIR
    assert (paths.CONFIG_PATH, paths.DATA_DIR) == (paths.PROJECT_DIR / "config.json", paths.PROJECT_DIR / "data")
    assert paths.DB_PATH.parent == paths.LOCK_PATH.parent == paths.LOG_PATH.parent == paths.DATA_DIR


def test_an_installed_copy_keeps_its_data_in_your_own_folder(tmp_path):
    local = tmp_path / "AppData" / "Local"
    assert paths.home_of(True, {"LOCALAPPDATA": str(local)}) == local / "Revi"
    assert paths.home_of(True, {}) == Path.home() / "AppData" / "Local" / "Revi"
    assert paths.home_of(False, {"LOCALAPPDATA": str(local)}) == paths.PROJECT_DIR
    # Never beside the program (the installed program's files are where PROJECT_DIR is).
    assert paths.PROJECT_DIR not in paths.home_of(True, {"LOCALAPPDATA": str(local)}).parents
