"""
The Settings page (Stage 14), the last item of the sidebar: config.json's everyday settings in
sections, each saved by itself when you leave its field (a small "Saved" message), "Back to the
defaults" in each section, and a closed "Advanced" part. A few settings are only read when the app
starts: changing one offers "Restart now". Also Stage 16's switches (Start with Windows, the Start
menu) and "Open the log". Never shown: "ask before analysis" (the app always asks first).
Part 17a adds the Cyberlearn calendar: its address (shown as dots: it holds a key), "Check now",
and the link of each Cyberlearn course to a subject; part 17b the login ("Log in…", "Log out") and
the reminder's days; part 17c "Download from Cyberlearn" and the courses of your course list.
K19: a "?" beside every setting says in plain words what it changes ("help_<name>" in the language files).
L1: the AI connection card: is Claude Code installed, logged in, with your subscription, until when (read for free),
each step with ✓ or the button that fixes it ("Log in to Claude", "Try again now"). R4 (L2, L3): that card is "My AIs":
each AI you added, in the order of use, with its steps and its calls a day, "Add an AI…"; "Websites and AI" says which
AI makes each group of requests (one for everything, or each group its own), with that AI's models and efforts.
"""
import copy
import logging
import re
import sqlite3
from datetime import date, datetime, timedelta
from functools import partial
from pathlib import Path

from PySide6.QtCore import QLocale, QRegularExpression, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QRegularExpressionValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLayout,
    QLineEdit,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app import (activity_todo, analysis, autostart, cyberlearn, db, exam_help, i18n, marks, planner, popups, program,
                 recap, study, titles)
from app.ai import catalog, claude_cli, codex_cli, gemini_api, keys, ollama
from app.ai.choice import AiChoice
from app.config import DEFAULTS, save_config, settings_group
from app.i18n import t
from app.paths import DATA_DIR, LOG_PATH
from app.ui.analysis_control import reason_text
from app.ui.date_dialogs import VacationDialog
from app.ui.own_lines_dialog import OwnLinesDialog
from app.ui.second_copy import SecondCopy
from app.ui.date_rows import group_toggle, local_date
from app.ui.theme import theme
from app.ui.two_panes import chip, hint_row, label, muted
from app.ui.widgets import (Card, ElidedLabel, clear_layout, done_with, fill_page, hand, help_button, hold_scroll,
                            menu_under, page_layout, push_button, question, restyle, scroll_body, small_button,
                            subject_dot)
from app.ui.work_progress import WorkRing

logger = logging.getLogger(__name__)

TIME = r"([01]?\d|2[0-3]):[0-5]\d"
MEAL = re.compile(rf"^\s*({TIME})\s*[-–]\s*({TIME})\s*$")
EXTRA_HOLIDAY = re.compile(r"^(easter[+-]\d{1,3}|\d{2}-\d{2})$")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
CANTONS = ("AG", "AI", "AR", "BE", "BL", "BS", "FR", "GE", "GL", "GR", "JU", "LU", "NE", "NW", "OW", "SG", "SH",
           "SO", "SZ", "TG", "TI", "UR", "VD", "VS", "ZG", "ZH")
# The languages in their own words (the same in every interface language).
LANGUAGE_NAMES = (("en", "English"), ("fr", "Français"), ("ar", "العربية"))
# Read only when the app starts: changing one offers "Restart now".
RESTART = {("interface_language",), ("translation_language",), ("etudes_folder",), ("scan_interval_minutes",),
           ("look", "text_size"), ("look", "spacing"), ("look", "corners")}   # N3: the accent changes at once
# What "Back to the defaults" puts back in each section (the Etudes folder never).
SECTIONS = {
    "general": [("interface_language",), ("translation_language",), ("theme",), ("look", "accent"),
                ("look", "text_size"), ("look", "spacing"), ("look", "corners"), ("movements",)],
    "plan": [("planner", "block_minutes"), ("planner", "break_minutes"), ("planner", "long_break_minutes"),
             ("planner", "blocks_before_long_break"), ("planner", "days"), ("planner", "free_day"),
             ("practice", "reviews_per_day")],
    "popups": [("popups", "per_day"), ("popups", "gap_minutes"), ("popups", "hide_after_minutes"),
               ("popups", "inbox_keep_days"), ("popups", "recap_day"), ("popups", "recap_time")],
    "marks": [("marks",)],
    "web": [("websites", "check_every"), ("websites", "delay_seconds"), ("websites", "max_pages_per_site"),
            ("ai", "max_calls_per_day"), *(("ai", "claude", name) for name in claude_cli.SETTINGS), ("ai", "school"),
            ("ai", "material_language"), ("ai", "student_language"), ("ai", "split"), ("ai", "one_ai"), ("ai", "use"),
            *(("ai", "chatgpt", name) for name in claude_cli.SETTINGS), ("ai", "chatgpt", "calls_per_day")],
    "cyberlearn": [("cyberlearn", "site"), ("cyberlearn", "login_reminder_days"), ("cyberlearn", "delay_seconds"),
                   ("cyberlearn", "calendar_hours")],   # never the calendar's address (it holds a key)
    "advanced": [("scan_interval_minutes",), ("websites", "max_file_mb"),
                 ("planner", "canton"),
                 ("planner", "extra_holidays"), ("planner", "margin_before_minutes"),
                 ("planner", "margin_after_minutes"), ("planner", "keep_up_days"), ("planner", "revision_days"),
                 ("planner", "old_exam_days"), ("popups", "remind_minutes")],
}


def default_of(path: tuple):
    value = DEFAULTS
    for key in path:
        value = value[key]
    return copy.deepcopy(value)


# R4: the settings that change which AI a group uses, or the list of your AIs: the page is built again for them.
AI_CHOICES = {("ai", "split"), ("ai", "one_ai"), ("ai", "my_ais"), *(("ai", "use", group) for group in catalog.GROUPS)}
CALLS_LIMIT = 500   # R4: the most calls a day an AI may be given (a free amount may allow many small ones)


def model_choices(ai: str = "claude", installed: tuple = ()) -> list[tuple]:
    """R3: Claude Code's models, by the name of their family (the same in every language); R4: another AI's models
    ("": its own tool chooses); R4c: the models installed on this PC (`installed`), after "the first one"."""
    known = catalog.KNOWN.get(ai, catalog.KNOWN["claude"])
    if known.way == "local":
        return [("", t("model_first_local"))] + [(model, model) for model in installed]
    return [(value, shown if value else t("model_tool_choice", tool=known.tool)) for value, shown in known.models]


def effort_choices(ai: str = "claude") -> list[tuple]:
    known = catalog.KNOWN.get(ai, catalog.KNOWN["claude"])
    return [(effort, t("settings_effort_" + effort)) for effort in known.efforts]


def ai_choices(names: list[str]) -> list[tuple]:
    return [(name, catalog.label_of(name)) for name in names]


def with_value(choices: list[tuple], value) -> list[tuple]:
    """A list's choices and, at their end, a value config.json holds that is not one of them (written by hand, or
    from a later version): the list shows what is used."""
    if value is None or value == "" or any(value == choice for choice, _text in choices):
        return choices
    return choices + [(value, str(value))]


def number_text(value) -> str:
    return f"{value:g}" if isinstance(value, float) else str(value)


def clock_text(text: str) -> str:
    """"9:00" -> "09:00"."""
    hours, minutes = text.strip().split(":")
    return f"{int(hours):02d}:{minutes}"


def settings_form() -> QFormLayout:
    """The rows of a section: a field keeps its own width (a drop-down list was as wide as the page)."""
    form = QFormLayout()
    form.setSpacing(theme.size("space-sm"))
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
    form.setLabelAlignment(Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter)
    return form


def setting_help(name: str, text: str = "") -> QPushButton:
    """K19: a setting's "?", with its text `help_<name>` (unless given); its object name is "help:<name>"."""
    return help_button(text or t(f"help_{name}"), f"help:{name}")


def explained(field, name: str, text: str = "") -> QHBoxLayout:
    """K19: a setting's field (or row of fields), or a title over a group of settings, and its "?" right after it."""
    row = QHBoxLayout()
    row.setSpacing(theme.size("space-xs"))
    if isinstance(field, QLayout):
        row.addLayout(field)
    else:
        row.addWidget(field)
    row.addWidget(setting_help(name, text))
    row.addStretch()
    return row


def mark_row(mark: str, text: str) -> QHBoxLayout:
    """An AI's or its tool's state line: its mark (✓ "ok", ✗ "bad", ! else) and its text; a button that fixes it
    may follow (added at the top)."""
    row = QHBoxLayout()
    row.setSpacing(theme.size("space-sm"))
    sign = label({"ok": "✓", "bad": "✗"}.get(mark, "!"), "conn_mark", wrap=False)
    sign.setProperty("state", mark)
    row.addWidget(sign, alignment=Qt.AlignmentFlag.AlignTop)
    row.addWidget(label(text), stretch=1)
    return row


def ask_yes(parent, title: str, text: str, yes: str) -> bool:
    """A question whose default answer is Cancel. (The tests replace this function.)"""
    return question(parent, title, text, "", [("yes", yes, True), ("cancel", t("cancel"), False)]) == "yes"


def show_problem(edit: QLineEdit, problem: str) -> None:
    """A field that did not take what you typed: a red border and the reason under the mouse."""
    restyle(edit, "problem", "true" if problem else "false")
    edit.setToolTip(problem)


class SettingsPage(QWidget):
    """config.json, without editing JSON."""

    changed = Signal(tuple)          # a setting was saved: its path, e.g. ("planner", "block_minutes")
    saved = Signal(str)              # the small "done" message
    restart_requested = Signal()
    new_subject_requested = Signal(str)  # "New subject…" for this Cyberlearn course (the fix round, F1)
    remake_requested = Signal()          # R8: "Make everything again…"

    def __init__(self, conn: sqlite3.Connection, config: dict, config_path: Path | None, parent=None,
                 calendar=None, login=None, cyberlearn=None, connection=None, tools=None):
        super().__init__(parent)
        self.conn = conn
        self.connection = connection   # ConnectionControl (L1): Claude Code's state
        if connection is not None:
            connection.changed.connect(self._fill_connection)
        self.tools = tools             # ToolControl (R4): the other AIs' own tools (ChatGPT's Codex CLI), keys
        self.tool_rows: dict[str, QVBoxLayout] = {}
        self.local_models: tuple = ()  # R4c: the models of this PC the rows of "Websites and AI" list now
        if tools is not None:
            tools.changed.connect(self._fill_tools)
        self.calendar = calendar   # CalendarControl (17a): "Check now"
        self.login = login         # LoginControl (17b): "Log in…", "Log out"
        self.downloads = cyberlearn  # CyberlearnControl (17c): "Download from Cyberlearn"
        self.config = config
        self.config_path = config_path   # None: config.json could not be read, nothing is saved
        self.restart_needed = False
        self.advanced_open = False
        # Replaced by the tests: the questions, a window, the folder choice and the shortcut folders.
        self.ask = ask_yes
        self.ask_window = lambda dialog: dialog.exec() == QDialog.DialogCode.Accepted
        self.pick_folder = lambda start: QFileDialog.getExistingDirectory(self, t("settings_etudes"), start)
        # M7: the copy into the second folder at once, when it is chosen (the tests: their own); 41j: in the
        # background, and the card shows what the last copy found there.
        self.second = SecondCopy(DATA_DIR / "backups", self)
        self.second.found_changed.connect(self._second_found)
        self.copy_elsewhere = self.second.start
        self.startup_folder = autostart.startup_folder
        self.start_menu_folder = autostart.start_menu_folder
        page, layout, self.eyebrow, _heading, _actions = page_layout(t("nav_settings"), t("page_help_settings"))
        self.eyebrow.set_full_text(t("settings_eyebrow") if config_path is not None else t("settings_not_saved"))
        self.body, self.scroll = scroll_body(layout, theme.size("space-lg"))
        fill_page(self, page)
        self.build()

    # ----- building -----

    def build(self) -> None:
        hold_scroll(self.body)   # K11
        clear_layout(self.body)
        restart = small_button(t("settings_restart"), "refresh-cw")
        restart.setObjectName("restart")
        restart.clicked.connect(self.restart_requested)
        self.restart_row = hint_row(t("settings_restart_hint"), restart)
        self.body.addWidget(self.restart_row)
        self.restart_row.setVisible(self.restart_needed)   # R9: in the page first (else a window of its own)
        for make in (self._general, self._plan, self._popups, self._marks, self._ai_connection, self._web,
                     self._cyberlearn, self._advanced):
            self.body.addWidget(make())

    def _rebuild_card(self, make) -> None:
        """C2d: one card built again in its place (`make`, one of build()'s), the others left as they are."""
        hold_scroll(self.body)   # K11
        new = make()
        old = next(widget for widget in (self.body.itemAt(index).widget() for index in range(self.body.count()))
                   if widget is not None and widget.objectName() == new.objectName())
        self.body.replaceWidget(old, new)
        old.hide()   # as clear_layout(): hidden before Qt deletes it
        old.deleteLater()

    def refresh(self) -> None:
        """When the page opens: the vacations (the week view adds some), the calendar and the two switches; L1:
        Claude Code's state (read again at most once a minute)."""
        if self.connection is not None:
            self.connection.check()
        if self.tools is not None:
            for name in self.ai_names():
                self.tools.check(name)
        self._fill_vacations()
        self._fill_calendar()
        self._fill_login()
        for box, folder in ((self.autostart_box, self.startup_folder), (self.start_menu_box, self.start_menu_folder)):
            if box is None:
                continue
            box.blockSignals(True)
            box.setChecked(autostart.is_on(folder()))
            box.blockSignals(False)

    def _section(self, key: str, title: str) -> tuple[Card, QFormLayout]:
        box = Card(shadow=False)
        box.setObjectName(f"settings:{key}")
        header = QHBoxLayout()
        header.addWidget(label(title, "card_title", wrap=False))
        header.addStretch()
        reset = small_button(t("settings_defaults"), "refresh-cw")
        reset.setObjectName(f"defaults:{key}")
        reset.clicked.connect(partial(self.defaults, key, title))
        header.addWidget(reset)
        box.layout().addLayout(header)
        box.layout().addLayout(form := settings_form())
        return box, form

    def _general(self) -> Card:
        box, form = self._section("general", t("settings_general"))
        form.addRow(t("settings_interface_language"),
                    explained(self.choice(("interface_language",), list(LANGUAGE_NAMES), "interface_language"),
                              "interface_language"))
        translation = self.choice(("translation_language",), [("en", t("language_en")), ("ar", t("language_ar")),
                                                              ("none", t("settings_no_translation"))],
                                  "translation_language")
        # K10: translating the titles you have is on the AI page now ("More AI tools"); a line says where.
        row = QHBoxLayout()
        row.addWidget(translation)
        row.addWidget(setting_help("translation_language"))
        row.addWidget(muted(t("settings_translate_moved"), "small"), stretch=1)
        form.addRow(t("settings_translation"), row)
        form.addRow(t("settings_theme"), explained(self.choice(("theme",), [
            ("system", t("settings_theme_system")), ("light", t("settings_theme_light")),
            ("dark", t("settings_theme_dark"))], "theme"), "theme"))
        # N3: the look's options; the choices are theme.py's.
        for option, name in (("accent", "accent"), ("text_size", "text_size"), ("spacing", "spacing"),
                             ("corners", "corners")):
            choices = [(value, t(f"settings_{name}_{value}")) for value in theme.LOOK_CHOICES[option]]
            form.addRow(t(f"settings_{name}"), explained(self.choice(("look", option), choices, name), name))
        form.addRow("", explained(self.check(("movements",), t("settings_movements"), "movements"), "movements"))
        self.autostart_box = hand(QCheckBox(t("settings_autostart")))
        self.autostart_box.setObjectName("autostart")
        self.autostart_box.setChecked(autostart.is_on(self.startup_folder()))
        self.autostart_box.toggled.connect(partial(self._shortcut, self.autostart_box, "startup"))
        form.addRow("", explained(self.autostart_box, "autostart"))
        self.start_menu_box = None
        if program.frozen():
            return box   # 41l: an installed copy's Start menu shortcut is the setup's (with Revi's taskbar id)
        self.start_menu_box = hand(QCheckBox(t("settings_start_menu")))
        self.start_menu_box.setObjectName("start_menu")
        self.start_menu_box.setChecked(autostart.is_on(self.start_menu_folder()))
        self.start_menu_box.toggled.connect(partial(self._shortcut, self.start_menu_box, "start_menu"))
        form.addRow("", explained(self.start_menu_box, "start_menu"))
        return box

    def _plan(self) -> Card:
        box, form = self._section("plan", t("settings_plan"))
        form.addRow(t("settings_block"), explained(self.number(("planner", "block_minutes"), 10, 180,
                                                               "block_minutes"), "block_minutes"))
        form.addRow(t("settings_break"), explained(self.number(("planner", "break_minutes"), 0, 60, "break_minutes"),
                                                   "break_minutes"))
        form.addRow(t("settings_long_break"), explained(self.number(("planner", "long_break_minutes"), 0, 120,
                                                                    "long_break_minutes"), "long_break_minutes"))
        form.addRow(t("settings_blocks_before_long"), explained(
            self.number(("planner", "blocks_before_long_break"), 1, 10, "blocks_before_long_break"),
            "blocks_before_long_break"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(theme.size("space-sm"))
        grid.setVerticalSpacing(theme.size("space-xs"))
        for column, key in enumerate(("settings_day", "settings_free_from", "settings_free_to", "settings_max_blocks",
                                      "settings_meals")):
            if column == 0:
                grid.addLayout(explained(label(t(key), "small", wrap=False), "days"), 0, column)
            else:
                grid.addWidget(label(t(key), "small", wrap=False), 0, column)
        locale = QLocale(i18n.LANGUAGE)
        for line, day in enumerate(DAYS, start=1):
            self._day_row(grid, line, ("planner", "days", day), locale.dayName(line).capitalize())
        self._day_row(grid, len(DAYS) + 1, ("planner", "free_day"), t("settings_holidays_row"))
        grid.setColumnStretch(4, 1)
        box.layout().addLayout(grid)
        box.layout().addWidget(muted(t("settings_meals_hint"), "small"))
        reviews = settings_form()
        reviews.addRow(t("settings_reviews"), explained(self.number(("practice", "reviews_per_day"), 1, 500,
                                                                    "reviews_per_day"), "reviews_per_day"))
        box.layout().addLayout(reviews)
        header = explained(label(t("settings_vacations"), "strong", wrap=False), "vacations")
        add = small_button(t("settings_add_vacation"), "plus")
        add.setObjectName("add_vacation")
        add.clicked.connect(self._add_vacation)
        header.addWidget(add)
        box.layout().addLayout(header)
        self.vacations = QVBoxLayout()
        self.vacations.setSpacing(theme.size("space-xs"))
        box.layout().addLayout(self.vacations)
        self._fill_vacations()
        return box

    def _popups(self) -> Card:
        box, form = self._section("popups", t("settings_popups"))
        form.addRow(t("settings_per_day"), explained(self.number(("popups", "per_day"), 0, 10, "per_day"), "per_day"))
        form.addRow(t("settings_gap"), explained(self.number(("popups", "gap_minutes"), 0, 600, "gap_minutes"),
                                                 "gap_minutes"))
        form.addRow(t("settings_hide_after"), explained(self.number(("popups", "hide_after_minutes"), 1, 120,
                                                                    "hide_after_minutes"), "hide_after_minutes"))
        form.addRow(t("settings_inbox_keep"), explained(self.choice(("popups", "inbox_keep_days"), [
            (0, t("settings_keep_forever")), (7, t("settings_keep_days", days=7)),
            (14, t("settings_keep_days", days=14))], "inbox_keep_days"), "inbox_keep_days"))
        # M8: the week's recap.
        locale = QLocale(i18n.LANGUAGE)
        days = [(recap.OFF, t("settings_recap_off"))] + [(day, locale.dayName(number).capitalize())
                                                         for number, day in enumerate(recap.DAYS, start=1)]
        form.addRow(t("settings_recap_day"), explained(self.choice(("popups", "recap_day"), days, "recap_day"),
                                                       "recap_day"))
        hours = {f"{hour:02d}:00" for hour in range(6, 23)} | {popups.make_settings(self.config).recap_time}
        form.addRow(t("settings_recap_time"), explained(self.choice(("popups", "recap_time"), [
            (hour, hour) for hour in sorted(hours)], "recap_time"), "recap_time"))
        return box

    def _marks(self) -> Card:
        box, form = self._section("marks", t("settings_marks"))
        form.addRow(t("settings_rounding"), explained(self.choice(("marks", "rounding"), [
            (0.1, t("settings_round_tenth")), (0.5, t("settings_round_half")), (0.0, t("settings_round_none"))],
            "rounding"), "rounding"))
        form.addRow(t("settings_pass"), explained(self.number(("marks", "pass_grade"), 1, 6, "pass_grade",
                                                              decimals=True), "pass_grade"))
        levels = self.value(("marks", "levels"))
        for name in (levels if isinstance(levels, dict) else {}):
            form.addRow(t("settings_level", level=name),
                        explained(self.number(("marks", "levels", name), 1, 6, f"level:{name}", decimals=True),
                                  f"level:{name}", t("help_level", level=name)))
        return box

    def _web(self) -> Card:
        box, form = self._section("web", t("settings_web"))
        form.addRow(t("settings_check_every"), explained(self.choice(("websites", "check_every"), [
            ("6h", t("settings_every_6h")), ("12h", t("settings_every_12h")), ("daily", t("settings_daily")),
            ("weekly", t("settings_weekly")), ("manual", t("settings_manual"))], "check_every"), "check_every"))
        form.addRow(t("settings_delay"), explained(self.number(("websites", "delay_seconds"), 1, 60, "delay_seconds"),
                                                   "delay_seconds"))
        form.addRow(t("settings_max_pages"), explained(self.number(("websites", "max_pages_per_site"), 10, 5000,
                                                                   "max_pages_per_site"), "max_pages_per_site"))
        # R4 (L3): one AI for everything, or each group its own (shown once you have two AIs, or chose it before).
        listed, split = self.ai_names(), self.value(("ai", "split")) is True
        if len(listed) > 1 or split:
            form.addRow(t("settings_split"), explained(self.choice(("ai", "split"), [
                (False, t("settings_split_one")), (True, t("settings_split_each"))], "split"), "split"))
            if not split:
                form.addRow(t("settings_one_ai"), explained(self.choice(("ai", "one_ai"), ai_choices(listed),
                                                                        "one_ai"), "one_ai"))
        # Q2, R3: each group of requests has its model and its effort: every model and every effort of its AI.
        choice = AiChoice(settings_group(self.config, "ai"))
        for purpose, names in claude_cli.GROUPS.items():
            ai = choice.name_for(purpose)
            fields = QHBoxLayout()
            fields.setSpacing(theme.size("space-xs"))
            if split:
                used = self.choice(("ai", "use", purpose), ai_choices(listed), f"use:{purpose}")
                used.setProperty("explained_by", "claude_" + purpose)
                fields.addWidget(used)
            if catalog.KNOWN.get(ai) is not None and catalog.KNOWN[ai].way == "local":
                self.local_models = self._installed(ai)
            for name, choices in zip(names, (model_choices(ai, self._installed(ai)), effort_choices(ai))):
                path = ("ai", ai, name)
                listed_box = self.choice(path, with_value(choices, self.value(path)), name)
                listed_box.setProperty("explained_by", "claude_" + purpose)   # K19: the row's "?" explains both lists
                fields.addWidget(listed_box)
            form.addRow(t("settings_group_" + purpose, ai=catalog.label_of(ai)), explained(fields, "claude_" + purpose))
        # R8: every product or analysis made again with what is chosen above (its window asks first).
        again = small_button(t("remake_button"), "refresh-cw")
        again.setObjectName("remake")
        again.clicked.connect(self.remake_requested)
        form.addRow("", explained(again, "remake"))
        # O5: who the AI's instructions are for.
        form.addRow(t("settings_school"), explained(self.name_field(("ai", "school"), "school", may_be_empty=True),
                                                    "school"))
        for key in ("material_language", "student_language"):
            form.addRow(t("settings_" + key), explained(self.name_field(("ai", key), key), key))
        # Q6: your own lines for each kind of request ("Back to the defaults" never empties them: they are your words).
        own = small_button(t("own_lines_button"), "pencil")
        own.setObjectName("own_lines_button")
        own.clicked.connect(self._own_lines)
        form.addRow(t("settings_own_lines"), explained(own, "own_lines"))
        box.layout().addWidget(muted(t("settings_ask_note"), "small"))
        return box

    def show_section(self, key: str) -> None:
        """R3: a section brought into view ("Choose another model" on the "Claude stopped" card: "web")."""
        box = next((box for box in self.findChildren(Card, f"settings:{key}") if box.isVisibleTo(self)), None)
        if box is not None:
            self.scroll.ensureWidgetVisible(box, 0, 0)

    def _own_lines(self) -> None:
        """Q6, "Your lines for the AI": the app's message of each kind of request, and your lines after it."""
        dialog = OwnLinesDialog(self.ai_messages(), self.value(("ai", "own_lines")), self)
        try:
            if not self.ask_window(dialog):
                return
            self.store(("ai", "own_lines"), dialog.result_lines())
        finally:
            done_with(dialog)

    def ai_messages(self) -> dict[str, str]:
        """The app's message of each kind of request, as it would be sent now (with Settings' languages and who it is
        for; an explanation and a part's summary in the interface's language)."""
        settings = settings_group(self.config, "ai")
        studies = analysis.Studies.of(settings)
        translation = str(self.config.get("translation_language") or "en")
        languages = [code for code in settings.get("languages") or [] if code in study.LANGUAGE_FIELDS] or ["en"]
        spoken = i18n.LANGUAGE if i18n.LANGUAGE in study.EXPLAIN_LANGUAGES else "en"
        return {
            "analysis": analysis.instructions(date.today(), translation, studies),
            "pack": study.pack_instructions(study.translation_for(languages), study.PARTS, languages, studies),
            "explain": study.explain_instructions(spoken, studies),
            "part_summary": study.part_summary_instructions(spoken, studies),
            "titles": titles.instructions(translation if translation in analysis.TRANSLATION_NAMES else "en", studies),
            "todo": activity_todo.instructions(translation, studies),
            "old_exam": exam_help.old_exam_instructions(studies),
            "mock_exam": exam_help.mock_instructions(study.translation_for(languages), studies),
            "exercises": exam_help.exercises_instructions(study.translation_for(languages), studies),
        }

    def ai_names(self) -> list[str]:
        """R4: the AIs of "My AIs", in the order of use."""
        return AiChoice(settings_group(self.config, "ai")).listed()

    def _ai_connection(self) -> Card:
        """L1: is Claude Code ready? Each step with ✓, or the button that fixes it. R4 (L2): "My AIs", every AI you
        added, in the order of use (the next one goes on when one stops), each with its steps and its calls a day."""
        box = Card(shadow=False)
        box.setObjectName("settings:ai_connection")
        header = explained(label(t("my_ais_title"), "card_title", wrap=False), "ai_connection")
        again = small_button(t("conn_check_again"), "refresh-cw")
        again.setObjectName("conn_check")
        again.clicked.connect(self._check_ais)
        header.addWidget(again)
        addable = [name for name in catalog.KNOWN if name not in self.ai_names()]
        if addable:
            add = small_button(t("my_ais_add"), "plus")
            add.setObjectName("my_ais_add")
            add.clicked.connect(partial(self._add_menu, add))
            header.addWidget(add)
        box.layout().addLayout(header)
        self.tool_rows = {}
        listed = self.ai_names()
        for number, name in enumerate(listed, start=1):
            box.layout().addLayout(self._ai_title(name, number, len(listed)))
            box.layout().addWidget(muted(t("my_ai_facts_" + name), "small"))   # R4f (L6): what it can do, before
            rows = QVBoxLayout()
            rows.setSpacing(theme.size("space-sm"))
            box.layout().addLayout(rows)
            if name == "claude":
                self.connection_rows = rows
                self._fill_connection()
                calls = self.number(("ai", "max_calls_per_day"), 1, CALLS_LIMIT, "max_calls_per_day")
                box.layout().addLayout(self._calls_row(calls, "max_calls_per_day"))
            else:
                self.tool_rows[name] = rows
                self._fill_tool(name)
                calls = self.number(("ai", name, "calls_per_day"), 1, CALLS_LIMIT, f"calls_per_day:{name}")
                calls.setProperty("explained_by", "calls_per_day")
                box.layout().addLayout(self._calls_row(calls, "calls_per_day"))
        return box

    def _pretend(self) -> bool:
        return self.connection is not None and self.connection.pretend

    def _calls_row(self, field: QLineEdit, help_name: str) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-sm"))
        row.addWidget(label(t("settings_calls"), "small", wrap=False))
        row.addLayout(explained(field, help_name))
        return row

    def _ai_title(self, name: str, number: int, count: int) -> QHBoxLayout:
        """R4: an AI's line in My AIs: its place in the order of use, its name, how it is used; move it, remove it."""
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-sm"))
        row.addWidget(label(f"{number}. {catalog.label_of(name)}", "strong", wrap=False))
        row.addWidget(muted(t("my_ai_way_" + name), "small"), stretch=1)
        for icon, step, tip, shown in (("chevron-up", -1, "my_ai_up", number > 1),
                                       ("chevron-down", 1, "my_ai_down", number < count)):
            if shown:
                move = small_button("", icon)
                move.setObjectName(f"my_ai_move:{name}:{step}")
                move.setToolTip(t(tip))
                move.clicked.connect(partial(self._move_ai, name, step))
                row.addWidget(move)
        if count > 1:
            remove = small_button(t("my_ai_remove"), "x")
            remove.setObjectName(f"my_ai_remove:{name}")
            remove.clicked.connect(partial(self._remove_ai, name))
            row.addWidget(remove)
        return row

    def _check_ais(self) -> None:
        if self.connection is not None:
            self.connection.check(force=True)
        if self.tools is not None:
            for name in self.ai_names():
                self.tools.check(name, force=True)

    def _add_menu(self, button) -> None:
        """"Add an AI…": the known AIs not in your list, each with how it is used."""
        menu = QMenu(button)
        menu.setObjectName("my_ais_menu")
        for name in catalog.KNOWN:
            if name not in self.ai_names():
                action = menu.addAction(t("my_ais_add_" + name))
                action.setObjectName(f"my_ais_add:{name}")
                action.triggered.connect(partial(self.add_ai, name))
        self.show_menu(menu, button)

    def show_menu(self, menu: QMenu, button) -> None:
        """The tests: their own (they trigger the menu's action)."""
        menu_under(menu, button)

    def add_ai(self, name: str, *_arguments) -> None:
        """R4: an AI joins the end of My AIs (the order of use); its card shows the steps to make it ready."""
        self.store(("ai", "my_ais"), self.ai_names() + [name])
        if self.tools is not None:
            self.tools.check(name, force=True)

    def _move_ai(self, name: str, step: int, *_arguments) -> None:
        listed = self.ai_names()
        index = listed.index(name)
        if 0 <= index + step < len(listed):
            listed[index], listed[index + step] = listed[index + step], listed[index]
            self.store(("ai", "my_ais"), listed)

    def _remove_ai(self, name: str, *_arguments) -> None:
        """Out of My AIs (its settings stay, for when you add it again); its groups go to the first AI left."""
        listed = [other for other in self.ai_names() if other != name]
        if listed:
            self.store(("ai", "my_ais"), listed)

    def _installed(self, name: str) -> tuple:
        """R4c: the models Ollama has on this PC, as its last free check read them."""
        state = self.tools.states.get(name) if self.tools is not None else None
        return tuple(getattr(state, "models", ()) or ())

    def _fill_tools(self) -> None:
        if any(self._installed(name) != self.local_models for name in self.ai_names()
               if catalog.KNOWN.get(name) is not None and catalog.KNOWN[name].way == "local"
               and name in [AiChoice(self.config.get("ai") or {}).name_for(group) for group in catalog.GROUPS]):
            self.build()   # R4c: the models of this PC changed: the rows list them
            return
        for name in list(self.tool_rows):
            self._fill_tool(name)

    def _fill_tool(self, name: str) -> None:
        """R4: another AI's steps (its own tool: installed, logged in with your account, ready), each with ✓ or the
        button that fixes it."""
        rows = self.tool_rows.get(name)
        if rows is None:
            return
        clear_layout(rows)
        if self._pretend():
            rows.addWidget(muted(t("conn_pretend"), "small"))
            return
        known = catalog.KNOWN[name]
        state = self.tools.states.get(name) if self.tools is not None else None
        if state is None:
            rows.addWidget(muted(t("key_checking") if known.way == "key" else t("tool_checking", tool=known.tool),
                                 "small"))
            return
        found = []
        if known.way == "local":   # R4c: Ollama answering on this PC, and its models
            if not state.installed:
                found.append(("bad", t("local_not_running"), "open_local"))
            else:
                found.append(("ok", t("local_running"), ""))
                if state.problem:
                    found.append(("unknown", t("local_unknown"), ""))
                elif not state.logged_in:
                    found.append(("bad", t("local_no_model", command=ollama.PULL_COMMAND), "copy_pull"))
                else:
                    found.append(("ok", t("local_models", models=", ".join(self._installed(name))), ""))
        elif known.way == "key":   # R4b: a key saved (Windows' Credential Manager), and accepted by its service
            if not state.installed:
                found.append(("bad", t("key_missing_" + name), "open"))
            else:
                found.append(("ok", t("key_saved"), "forget"))
                if state.problem:
                    found.append(("unknown", t("key_unknown"), ""))
                elif not state.logged_in:
                    found.append(("bad", t("key_refused", ai=known.label), "open"))
                else:
                    found.append(("ok", t("key_works", ai=known.label), ""))
        elif not state.installed:
            found.append(("bad", t("tool_not_installed_" + name), "copy"))
        else:
            found.append(("ok", t("tool_installed", tool=known.tool), ""))
            if state.problem:
                found.append(("unknown", t("tool_unknown", tool=known.tool), ""))
            elif not state.logged_in:
                found.append(("bad", t("tool_logged_out", ai=known.label), "login"))
            elif not state.subscription:
                found.append(("bad", t("tool_api_key", ai=known.label, tool=known.tool), "login"))
            else:
                found.append(("ok", t("tool_logged_in", ai=known.label), "change"))
        analysis = self.tools.analysis
        if analysis.choice.standing_in(name):   # R4 (L4): another AI works in its place now
            other, until = analysis.choice.stand_ins[name]
            found.append(("unknown", t("my_ai_stand_in", ai=catalog.label_of(other), time=until.strftime("%H:%M")),
                          ""))
        if analysis.is_paused(name):
            pause = analysis.pauses[name]
            found.append(("bad", t("ai_other_paused", ai=known.label, reason=reason_text(pause.reason, ai=name),
                                   time=pause.until.strftime("%H:%M")), "try"))
        elif state.installed and state.logged_in and state.subscription:
            found.append(("ok", t("conn_ready", used=analysis.calls_used(name), limit=analysis.max_calls_of(name)), ""))
        for mark, text, fix in found:
            rows.addLayout(self._tool_row(name, mark, text, fix))
        if known.way == "key" and not (state.installed and state.logged_in):
            rows.addLayout(self._key_field(name))
        if self.tools.busy(name):
            rows.addWidget(muted(t("tool_checking", tool=known.tool), "small"))
        elif self.tools.polling(name):
            rows.addWidget(muted(t("conn_waiting_login"), "small"))

    def _tool_row(self, name: str, mark: str, text: str, fix: str) -> QHBoxLayout:
        row = mark_row(mark, text)
        known = catalog.KNOWN[name]
        button = None
        if fix == "copy":
            button = small_button(t("tool_copy"), "file-text")
            button.clicked.connect(partial(self._copy, codex_cli.INSTALL_COMMAND))
        elif fix == "login":
            button = small_button(t("tool_log_in", ai=known.label), "external-link")
            button.clicked.connect(partial(self.tools.log_in, name))
        elif fix == "change":
            button = small_button(t("conn_change_account"), "log-out")
            button.clicked.connect(partial(self.tools.change_account, name))
        elif fix == "try":
            button = small_button(t("ai_try_now"), "refresh-cw")
            button.clicked.connect(lambda: self.tools.analysis.try_now())
        elif fix == "open":   # R4b: where the AI's key is made (your browser)
            button = small_button(t("key_open_" + name), "external-link")
            button.clicked.connect(partial(self.open_link, gemini_api.KEY_PAGE))
        elif fix == "forget":
            button = small_button(t("key_forget"), "x")
            button.clicked.connect(partial(self._forget_key, name))
        elif fix == "open_local":   # R4c: where Ollama is downloaded (your browser)
            button = small_button(t("local_open"), "external-link")
            button.clicked.connect(partial(self.open_link, ollama.SITE))
        elif fix == "copy_pull":
            button = small_button(t("tool_copy"), "file-text")
            button.clicked.connect(partial(self._copy, ollama.PULL_COMMAND))
        if button is not None:
            button.setObjectName(f"tool_{fix}:{name}")
            row.addWidget(button, alignment=Qt.AlignmentFlag.AlignTop)
        return row

    def _key_field(self, name: str) -> QHBoxLayout:
        """R4b: the field where you paste the AI's key (shown as dots), and "Save the key"."""
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-sm"))
        edit = QLineEdit()
        edit.setObjectName(f"key:{name}")
        edit.setProperty("explained_by", "ai_key")
        edit.setEchoMode(QLineEdit.EchoMode.Password)
        edit.setPlaceholderText(t("key_paste_hint"))
        edit.setMinimumWidth(theme.size("path-width"))
        save = small_button(t("key_save"), "check")
        save.setObjectName(f"key_save:{name}")
        save.clicked.connect(partial(self._save_key, name, edit))
        row.addWidget(edit, stretch=1)
        row.addWidget(save)
        row.addWidget(setting_help("ai_key"))
        return row

    def _save_key(self, name: str, edit: QLineEdit, *_arguments) -> None:
        """R4b: into Windows' Credential Manager (never config.json or the log); the field is emptied at once."""
        key = "".join(edit.text().split())
        edit.clear()
        if not key:
            self.saved.emit(t("key_empty"))
            return
        try:
            keys.save(name, key)
        except keys.StoreError as error:
            logger.warning("A key could not be saved in Windows' Credential Manager: %s", error)
            self.saved.emit(t("key_not_saved"))
            return
        logger.info("A key of %s was saved in Windows' Credential Manager", name)
        self.saved.emit(t("key_saved_done"))
        if self.tools is not None:
            self.tools.check(name, force=True)

    def _forget_key(self, name: str, *_arguments) -> None:
        ai = catalog.label_of(name)
        if not self.ask(self, t("key_forget_title", ai=ai), t("key_forget_text", ai=ai), t("key_forget")):
            return
        try:
            keys.forget(name)
        except keys.StoreError as error:
            logger.warning("A key could not be removed from Windows' Credential Manager: %s", error)
        if self.tools is not None:
            self.tools.check(name, force=True)

    def open_link(self, address: str, *_arguments) -> None:
        """A page of the web in your browser (the tests: their own)."""
        QDesktopServices.openUrl(QUrl(address))

    def _copy(self, text: str, *_arguments) -> None:
        QGuiApplication.clipboard().setText(text)
        self.saved.emit(t("tool_copied"))

    def _fill_connection(self) -> None:
        if not hasattr(self, "connection_rows"):
            return
        clear_layout(self.connection_rows)
        control = self.connection
        if control is None or control.pretend:
            self.connection_rows.addWidget(muted(t("conn_pretend"), "small"))
            return
        state = control.state
        if state is None:
            self.connection_rows.addWidget(muted(t("conn_checking"), "small"))
            return
        rows = []
        if not state.installed:
            rows.append(("bad", t("conn_not_installed"), ""))
        else:
            rows.append(("ok", t("conn_installed"), ""))
            if state.problem:
                rows.append(("unknown", t("conn_unknown"), ""))
            elif not state.logged_in:
                rows.append(("bad", t("conn_logged_out"), "login"))
            else:
                soon = state.expires is not None and state.expires - datetime.now() < timedelta(days=3)
                until = (t("conn_until", date=i18n.facts(local_date(state.expires.date(), "ddd d MMM"),
                                                          state.expires.strftime("%H:%M")))
                         if state.expires is not None else "")
                # O26: the account's e-mail, on this screen only (never saved or logged: the user's answer).
                rows.append(("unknown" if soon else "ok",
                             i18n.facts(t("conn_logged_in"), state.plan.capitalize(), until, state.email)
                             + (" — " + t("conn_ends_soon") if soon else ""), "login" if soon else "change"))
                rows.append(("ok", t("conn_subscription"), "") if state.subscription
                            else ("bad", t("conn_api_key"), "login"))
        analysis = control.analysis
        if analysis.choice.standing_in("claude"):   # R4 (L4): another AI works in Claude's place now
            other, until = analysis.choice.stand_ins["claude"]
            rows.append(("unknown", t("my_ai_stand_in", ai=catalog.label_of(other), time=until.strftime("%H:%M")),
                         ""))
        if analysis.is_paused():
            rows.append(("bad", analysis.status_text(), "try"))
        elif state.installed and state.logged_in and state.subscription:
            rows.append(("ok", t("conn_ready", used=analysis.calls_used("claude"), limit=analysis.max_calls), ""))
        for mark, text, fix in rows:
            self.connection_rows.addLayout(self._connection_row(mark, text, fix))
        if control.busy():
            self.connection_rows.addWidget(muted(t("conn_checking"), "small"))
        elif control.poll.isActive():
            self.connection_rows.addWidget(muted(t("conn_waiting_login"), "small"))

    def _connection_row(self, mark: str, text: str, fix: str) -> QHBoxLayout:
        row = mark_row(mark, text)
        if fix == "login":
            button = small_button(t("conn_log_in"), "external-link")
            button.setObjectName("conn_log_in")
            button.clicked.connect(lambda: self.connection.log_in())
            row.addWidget(button, alignment=Qt.AlignmentFlag.AlignTop)
        elif fix == "change":   # O26
            button = small_button(t("conn_change_account"), "log-out")
            button.setObjectName("conn_change")
            button.clicked.connect(lambda: self.connection.change_account())
            row.addWidget(button, alignment=Qt.AlignmentFlag.AlignTop)
        elif fix == "try":
            button = small_button(t("ai_try_now"), "refresh-cw")
            button.setObjectName("conn_try_now")
            button.clicked.connect(lambda: self.connection.analysis.try_now())
            row.addWidget(button, alignment=Qt.AlignmentFlag.AlignTop)
        return row

    def _cyberlearn(self) -> Card:
        """The school account (17a to 17d; 38b: everything of it here): its platform's address first (Cyberlearn's
        by default, any Moodle), the login and its reminder, the pause between two requests, the calendar and its
        courses."""
        box, form = self._section("cyberlearn", t("settings_cyberlearn"))
        site = QLineEdit(str(self.value(("cyberlearn", "site")) or ""))
        site.setObjectName("school_site")
        site.setPlaceholderText(default_of(("cyberlearn", "site")))
        site.setMinimumWidth(theme.size("calendar-field-width"))
        site.setLayoutDirection(Qt.LayoutDirection.LeftToRight)   # an address is written left to right
        site.editingFinished.connect(partial(self._site_done, site))
        form.addRow(t("settings_school_site"), explained(site, "school_site"))
        self._login_rows(box)
        school = settings_form()
        school.addRow(t("settings_school_delay"), explained(self.number(("cyberlearn", "delay_seconds"), 1, 60,
                                                                        "school_delay_seconds"),
                                                            "school_delay_seconds"))
        box.layout().addLayout(school)
        calendar = settings_form()
        address = QLineEdit(str(self.value(("cyberlearn", "calendar_url")) or ""))
        address.setObjectName("calendar_url")
        address.setEchoMode(QLineEdit.EchoMode.Password)   # it holds a key: never shown on the screen
        address.setPlaceholderText(t("settings_calendar_hint"))
        address.setMinimumWidth(theme.size("calendar-field-width"))
        address.editingFinished.connect(partial(self._address_done, address))
        check = small_button(t("settings_calendar_check"), "refresh-cw")
        check.setObjectName("calendar_check")
        check.clicked.connect(lambda: self.calendar.check() if self.calendar is not None else None)
        row = QHBoxLayout()
        row.addWidget(address)
        row.addWidget(check)
        row.addWidget(setting_help("calendar_url"))
        calendar.addRow(t("settings_calendar"), row)
        calendar.addRow(t("settings_calendar_hours"), explained(self.number(("cyberlearn", "calendar_hours"), 1, 168,
                                                                            "calendar_hours"), "calendar_hours"))
        box.layout().addLayout(calendar)
        box.layout().addWidget(muted(t("settings_calendar_how"), "small"))
        self.calendar_state = muted("", "small")
        self.calendar_state.setObjectName("calendar_state")
        box.layout().addWidget(self.calendar_state)
        self.courses = QVBoxLayout()
        self.courses.setSpacing(theme.size("space-xs"))
        box.layout().addLayout(self.courses)
        self._fill_calendar()
        return box

    def _login_rows(self, box: Card) -> None:
        """The login to the school account (17b): its state, its buttons, "Download", and its reminder."""
        login = QHBoxLayout()
        login.setSpacing(theme.size("space-sm"))
        self.login_state = label("", "", wrap=False)
        self.login_state.setObjectName("login_state")
        self.login_button = small_button(t("settings_login_button"), "globe")
        self.login_button.setObjectName("login")
        self.login_button.clicked.connect(lambda: self.login.login() if self.login is not None else None)
        self.logout_button = small_button(t("settings_logout_button"), "log-out")
        self.logout_button.setObjectName("logout")
        self.logout_button.clicked.connect(lambda: self.login.logout() if self.login is not None else None)
        download = small_button(t("cyberlearn_download"), "download")
        download.setObjectName("cyberlearn_download")
        download.clicked.connect(lambda: self.downloads.download() if self.downloads is not None else None)
        if self.downloads is not None:
            WorkRing(download, self.downloads.work)   # its progress (F2)
        login.addWidget(self.login_state, stretch=1)
        login.addWidget(self.login_button)
        login.addWidget(self.logout_button)
        login.addWidget(download)
        box.layout().addLayout(explained(label(t("settings_login"), "strong", wrap=False), "login"))
        box.layout().addLayout(login)
        login_days = settings_form()
        login_days.addRow(t("settings_login_days"), explained(self.number(("cyberlearn", "login_reminder_days"), 1, 30,
                                                                          "login_reminder_days"),
                                                              "login_reminder_days"))
        box.layout().addLayout(login_days)
        self._fill_login()

    def _site_done(self, edit: QLineEdit) -> None:
        """38b: the school platform's address: https only; empty is Cyberlearn's again; a new one forgets the session,
        which was the old site's (the main window does it: 41g)."""
        text = edit.text().strip().rstrip("/")
        if "?" in text or "#" in text:
            # 41f: the calendar's address pasted here by mistake: its key is neither kept nor left on the screen.
            edit.setText(self.value(("cyberlearn", "site")))
            show_problem(edit, t("settings_site_only"))
            return
        if text and not text.lower().startswith("https://"):
            show_problem(edit, t("settings_calendar_wrong"))
            return
        show_problem(edit, "")
        text = text or default_of(("cyberlearn", "site"))
        edit.setText(text)
        if text != self.value(("cyberlearn", "site")):
            self.store(("cyberlearn", "site"), text)

    def _fill_login(self) -> None:
        """Logged in to Cyberlearn, or not (17b)."""
        session = self.login.session if self.login is not None else None
        self.login_state.setText(t("login_state_in", time=session.since.strftime("%H:%M")) if session
                                 else t("login_state_out"))
        self.login_button.setVisible(session is None)
        self.logout_button.setVisible(session is not None)

    def _address_done(self, edit: QLineEdit) -> None:
        text = edit.text().strip()
        if text and not text.lower().startswith("https://"):
            show_problem(edit, t("settings_calendar_wrong"))
            return
        show_problem(edit, "")
        if text != self.value(("cyberlearn", "calendar_url")):
            self.store(("cyberlearn", "calendar_url"), text)
            if text and self.calendar is not None:
                self.calendar.check()   # a new address: read it at once

    def _fill_calendar(self) -> None:
        """The last reading, and the courses with their subject."""
        last = cyberlearn.last_check(self.conn)
        if self.calendar is not None and self.calendar.busy():
            state = t("settings_calendar_reading")
        elif last is None:
            state = t("settings_calendar_never")
        else:
            moment = datetime.fromisoformat(last["checked_at"])
            when = i18n.facts(local_date(moment.date(), "ddd d MMM"), moment.strftime("%H:%M"))
            state = (t("settings_calendar_last", when=when, count=last["events"]) if last["outcome"] == "ok"
                     else t("settings_calendar_last_failed", when=when, reason=last["detail"] or ""))
        self.calendar_state.setText(state)
        clear_layout(self.courses)
        found = cyberlearn.courses(self.conn)
        if found:
            self.courses.addLayout(explained(label(t("settings_calendar_courses"), "strong", wrap=False), "courses"))
        subjects = db.list_subjects(self.conn)
        for course in found:
            line = QHBoxLayout()
            line.setSpacing(theme.size("space-sm"))
            counts = [t("settings_course_dates", count=course.events) if course.events or not course.moodle_id else "",
                      t("settings_course_files", count=course.files) if course.files else ""]
            line.addWidget(ElidedLabel(i18n.facts(course.title, *counts)), stretch=1)   # O24: a long course name
            box = hand(QComboBox())
            box.setObjectName(f"course:{course.course}")
            box.addItem(t("settings_course_none"), None)
            for subject in subjects:
                box.addItem(subject_dot(subject["color"] or 0), subject["name"], subject["id"])
            chosen = course.subject_id if course.confirmed else course.proposed
            box.setCurrentIndex(max(0, box.findData(chosen)))
            box.currentIndexChanged.connect(partial(self._link_course, course.course, box))
            line.addWidget(box)
            if course.confirmed:
                line.addWidget(chip(t("settings_course_linked") if course.subject_id else t("settings_course_out"),
                                    "done" if course.subject_id else ""))
            elif box.currentData() is None:
                # "Confirm" beside "— no subject —" was easy to click while meaning "yes, this course".
                leave = small_button(t("settings_course_leave_out"), "x")
                leave.setObjectName(f"confirm_course:{course.course}")
                leave.setToolTip(t("settings_course_leave_out_tip"))
                leave.clicked.connect(partial(self._link_course, course.course, box))
                line.addWidget(leave)
            else:
                confirm = small_button(t("settings_course_confirm"), "check")
                confirm.setObjectName(f"confirm_course:{course.course}")
                confirm.setToolTip(t("settings_course_proposed"))
                confirm.clicked.connect(partial(self._link_course, course.course, box))
                line.addWidget(confirm)
            if course.moodle_id and not (course.confirmed and course.subject_id):
                new = small_button(t("settings_course_new_subject"), "plus")
                new.setObjectName(f"new_subject:{course.course}")
                new.setToolTip(t("settings_course_new_subject_tip"))
                new.clicked.connect(partial(self.new_subject_requested.emit, course.course))
                line.addWidget(new)
            self.courses.addLayout(line)

    def _link_course(self, course: str, box: QComboBox, *_arguments) -> None:
        cyberlearn.link(self.conn, course, box.currentData())
        self.changed.emit(("calendar",))
        self.saved.emit(t("settings_saved"))
        self._fill_calendar()

    def _advanced(self) -> Card:
        box = Card(shadow=False)
        box.setObjectName("settings:advanced")
        header = QHBoxLayout()
        header.addWidget(group_toggle(t("settings_advanced"), self.advanced_open, self._toggle_advanced))
        header.addStretch()
        if self.advanced_open:
            reset = small_button(t("settings_defaults"), "refresh-cw")
            reset.setObjectName("defaults:advanced")
            reset.clicked.connect(partial(self.defaults, "advanced", t("settings_advanced")))
            header.addWidget(reset)
        box.layout().addLayout(header)
        if not self.advanced_open:
            return box
        form = settings_form()
        folder = QHBoxLayout()
        path = ElidedLabel(mode=Qt.TextElideMode.ElideMiddle)
        path.setObjectName("etudes_path")
        path.setMinimumWidth(theme.size("path-width"))   # else the row's natural width left it none
        path.set_full_text(str(self.value(("etudes_folder",))))
        change = small_button(t("settings_change_folder"), "folder-open")
        change.setObjectName("change_folder")
        change.clicked.connect(self._change_folder)
        folder.addWidget(path, stretch=1)
        folder.addWidget(change)
        folder.addWidget(setting_help("etudes_folder"))
        form.addRow(t("settings_etudes"), folder)
        form.addRow(t("settings_second_backup"), self._second_backup())
        form.addRow(t("settings_scan"), explained(self.number(("scan_interval_minutes",), 5, 1440,
                                                              "scan_interval_minutes"), "scan_interval_minutes"))
        form.addRow(t("settings_max_file"), explained(self.number(("websites", "max_file_mb"), 1, 1000, "max_file_mb"),
                                                      "max_file_mb"))
        form.addRow(t("settings_canton"), explained(self.choice(("planner", "canton"),
                                                                [(code, code) for code in CANTONS], "canton"),
                                                    "canton"))
        extra = QLineEdit(", ".join(self.value(("planner", "extra_holidays")) or []))
        extra.setObjectName("extra_holidays")
        extra.setPlaceholderText(t("settings_extra_hint"))
        extra.editingFinished.connect(partial(self._extra_done, extra))
        form.addRow(t("settings_extra_holidays"), explained(extra, "extra_holidays"))
        for key, lowest, highest in (("margin_before_minutes", 0, 120), ("margin_after_minutes", 0, 120),
                                     ("keep_up_days", 1, 60), ("old_exam_days", 0, 30)):
            form.addRow(t("settings_" + key), explained(self.number(("planner", key), lowest, highest, key), key))
        form.addRow(t("settings_revision_examen"), explained(self.number(("planner", "revision_days", "examen"), 0, 60,
                                                                         "revision_examen"), "revision_examen"))
        form.addRow(t("settings_revision_test"), explained(self.number(("planner", "revision_days", "test"), 0, 30,
                                                                       "revision_test"), "revision_test"))
        form.addRow(t("settings_remind"), explained(self.choice(("popups", "remind_minutes"), [
            (minutes, t(f"settings_remind_{minutes}")) for minutes in popups.REMIND_CHOICES], "remind_minutes"),
            "remind_minutes"))   # K18
        box.layout().addLayout(form)
        buttons = QHBoxLayout()
        log = small_button(t("settings_open_log"), "file-text")
        log.setObjectName("open_log")
        log.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(LOG_PATH))))
        backups = small_button(t("settings_open_backups"), "folder-open")
        backups.setObjectName("open_backups")
        backups.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(DATA_DIR / "backups"))))
        buttons.addWidget(log)
        buttons.addWidget(backups)
        buttons.addStretch()
        box.layout().addLayout(buttons)
        return box

    # ----- fields -----

    def choice(self, path: tuple, options: list[tuple], name: str) -> QComboBox:
        box = hand(QComboBox())
        box.setObjectName(name)
        for value, text in options:
            box.addItem(text, value)
        current = self.value(path)
        index = next((number for number, (value, _text) in enumerate(options) if value == current), 0)
        box.setCurrentIndex(index)
        box.currentIndexChanged.connect(lambda _index: self.store(path, box.currentData()))
        return box

    def check(self, path: tuple, text: str, name: str) -> QCheckBox:
        box = hand(QCheckBox(text))
        box.setObjectName(name)
        box.setChecked(self.value(path) is not False)
        box.toggled.connect(lambda on: self.store(path, on))
        return box

    def number(self, path: tuple, lowest: float, highest: float, name: str, decimals: bool = False) -> QLineEdit:
        """A number field; `decimals`: a grade, written like one ("4.0")."""
        value = self.value(path)
        edit = QLineEdit(marks.grade_text(value) if decimals and isinstance(value, (int, float)) else number_text(value))
        edit.setObjectName(name)
        pattern = r"\d{0,2}([.,]\d{0,2})?" if decimals else r"\d{0,4}"
        edit.setValidator(QRegularExpressionValidator(QRegularExpression(pattern), edit))
        edit.setFixedWidth(theme.size("number-field-width"))
        edit.editingFinished.connect(partial(self._number_done, edit, path, lowest, highest, decimals))
        return edit

    def _number_done(self, edit: QLineEdit, path: tuple, lowest: float, highest: float, decimals: bool) -> None:
        try:
            value = float(edit.text().replace(",", ".")) if decimals else int(edit.text())
        except ValueError:
            value = None
        if value is None or not lowest <= value <= highest:
            show_problem(edit, t("settings_range", lowest=number_text(lowest), highest=number_text(highest)))
            return
        show_problem(edit, "")
        if value != self.value(path):
            self.store(path, value)

    def name_field(self, path: tuple, name: str, may_be_empty: bool = False) -> QLineEdit:
        """O5: a short name (the school, a language). Emptied, the default comes back, unless it may be empty."""
        edit = QLineEdit(str(self.value(path) or ""))
        edit.setObjectName(name)
        edit.setMaxLength(80)
        edit.setFixedWidth(theme.size("name-field-width"))
        edit.editingFinished.connect(partial(self._name_done, edit, path, may_be_empty))
        return edit

    def _name_done(self, edit: QLineEdit, path: tuple, may_be_empty: bool) -> None:
        value = " ".join(edit.text().split())
        if not value and not may_be_empty:
            value = default_of(path)
            edit.setText(value)
        if value != self.value(path):
            self.store(path, value)

    def _day_row(self, grid: QGridLayout, line: int, path: tuple, title: str) -> None:
        rule = self.value(path) if isinstance(self.value(path), dict) else default_of(path)
        free = rule.get("free") or ["", ""]
        edits = [QLineEdit(free[0]), QLineEdit(free[1]), QLineEdit(str(rule.get("max_blocks", ""))),
                 QLineEdit(", ".join(f"{start}–{end}" for start, end in rule.get("meals", [])))]
        names = ("from", "to", "blocks", "meals")
        for edit, name in zip(edits, names):
            edit.setObjectName(f"{path[-1]}:{name}")
            edit.editingFinished.connect(partial(self._day_done, path, edits))
        for edit in edits[:2]:
            edit.setValidator(QRegularExpressionValidator(QRegularExpression(TIME), edit))
            edit.setFixedWidth(theme.size("number-field-width"))
        edits[2].setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,2}"), edits[2]))
        edits[2].setFixedWidth(theme.size("number-field-width"))
        grid.addWidget(label(title, "", wrap=False), line, 0)
        for column, edit in enumerate(edits, start=1):
            grid.addWidget(edit, line, column)

    def _day_done(self, path: tuple, edits: list[QLineEdit]) -> None:
        start, end, blocks, meals_text = (edit.text().strip() for edit in edits)
        problem = ""
        if not (re.fullmatch(TIME, start) and re.fullmatch(TIME, end)) or \
                planner.minutes_of(clock_text(start)) >= planner.minutes_of(clock_text(end)):
            problem = t("settings_time_wrong")
        meals = []
        for part in filter(None, (piece.strip() for piece in meals_text.split(","))):
            found = MEAL.match(part)
            if not found or planner.minutes_of(clock_text(found.group(1))) >= planner.minutes_of(clock_text(found.group(3))):
                show_problem(edits[3], t("settings_meals_wrong"))
                return
            meals.append([clock_text(found.group(1)), clock_text(found.group(3))])
        show_problem(edits[3], "")
        show_problem(edits[0], problem)
        show_problem(edits[1], problem)
        if problem or not blocks.isdigit():
            show_problem(edits[2], "" if blocks.isdigit() else t("settings_range", lowest=0, highest=12))
            return
        rule = {"free": [clock_text(start), clock_text(end)], "meals": meals, "max_blocks": min(12, int(blocks))}
        show_problem(edits[2], "")
        if rule != self.value(path):
            self.store(path, rule)

    def _extra_done(self, edit: QLineEdit) -> None:
        parts = [part.strip().lower() for part in edit.text().split(",") if part.strip()]
        if not all(EXTRA_HOLIDAY.match(part) for part in parts):
            show_problem(edit, t("settings_holidays_wrong"))
            return
        show_problem(edit, "")
        if parts != self.value(("planner", "extra_holidays")):
            self.store(("planner", "extra_holidays"), parts)

    # ----- saving -----

    def value(self, path: tuple):
        found = self.config
        for key in path:
            if not isinstance(found, dict) or key not in found:
                return default_of(path)
            found = found[key]
        return found

    def _put(self, path: tuple, value) -> None:
        group = self.config
        for key in path[:-1]:
            if not isinstance(group.get(key), dict):
                group[key] = {}
            group = group[key]
        old = group.get(path[-1])
        if isinstance(old, dict) and isinstance(value, dict):
            # The same dict: the pages that hold a group (the plan, the pop-ups) see the change.
            old.clear()
            old.update(value)
        else:
            group[path[-1]] = value

    def _save(self) -> None:
        if self.config_path is not None:
            save_config(self.config_path, self.config)

    def keep(self, path: tuple, value) -> None:
        """N4: a choice a page keeps by itself ("List | Month"): saved quietly, with no message."""
        self._put(path, value)
        self._save()

    def store(self, path: tuple, value) -> None:
        """Save one setting, tell the app, and say so. R4: a change of which AI is used builds the page again (its
        rows show that AI's models and efforts, and My AIs its order)."""
        if path == ("ai", "split") and value is True:
            # R4: "each kind its own" starts from the AI each kind uses now: nothing changes until you choose.
            now = AiChoice(settings_group(self.config, "ai"))
            self._put(("ai", "use"), {group: now.name_for(group) for group in catalog.GROUPS})
        self._put(path, value)
        self._save()
        self.changed.emit(path)
        if path in RESTART:
            self.restart_needed = True
            self.restart_row.show()
        if path in AI_CHOICES:
            self.build()
        self.saved.emit(t("settings_saved"))

    def defaults(self, key: str, title: str) -> None:
        """"Back to the defaults" for one section, after a question."""
        if not self.ask(self, t("settings_defaults"), t("settings_defaults_text", section=title),
                        t("settings_defaults_yes")):
            return
        for path in SECTIONS[key]:
            self._put(path, default_of(path))
        self._save()
        for path in SECTIONS[key]:
            self.changed.emit(path)
            self.restart_needed = self.restart_needed or path in RESTART
        self.build()
        self.saved.emit(t("settings_defaults_done"))

    # ----- the rest -----

    def _shortcut(self, box: QCheckBox, which: str, on: bool) -> None:
        """Start with Windows ("startup", with --autostart) or the Start menu. The folder is looked up
        now, not when the page was built (a test gives its own folder)."""
        folder = self.startup_folder() if which == "startup" else self.start_menu_folder()
        try:
            autostart.switch(folder, on, which == "startup")
        except Exception as error:
            box.blockSignals(True)
            box.setChecked(not on)
            box.blockSignals(False)
            self.saved.emit(t("settings_shortcut_failed", error=str(error)[:120] or type(error).__name__))
            return
        self.saved.emit(t("settings_saved"))

    def _toggle_advanced(self) -> None:
        self.advanced_open = not self.advanced_open
        self._rebuild_card(self._advanced)

    def _second_backup(self) -> QVBoxLayout:
        """M7: a second folder for the daily copy (OneDrive, a USB stick); under it, how it goes."""
        chosen = str(self.value(("second_backup_folder",)) or "")
        lines = QVBoxLayout()
        lines.setSpacing(theme.size("space-xs"))
        row = QHBoxLayout()
        path = ElidedLabel(mode=Qt.TextElideMode.ElideMiddle)
        path.setObjectName("second_backup_path")
        path.setMinimumWidth(theme.size("path-width"))
        path.set_full_text(chosen or t("settings_second_backup_none"))
        choose = small_button(t("settings_choose_folder"), "folder-open")
        choose.setObjectName("second_backup_choose")
        choose.clicked.connect(self._choose_second_backup)
        row.addWidget(path, stretch=1)
        row.addWidget(choose)
        if chosen:
            stop = small_button(t("settings_second_backup_stop"), "x")
            stop.setObjectName("second_backup_stop")
            stop.clicked.connect(lambda: self._set_second_backup(""))
            row.addWidget(stop)
        row.addWidget(setting_help("second_backup"))
        lines.addLayout(row)
        found = self.second.found.get(Path(chosen).as_posix()) if chosen else None
        if found is not None:
            reachable, last = found   # 41j: never the folder itself (one of the network may be offline)
            state = (t("settings_second_backup_missing") if not reachable
                     else t("settings_second_backup_last", date=local_date(last, "ddd d MMM")) if last
                     else t("settings_second_backup_empty"))
            note = muted(state, "small")
            note.setObjectName("second_backup_state")
            lines.addWidget(note)
        return lines

    def _second_found(self, folder: str) -> None:
        chosen = str(self.value(("second_backup_folder",)) or "")
        if self.advanced_open and chosen and Path(chosen).as_posix() == folder:
            self._rebuild_card(self._advanced)

    def _choose_second_backup(self) -> None:
        chosen = self.pick_folder(str(self.value(("second_backup_folder",)) or Path.home()))
        if chosen:
            self._set_second_backup(Path(chosen).as_posix())

    def _set_second_backup(self, folder: str) -> None:
        self.store(("second_backup_folder",), folder)
        if folder:
            try:
                self.copy_elsewhere(Path(folder))
            except Exception as error:   # a folder that refuses (read only): said, the setting stays
                self.saved.emit(t("settings_shortcut_failed", error=str(error)[:120] or type(error).__name__))
        self._rebuild_card(self._advanced)   # both folders are in Advanced

    def _change_folder(self) -> None:
        chosen = self.pick_folder(str(self.value(("etudes_folder",))))
        if chosen and Path(chosen).as_posix() != self.value(("etudes_folder",)):
            self.store(("etudes_folder",), Path(chosen).as_posix())
            self._rebuild_card(self._advanced)

    def _fill_vacations(self) -> None:
        clear_layout(self.vacations)
        rows = self.conn.execute("SELECT * FROM vacations ORDER BY first_day, id").fetchall()
        if not rows:
            self.vacations.addWidget(muted(t("settings_no_vacations"), "small"))
        for row in rows:
            line = QHBoxLayout()
            first, last = date.fromisoformat(row["first_day"]), date.fromisoformat(row["last_day"])
            kind = t("settings_vacation_" + row["kind"]) if row["kind"] in ("rest", "study") else row["kind"]
            line.addWidget(label(i18n.facts(row["title"] or "", local_date(first, "d MMM yyyy") + " – "
                                            + local_date(last, "d MMM yyyy"), kind), "", wrap=False), stretch=1)
            delete = push_button("", "small")
            delete.setObjectName(f"delete_vacation:{row['id']}")
            delete.setToolTip(t("inbox_delete"))
            theme.set_icon(delete, "x")
            delete.clicked.connect(partial(self._delete_vacation, row["id"]))
            line.addWidget(delete)
            self.vacations.addLayout(line)

    def _add_vacation(self) -> None:
        dialog = VacationDialog(self.conn, date.today(), self)
        try:
            if not self.ask_window(dialog):
                return
            dialog.save()
        finally:
            done_with(dialog)   # P43
        self._fill_vacations()
        self.changed.emit(("vacations",))
        self.saved.emit(t("settings_saved"))

    def _delete_vacation(self, vacation_id: int) -> None:
        planner.delete_vacation(self.conn, vacation_id)
        self._fill_vacations()
        self.changed.emit(("vacations",))
        self.saved.emit(t("settings_saved"))
