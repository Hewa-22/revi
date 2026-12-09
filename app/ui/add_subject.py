"""
The "Add subject" window. Four choices:
  - Folder: a new subject folder on your PC
  - Website: a public course website, downloaded into a new subject folder
  - Folder + website: add a website to a subject folder you already have
  - A Cyberlearn course (part 17c): a new subject folder for one of your courses, whose files are
    then downloaded with your login
"""
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QRadioButton,
    QToolButton,
    QVBoxLayout,
)

from app.db import SUBJECT_COLORS
from app.i18n import t
from app.ui.widgets import Card, dialog_header, hand, integrate_title_bar, push_button, save_cancel
from app.web.crawler import WINDOWS_RESERVED
from app.web.moodle import PAUSE_SECONDS

SOURCE_FOLDER = "folder"
SOURCE_SITE = "site"
SOURCE_BOTH = "both"
SOURCE_CYBERLEARN = "cyberlearn"

# Characters Windows does not allow in a folder name.
FORBIDDEN_CHARACTERS = set('\\/:*?"<>|')


@dataclass
class SubjectChoice:
    """What you chose in the window."""

    source: str   # folder, site, both or cyberlearn
    name: str     # the subject's folder name
    url: str      # "" when there is no website
    color: int = 0  # the subject's colour number (0-9)
    course: str = ""  # the Cyberlearn course (its name in calendar_courses), for the "cyberlearn" choice


def folder_name(course: str) -> str:
    """A folder name made from a course's name: "Technologies Internet (2026-2027)" -> "Technologies
    Internet", "2026-27 HEIA Algèbre linéaire 1 - I1-p" -> "Algèbre linéaire 1"."""
    name = re.sub(r"\s*[(\[]\s*\d{4}\s*[-/–]\s*\d{2,4}\s*[)\]]\s*$", "", course)
    words = name.replace("_", " ").split()
    # Only at the start and the end: "la HES-SO" inside a sentence stays.
    while words and _noise(words[0]):
        words.pop(0)
    while words and _noise(words[-1]):
        words.pop()
    name = " ".join(words) or name
    name = "".join(" " if character in FORBIDDEN_CHARACTERS else character for character in name)
    name = " ".join(name.split()).strip(". ")
    return name[:1].upper() + name[1:]


def _noise(word: str) -> bool:
    """A word of a course's name that is not its subject: the school year ("2026-27", "26/27", "2627"),
    the school ("HEIA-FR", "HES-SO//FR"), the class ("I1-p") or a lone separator."""
    if re.fullmatch(r"20\d\d([-/]\d{2,4})?|\d\d[-/]\d\d|[-–_:/·|]+", word):
        return True
    if re.fullmatch(r"\d{4}", word) and int(word[2:]) == int(word[:2]) + 1:
        return True
    return bool(re.fullmatch(r"(HEIA|HES-SO|HEFR)([-/]*FR)?|FR|[A-Z]\d(-[a-z]+)?", word, re.IGNORECASE))


def check_name(name: str, etudes: Path) -> str:
    """"" if `name` can be a NEW subject folder, else the key of the problem's text."""
    if not name:
        return "error_name_empty"
    if (
        any(character in FORBIDDEN_CHARACTERS for character in name)
        or name.startswith((".", "~"))       # the scanner ignores these folders
        or name.endswith((".", " "))
        or name.split(".")[0].upper() in WINDOWS_RESERVED
    ):
        return "error_name_invalid"
    if etudes.exists() and any(path.name.lower() == name.lower() for path in etudes.iterdir()):
        return "error_name_exists"
    return ""


def check_url(url: str) -> str:
    """"" if `url` looks like a web address, else the key of the problem's text."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return "error_url"
    return ""


class AddSubjectDialog(QDialog):
    """The window to add a subject."""

    courses_requested = Signal()   # "Read my courses": the main window asks Cyberlearn (17c)

    def __init__(self, etudes: Path, existing: dict[str, str | None], delay_seconds: float, parent=None,
                 colors: dict[str, int] | None = None, suggested_color: int = 0, courses: list | None = None,
                 chosen_course: str = "", school_pause: float = PAUSE_SECONDS):
        """`existing`: the subjects you already have, with their website (or None).
        `colors`: their colour numbers. `suggested_color`: the colour picked for a new subject.
        `courses`: your Cyberlearn courses that no subject has yet (cyberlearn.Course).
        `chosen_course`: one of them, chosen at once ("New subject…" in Settings).
        `delay_seconds`: the websites' pause; `school_pause`: your school account's (Q8c)."""
        super().__init__(parent)
        self.filled_name = ""
        self.etudes = etudes
        self.existing = existing
        self.colors = colors or {}
        self.suggested_color = suggested_color
        # The address the window filled in by itself (not typed by you).
        self.filled_url = ""
        self.setWindowTitle(t("add_subject"))
        self.setMinimumWidth(560)

        # 1. Where the material comes from
        source_card = Card()
        source_card.layout().addWidget(QLabel(t("source_label")))
        self.source_buttons = {
            SOURCE_FOLDER: hand(QRadioButton(t("source_folder"))),
            SOURCE_SITE: hand(QRadioButton(t("source_site"))),
            SOURCE_BOTH: hand(QRadioButton(t("source_both"))),
            SOURCE_CYBERLEARN: hand(QRadioButton(t("source_cyberlearn"))),
        }
        # A QButtonGroup makes sure only one choice is selected.
        self.source_group = QButtonGroup(self)
        for button in self.source_buttons.values():
            self.source_group.addButton(button)
            source_card.layout().addWidget(button)
        # Selected BEFORE connecting: the fields below do not exist yet.
        self.source_buttons[SOURCE_FOLDER].setChecked(True)
        self.source_buttons[SOURCE_BOTH].setEnabled(bool(existing))
        for button in self.source_buttons.values():
            button.toggled.connect(self._update_fields)

        # 2. The name (new folder) or the existing folder
        details_card = Card()
        self.name_label = QLabel(t("subject_name"))
        self.name_edit = QLineEdit()
        self.existing_label = QLabel(t("folder_existing"))
        self.existing_combo = hand(QComboBox())
        self.existing_combo.addItems(sorted(existing, key=str.lower))
        self.existing_combo.currentTextChanged.connect(self._fill_known_url)

        # 3. The website
        self.url_label = QLabel(t("site_url"))
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("https://")
        # Web addresses are always written left-to-right.
        self.url_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.url_note = QLabel(t("site_note", seconds=f"{delay_seconds:g}"))
        self.url_note.setWordWrap(True)

        # 3b. The Cyberlearn course (17c)
        self.course_label = QLabel(t("cyberlearn_course"))
        self.course_combo = hand(QComboBox())
        self.course_combo.setObjectName("course")
        self.course_combo.currentIndexChanged.connect(self._fill_course_name)
        self.course_hint = QLabel(t("cyberlearn_no_courses"))
        self.course_hint.setWordWrap(True)
        self.read_button = push_button(t("cyberlearn_read_courses"))
        self.read_button.setObjectName("read_courses")
        self.read_button.setAutoDefault(False)
        self.read_button.clicked.connect(self._read_courses)
        self.course_note = QLabel(t("cyberlearn_course_note", seconds=f"{school_pause:g}"))
        self.course_note.setWordWrap(True)
        for widget in (self.name_label, self.name_edit, self.existing_label, self.existing_combo,
                       self.url_label, self.url_edit, self.url_note, self.course_label, self.course_combo,
                       self.course_hint, self.read_button, self.course_note):
            details_card.layout().addWidget(widget)
        self.set_courses(courses or [])

        # 4. The subject's colour: used everywhere (cards, dots, pop-ups, planner).
        color_card = Card()
        color_card.layout().addWidget(QLabel(t("subject_color")))
        swatch_row = QHBoxLayout()
        self.color_group = QButtonGroup(self)
        self.swatches: list[QToolButton] = []
        for number in range(SUBJECT_COLORS):
            swatch = hand(QToolButton())
            swatch.setProperty("role", "swatch")
            swatch.setProperty("subject", str(number))
            swatch.setCheckable(True)
            swatch.setToolTip(t("color_number", number=number + 1))
            self.color_group.addButton(swatch, number)
            self.swatches.append(swatch)
            swatch_row.addWidget(swatch)
        swatch_row.addStretch()
        color_card.layout().addLayout(swatch_row)
        self.swatches[suggested_color % SUBJECT_COLORS].setChecked(True)

        # Problems are shown here (for example an empty name).
        self.error_label = QLabel()
        self.error_label.setProperty("role", "error")
        self.error_label.setWordWrap(True)
        self.error_label.hide()

        # 32b: as in every other window, Enter adds wherever the focus is (on Cancel too); Esc cancels.
        buttons = save_cancel(self, self.accept, t("add_button"), name="add")

        layout = QVBoxLayout(self)
        layout.addLayout(dialog_header("plus", t("add_subject")))   # G5
        layout.addWidget(source_card)
        layout.addWidget(details_card)
        layout.addWidget(color_card)
        layout.addWidget(self.error_label)
        layout.addLayout(buttons)
        if chosen_course and self.course_combo.findData(chosen_course) >= 0:
            self.course_combo.setCurrentIndex(self.course_combo.findData(chosen_course))
            self.source_buttons[SOURCE_CYBERLEARN].setChecked(True)
        self._update_fields()
        # No separate title bar, like the main window.
        integrate_title_bar(self)

    def source(self) -> str:
        """The selected choice: folder, site or both."""
        return next(key for key, button in self.source_buttons.items() if button.isChecked())

    def choice(self) -> SubjectChoice:
        source = self.source()
        if source == SOURCE_BOTH:
            name = self.existing_combo.currentText()
        else:
            name = self.name_edit.text().strip()
        url = self.url_edit.text().strip() if source in (SOURCE_SITE, SOURCE_BOTH) else ""
        course = (self.course_combo.currentData() or "") if source == SOURCE_CYBERLEARN else ""
        return SubjectChoice(source, name, url, max(0, self.color_group.checkedId()), course)

    def problem(self) -> str:
        """The text of the first problem in what you typed, or "" if all is fine."""
        choice = self.choice()
        if choice.source == SOURCE_BOTH:
            if not choice.name:
                return t("error_name_empty")
        else:
            key = check_name(choice.name, self.etudes)
            if key:
                return t(key)
        if choice.source == SOURCE_CYBERLEARN:
            return "" if choice.course else t("error_course_empty")
        if choice.source != SOURCE_FOLDER:
            key = check_url(choice.url)
            if key:
                return t(key)
        return ""

    def accept(self) -> None:
        """Clicked "Add": close the window only if everything is correct."""
        problem = self.problem()
        if problem:
            self.error_label.setText(problem)
            self.error_label.show()
            return
        super().accept()

    def _update_fields(self) -> None:
        """Show only the fields that belong to the selected choice."""
        source = self.source()
        new_folder = source != SOURCE_BOTH
        with_site = source in (SOURCE_SITE, SOURCE_BOTH)
        course = source == SOURCE_CYBERLEARN
        for widget in (self.name_label, self.name_edit):
            widget.setVisible(new_folder)
        for widget in (self.existing_label, self.existing_combo):
            widget.setVisible(not new_folder)
        for widget in (self.url_label, self.url_edit, self.url_note):
            widget.setVisible(with_site)
        has_courses = self.course_combo.count() > 0
        for widget in (self.course_label, self.course_combo, self.course_note):
            widget.setVisible(course and has_courses)
        for widget in (self.course_hint, self.read_button):
            widget.setVisible(course and not has_courses)
        if course:
            self._fill_course_name()
        if source == SOURCE_BOTH:
            self._fill_known_url(self.existing_combo.currentText())

    def _fill_known_url(self, name: str) -> None:
        """If the chosen subject already has a website (and a colour), show them."""
        if self.source() != SOURCE_BOTH:
            return
        # The field shows the website of THIS subject: never the one of the subject chosen before.
        # A subject without a website keeps an address you typed yourself.
        known = self.existing.get(name) or ""
        typed = self.url_edit.text().strip()
        if known or not typed or typed == self.filled_url:
            self.filled_url = known
            self.url_edit.setText(known)
        if name in self.colors and hasattr(self, "swatches"):
            self.swatches[self.colors[name] % SUBJECT_COLORS].setChecked(True)

    def set_courses(self, courses: list) -> None:
        """Your Cyberlearn courses that no subject has yet (also when they arrive while the window is open)."""
        chosen = self.course_combo.currentData()
        self.course_combo.blockSignals(True)
        self.course_combo.clear()
        for course in courses:
            self.course_combo.addItem(course.title, course.course)
        self.course_combo.setCurrentIndex(max(0, self.course_combo.findData(chosen)))
        self.course_combo.blockSignals(False)
        self.reading_ended()
        if hasattr(self, "source_group"):
            self._update_fields()

    def reading_ended(self) -> None:
        """The reading of your courses ended (41c: also with no list, after a closed login or a failure)."""
        self.read_button.setEnabled(True)
        self.read_button.setText(t("cyberlearn_read_courses"))

    def _read_courses(self) -> None:
        self.read_button.setEnabled(False)
        self.read_button.setText(t("cyberlearn_reading"))
        self.courses_requested.emit()

    def _fill_course_name(self, *_arguments) -> None:
        """The chosen course gives the new folder's name, unless you typed one yourself."""
        if self.source() != SOURCE_CYBERLEARN or self.course_combo.count() == 0:
            return
        typed = self.name_edit.text().strip()
        if not typed or typed == self.filled_name:
            self.filled_name = folder_name(self.course_combo.currentText())
            self.name_edit.setText(self.filled_name)
