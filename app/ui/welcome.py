"""
V5 (Revi, PLAN.md point 31): a short welcome at the first start, when the data folder has no config.json yet. First
the app's language (a window of its own, each line in its own language), then who the AI's instructions are for (the
school, the course files' language, your first language), the study folder and the AI to use. Nothing of anyone's
own is in it: the defaults, and what you type. Each choice can be changed later in Settings. `main.py --welcome`
shows it again on a copy that has its settings: the windows then show those settings, and keep them unless changed.
"""
import logging
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QRadioButton,
                               QVBoxLayout)

from app import i18n
from app.ai.choice import AiChoice
from app.config import DEFAULTS, save_config, settings_group
from app.i18n import t
from app.ui import app_icon
from app.ui.settings_page import LANGUAGE_NAMES, explained, setting_help, settings_form
from app.ui.theme import theme
from app.ui.two_panes import muted
from app.ui.widgets import (ElidedLabel, close_row, dialog_header, done_with, hand, integrate_title_bar, push_button,
                            small_button)

logger = logging.getLogger(__name__)

ARGUMENT = "--welcome"
AIS = ("claude", "chatgpt", "gemini", "ollama")
# At the first start the app's language suggests your first language (named in English, as the AI reads it) and the
# translation under the course titles (French titles need none in French).
FIRST_LANGUAGES = {"en": "English", "fr": "French", "ar": "Arabic"}
TRANSLATIONS = {"en": "en", "fr": "none", "ar": "ar"}


def ask_window(dialog: QDialog) -> bool:
    """Shows a window and says whether it was accepted. (The tests replace this function.)"""
    return dialog.exec() == QDialog.DialogCode.Accepted


class LanguageDialog(QDialog):
    """The first window: Revi's book, a hello in each language, and a button for each language."""

    def __init__(self, current: str, parent=None):
        super().__init__(parent)
        self.chosen = current
        self.setWindowTitle(t("app_name"))
        layout = QVBoxLayout(self)
        margin = theme.size("space-xl")
        layout.setContentsMargins(margin, theme.size("space-sm"), margin, margin)
        layout.setSpacing(theme.size("space-md"))
        logo = QLabel()
        logo.setObjectName("welcome_logo")
        size = theme.size("welcome-logo")
        logo.setPixmap(app_icon.icon().pixmap(QSize(size, size)))
        logo.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(logo)
        name = QLabel(t("app_name"))
        name.setProperty("role", "heading")
        name.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(name)
        for code, _name in LANGUAGE_NAMES:
            hello = QLabel(i18n.load_texts(code)["welcome_hello"])
            hello.setObjectName(f"welcome_hello:{code}")
            hello.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            layout.addWidget(hello)
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-sm"))
        row.addStretch()
        for code, label in LANGUAGE_NAMES:
            button = push_button(label)
            button.setObjectName(f"welcome_language:{code}")
            button.setAutoDefault(code == current)
            button.setDefault(code == current)   # Enter keeps the language there is
            button.clicked.connect(partial(self.choose, code))
            row.addWidget(button)
        row.addStretch()
        layout.addSpacing(theme.size("space-sm"))
        layout.addLayout(row)
        integrate_title_bar(self)

    def choose(self, code: str) -> None:
        self.chosen = code
        self.accept()


class WelcomeDialog(QDialog):
    """The second window: who the AI's instructions are for, the study folder and the AI. Nothing here sends anything
    to the AI, so "Start" is the default button."""

    def __init__(self, config: dict, first: bool, parent=None):
        super().__init__(parent)
        ai = settings_group(config, "ai")
        language = str(config.get("interface_language") or "en")
        # Replaced by the tests: the folder's choice.
        self.pick_folder = lambda start: QFileDialog.getExistingDirectory(self, t("welcome_folder"), start)
        self.setWindowTitle(t("app_name"))
        self.setMinimumWidth(round(theme.size("dialog-width") * 1.3))
        layout = QVBoxLayout(self)
        margin = theme.size("space-xl")
        layout.setContentsMargins(margin, theme.size("space-sm"), margin, margin)
        layout.setSpacing(theme.size("space-lg"))
        layout.addLayout(dialog_header("book-open", t("welcome_title"), t("welcome_text")))
        form = settings_form()
        first_language = FIRST_LANGUAGES.get(language, "English") if first else ai.get("student_language")
        self.fields: dict[str, QLineEdit] = {}
        for key, value in (("school", ai.get("school")), ("material_language", ai.get("material_language")),
                           ("student_language", first_language)):
            edit = QLineEdit(str(value or ""))
            edit.setObjectName(f"welcome_{key}")
            edit.setMaxLength(80)
            edit.setFixedWidth(theme.size("name-field-width"))
            self.fields[key] = edit
            form.addRow(t("settings_" + key), explained(edit, key))
        self.folder = str(config.get("etudes_folder") or DEFAULTS["etudes_folder"])
        self.folder_label = ElidedLabel(mode=Qt.TextElideMode.ElideMiddle)
        self.folder_label.setObjectName("welcome_folder")
        self.folder_label.setMinimumWidth(theme.size("path-width"))
        self.folder_label.set_full_text(str(Path(self.folder)))
        choose = small_button(t("settings_choose_folder"), "folder-open")
        choose.setObjectName("welcome_choose_folder")
        choose.clicked.connect(self._choose_folder)
        folder_row = QHBoxLayout()   # as Settings' row: the path takes the room, the button keeps its size
        folder_row.addWidget(self.folder_label, stretch=1)
        folder_row.addWidget(choose)
        folder_row.addWidget(setting_help("etudes_folder"))
        folder_box = QVBoxLayout()
        folder_box.setSpacing(theme.size("space-xs"))
        folder_box.addLayout(folder_row)
        folder_box.addWidget(muted(t("welcome_folder_hint"), "small"))
        form.addRow(t("welcome_folder"), folder_box)
        current = AiChoice(ai).name_for("analysis")
        self.ais = QButtonGroup(self)
        self.ai_buttons: dict[str, QRadioButton] = {}
        ai_box = QVBoxLayout()
        ai_box.setSpacing(theme.size("space-xs"))
        for name in AIS:
            button = hand(QRadioButton(t("my_ais_add_" + name)))
            button.setObjectName(f"welcome_ai:{name}")
            button.setChecked(name == current)
            self.ais.addButton(button)
            self.ai_buttons[name] = button
            ai_box.addWidget(button)
        ai_box.addWidget(muted(t("welcome_ai_after"), "small"))
        form.addRow(t("welcome_ai"), ai_box)
        layout.addLayout(form)
        layout.addLayout(close_row(self, t("welcome_start"), "welcome_start"))
        integrate_title_bar(self)

    def _choose_folder(self) -> None:
        chosen = self.pick_folder(self.folder)
        if chosen:
            self.folder = chosen
            self.folder_label.set_full_text(str(Path(chosen)))

    def chosen(self) -> dict:
        """What the window holds now: the three names, the folder and the AI."""
        found = {key: edit.text() for key, edit in self.fields.items()}
        found["etudes_folder"] = self.folder
        found["ai"] = next((name for name, button in self.ai_buttons.items() if button.isChecked()), AIS[0])
        return found


def apply(config: dict, chosen: dict, first: bool) -> None:
    """The second window's choices into the settings (config.json's dict, changed in place). The AI changes only when
    another one was chosen: it then makes every request (at the first start, the only one of My AIs)."""
    ai = config["ai"]
    ai["school"] = " ".join(chosen["school"].split())
    for key in ("material_language", "student_language"):
        ai[key] = " ".join(chosen[key].split()) or DEFAULTS["ai"][key]
    config["etudes_folder"] = Path(chosen["etudes_folder"]).as_posix()
    name = chosen["ai"]
    if name != AiChoice(ai).name_for("analysis"):
        listed = ai.get("my_ais") if isinstance(ai.get("my_ais"), list) else []
        ai["my_ais"] = [name] if first else [name, *(other for other in listed if other != name)]
        ai["one_ai"] = name
        ai["split"] = False


def use_language(app, language: str) -> None:
    """The app's language now, before any page is built: its texts, its direction and its fonts."""
    i18n.set_language(language)
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft if i18n.is_rtl() else Qt.LayoutDirection.LeftToRight)
    theme.current().set_language(language)


def run(app, config: dict, path: Path, first: bool) -> None:
    """Both windows, each choice saved when its window is answered; closing a window keeps what is there."""
    step = LanguageDialog(str(config.get("interface_language") or "en"))
    try:
        if not ask_window(step):
            return
        language = step.chosen
    finally:
        done_with(step)
    if first or language != config.get("interface_language"):
        config["interface_language"] = language
        if first:
            config["translation_language"] = TRANSLATIONS.get(language, "en")
        use_language(app, language)
        _save(path, config)
    dialog = WelcomeDialog(config, first)
    try:
        if not ask_window(dialog):
            return
        apply(config, dialog.chosen(), first)
    finally:
        done_with(dialog)
    _save(path, config)


def _save(path: Path, config: dict) -> None:
    try:
        save_config(path, config)
    except OSError:
        logger.exception("The welcome's choices could not be saved")
