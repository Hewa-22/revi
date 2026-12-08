"""
The app's settings, saved in config.json in the project folder (V4: an installed copy's in %LOCALAPPDATA%\\Revi).

You can edit config.json by hand: close the app, change a value, start it again.
In paths, use / instead of \\ (example: "C:/Users/you/Documents/Etudes").
"""
import copy
import json
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

# Default values. Any setting missing from config.json gets its value from here.
# When a later stage adds a new setting, we add it here and it appears in config.json by itself.
DEFAULTS = {
    # Language of the menus and windows: "en" (English), "fr" (French) or "ar" (Arabic, right-to-left).
    "interface_language": "en",
    # Translation shown under French titles: "en", "ar" or "none" (used from Stage 4).
    "translation_language": "en",
    # The look: "system" (follow Windows, light or dark), "light" or "dark".
    "theme": "system",
    # The small movements (part D1): rings and bars that fill up, pages that fade in, the check
    # mark that pops. false = everything appears at once.
    "movements": True,
    # N3, the look's options (Settings, General): the accent colour ("blue", "orange", "green", "purple", "pink"),
    # the text size ("small", "normal", "large"), the spacing ("comfortable", "compact") and the corners ("round",
    # "less"). The colour changes at once, the others after a restart. A wrong value counts as the default.
    "look": {"accent": "blue", "text_size": "normal", "spacing": "comfortable", "corners": "round"},
    # Which of NEW_DEFAULTS' changes this file has had (the app writes it).
    "defaults_version": 1,
    "etudes_folder": (Path.home() / "Documents" / "Etudes").as_posix(),
    # M7: a second folder for the daily copy of your data (OneDrive, a USB stick); "": none.
    "second_backup_folder": "",
    "scan_interval_minutes": 30,
    # Course websites (Stage 3).
    "websites": {
        # Seconds to wait between two requests to a site (at least 1, to be polite).
        "delay_seconds": 3,
        # Stop after this many pages and documents for one site.
        "max_pages_per_site": 300,
        # Files bigger than this (in MB) are skipped.
        "max_file_mb": 50,
        # How often the websites are checked automatically: "6h", "12h", "daily", "weekly" or "manual".
        "check_every": "daily",
    },
    # AI analysis (Stage 4).
    "ai": {
        # "claude", or "fake" (a pretend AI for trying the app: it uses no subscription).
        "provider": "claude",
        # At most this many calls to Claude per day (small web pages are grouped into one call). R4: each other AI
        # has its own, "calls_per_day" in its group; one AI's calls never count for another.
        "max_calls_per_day": 15,
        # R4 (L2): "My AIs", in the order of use: "claude" (Claude Code, your Claude subscription), "chatgpt"
        # (Codex CLI, your ChatGPT account), "gemini" (a free key, kept in Windows' Credential Manager) and "ollama"
        # (a model on this PC). L3: one AI makes every request ("one_ai"), or each group its own
        # ("split": true, then "use": the analysis, the study help, the old exams).
        "my_ais": ["claude"],
        "split": False,
        "one_ai": "claude",
        "use": {"analysis": "claude", "study": "claude", "exam": "claude"},
        # The languages of the study products made on the AI page (G4): "en", "ar", "fr"; none: English.
        "languages": ["en"],
        # Q2, R3: Claude's model and effort for each group of requests (Settings, "Websites and AI"): the analysis
        # (and the titles, "what to do"), the study help (the products, a part's explanation or summary, the
        # exercises like the exam, a série's help) and the old exams (an old exam's analysis, a similar exam). The
        # models: "haiku", "sonnet", "opus", "fable"; the efforts: "low", "medium", "high", "xhigh", "max".
        "claude": {"model": "sonnet", "effort": "low", "study_model": "sonnet", "study_effort": "high",
                   "exam_model": "sonnet", "exam_effort": "max"},
        # R4: ChatGPT's (Codex CLI's) models and efforts for the same groups ("": Codex chooses the model of your
        # plan; the others: "gpt-6.2-sol", "gpt-6.2-astra", "gpt-6-luna"), and its calls a day.
        "chatgpt": {"model": "", "effort": "low", "study_model": "", "study_effort": "high", "exam_model": "",
                    "exam_effort": "max", "calls_per_day": 15},
        # R4b: Gemini's models and efforts (its free models: "gemini-flash-latest", "gemini-4-hydrogen",
        # "gemini-3.8-flash", "gemini-3.5-flash-lite"; the efforts "low", "medium", "high"). Its key is never here.
        "gemini": {"model": "gemini-flash-latest", "effort": "low", "study_model": "gemini-flash-latest",
                   "study_effort": "high", "exam_model": "gemini-flash-latest", "exam_effort": "high",
                   "calls_per_day": 15},
        # R4c: a model on this PC through Ollama: its models ("": the first one installed), its efforts ("none" for a
        # model that does not think; "low", "medium", "high" for one that does), its calls a day, Ollama's address.
        "ollama": {"model": "", "effort": "none", "study_model": "", "study_effort": "none", "exam_model": "",
                   "exam_effort": "none", "calls_per_day": 15, "address": "http://127.0.0.1:11434"},
        # O5: who the AI's instructions are for, written in English as the AI reads them: your school ("": none
        # named), the language of the course material, and your first language.
        "school": "HEIA-FR",
        "material_language": "French",
        "student_language": "Arabic",
        # Q6: your own lines for each kind of request, added after the app's message (Settings, "Your lines for the
        # AI"): the analysis, the study products, a part's explanation, a part's summary, the titles, "what to do";
        # O13: an old exam's analysis, a similar exam; O14: the exercises like the exam (and a série's solution).
        "own_lines": {"analysis": "", "pack": "", "explain": "", "part_summary": "", "titles": "", "todo": "",
                      "old_exam": "", "mock_exam": "", "exercises": ""},
    },
    # Practice (Stage 9b).
    "practice": {
        # At most this many questions a day in the daily reviews (you can always review more by hand).
        "reviews_per_day": 20,
    },
    # The study plan (Stage 12). Times are "HH:MM".
    "planner": {
        # Each day of the week: when you are free, the meals that stay free, and at most this many blocks.
        "days": {
            **{day: {"free": ["19:00", "22:00"], "meals": [], "max_blocks": 2}
               for day in ("mon", "tue", "wed", "thu", "fri")},
            **{day: {"free": ["10:00", "22:00"], "meals": [["12:00", "13:30"], ["18:30", "19:30"]], "max_blocks": 5}
               for day in ("sat", "sun")},
        },
        # A public holiday, or a day of a "study" vacation.
        "free_day": {"free": ["10:00", "22:00"], "meals": [["12:00", "13:30"], ["18:30", "19:30"]], "max_blocks": 5},
        "block_minutes": 50,
        "break_minutes": 10,
        # A longer break after this many blocks in a row.
        "long_break_minutes": 30,
        "blocks_before_long_break": 2,
        # A block starts at least this long after a free time begins and ends at least this long
        # before it ends: a free time is never full.
        "margin_before_minutes": 15,
        "margin_after_minutes": 30,
        # Work with no exam, test or hand-in date: done within this many days after the app found it.
        "keep_up_days": 7,
        # Public holidays: the canton (for the "holidays" library), and the days its list misses:
        # "MM-DD" (a fixed date) or "easter+N" (N days after Easter Sunday; Fête-Dieu is easter+60).
        "canton": "FR",
        "extra_holidays": ["easter+60", "08-15", "11-01", "12-08"],
        # Exam mode (Stage 12d): the revision starts this many days before an exam ("examen") or a
        # QCM / mini test ("test"); the old exams are planned in its last days.
        "revision_days": {"examen": 10, "test": 2},
        "old_exam_days": 3,
    },
    # N4 (stage 6): your dates as a "list" or on a "month", on Today's dates card and on the Deadlines & Exams page,
    # each kept until you switch back (the switch "List | Month" is on the card and on the page).
    "dates_view": {"today": "list", "deadlines": "list"},
    # N2 (stage 7), "Edit layout": a page's cards in your order, place and size: a list of [card, place, hidden] per
    # page (place: "main", "side" or "full"); empty: the original layout.
    "layouts": {"today": [], "subject": []},
    # R7 (round 2): Today's "You are behind" box folded into one line by its "Fold", kept until you open it again.
    "behind": {"folded": False},
    # V6 (Revi): the pages whose tour was seen (each comes once, the first time its page opens; its "?" shows it again).
    "tours": {"seen": []},
    # Pop-ups (Stage 10): the small cards at the bottom-right of the screen.
    "popups": {
        # At most this many non-urgent cards a day, at least this many minutes apart.
        "per_day": 3,
        "gap_minutes": 45,
        # A non-urgent card goes into the Inbox after this many minutes (an urgent one waits for you).
        "hide_after_minutes": 5,
        # A message you read is deleted from the Inbox after this many days: 0 (only when you delete
        # it), 7 or 14. The Settings window (Stage 14) will offer the choice.
        "inbox_keep_days": 0,
        # M8: the week's recap (a message of the Inbox with a quiet card): its day ("mon" … "sun", or "off")
        # and its time.
        "recap_day": "sun",
        "recap_time": "18:00",
        # K18: × on a card about work due, late work or tomorrow's exam brings it back after this many
        # minutes, the same day (0: not before the next day). Settings, Advanced.
        "remind_minutes": 60,
    },
    # Cyberlearn (Stage 17): the address of your calendar's export (Moodle's iCal, with its own key: keep it to
    # yourself; you paste it on the Settings page), and how often it is read.
    "cyberlearn": {
        "calendar_url": "",
        "calendar_hours": 6,
        # The login (17b): Cyberlearn's address, and a reminder to log in when your last login is this many days old.
        "site": "https://cyberlearn.hes-so.ch",
        "login_reminder_days": 2,
        # Q8c: seconds between two requests to your school account (1 to 60; the websites keep their own pause).
        "delay_seconds": 1,
    },
    # Marks (Stage 15).
    "marks": {
        # A subject's grade is rounded to this step: 0.1 (the tenth), 0.5 (the half point) or 0 (not rounded).
        "rounding": 0.1,
        "pass_grade": 4.0,
        # What a level counts as (the middle of its range): you can type TBA, A or NA instead of a number.
        "levels": {"TBA": 5.5, "A": 4.5, "NA": 3.5},
    },
}

# Settings that only accept some values. Any other value is replaced by the default
# (only while the app runs: your file is not changed, so you can see and fix it).
CHOICES = {
    "interface_language": ("ar", "fr", "en"),
    "translation_language": ("ar", "en", "none"),
    "theme": ("system", "light", "dark"),
}

# Settings that got a new name: {old name: new name}. Older config.json files are updated by themselves.
RENAMED = {"language": "interface_language"}

# Settings that were removed, by group. Older config.json files lose them by themselves.
REMOVED = {"ai": ("ask_before_analysis",)}   # P13: the app always asks before it sends anything

# A new setting that starts from an older one's value in an older config.json: {its path: the older one's path}.
# R3: the study help's and the old exams' models start from the one model of before.
INHERITED = {("ai", "claude", "study_model"): ("ai", "claude", "model"),
             ("ai", "claude", "exam_model"): ("ai", "claude", "model")}

# A default that changed: an older config.json that still holds the old default gets the new one, once (its
# "defaults_version" then says so; a value you choose afterwards stays). {version: ((path, old, new), ...)}.
# V2 (Revi, the user's answer of 2026-11-30): the accent became blue, like the icon.
NEW_DEFAULTS = {1: ((("look", "accent"), "orange", "blue"),)}


class ConfigError(Exception):
    """config.json exists but cannot be read (for example, a missing comma)."""


def number_in(value, default, lowest, highest=None, kind=int):
    """C3f: a setting's number as `kind`, at least `lowest` (and at most `highest`); `default`, as it is, when the
    value is not a number."""
    try:
        found = kind(value)
    except (TypeError, ValueError):
        return default
    found = max(found, lowest)
    return found if highest is None else min(found, highest)


def settings_group(settings: dict, name: str, fallback=None) -> dict:
    """C3f: a group of settings (config.json's "ai", "cyberlearn"…) when it is one, else `fallback` (itself, not a
    copy; None: an empty one)."""
    found = settings.get(name)
    return found if isinstance(found, dict) else ({} if fallback is None else fallback)


def load_config(path: Path) -> dict:
    """Read the settings. The first time, create config.json with the default values."""
    config = {}
    if path.exists():
        try:
            # "utf-8-sig" also accepts files that Notepad saved with a "BOM" mark.
            with open(path, encoding="utf-8-sig") as file:
                config = json.load(file)
        except json.JSONDecodeError as error:
            # Say where the mistake is, and do NOT overwrite the file, so you can fix it.
            raise ConfigError(f"{path.name}, line {error.lineno}: {error.msg}") from error
        except UnicodeDecodeError as error:
            # P4: saved in another encoding (UTF-16 or ANSI: Windows PowerShell 5.1 does that).
            raise ConfigError(f"{path.name}: not saved as UTF-8 text") from error
        except OSError as error:
            raise ConfigError(f"{path.name}: {error.strerror or error}") from error
        if not isinstance(config, dict):
            raise ConfigError(f"{path.name}: the file must contain {{ ... }}")

    changed = False

    # Move renamed settings to their new name.
    for old_name, new_name in RENAMED.items():
        if old_name in config:
            value = config.pop(old_name)
            config.setdefault(new_name, value)
            changed = True

    for group, names in REMOVED.items():
        settings = config.get(group)
        for name in names:
            if isinstance(settings, dict) and name in settings:
                del settings[name]
                changed = True

    for setting, older in INHERITED.items():
        group, value = _found(config, setting[:-1]), _found(config, older)
        if isinstance(group, dict) and setting[-1] not in group and isinstance(value, str) and value:
            group[setting[-1]] = value
            changed = True

    changed = _new_defaults(config) or changed

    # Add the settings that are missing (all of them, the first time), also inside groups like "websites", at every
    # depth (R3: a new one in "ai" -> "claude").
    changed = _add_missing(config, DEFAULTS) or changed

    if changed:
        save_config(path, config)

    # Check the settings that only accept some values.
    for key, allowed in CHOICES.items():
        value = str(config[key]).strip().lower()
        if value not in allowed:
            logger.warning("config.json: %r is not allowed for %s, using %r", config[key], key, DEFAULTS[key])
            value = DEFAULTS[key]
        config[key] = value

    return config


def _new_defaults(config: dict) -> bool:
    """NEW_DEFAULTS that this file has not had yet: an old default becomes the new one. Before the missing settings
    are added: a new file gets the new defaults with them, and its version."""
    had = config.get("defaults_version")
    had = had if isinstance(had, int) and not isinstance(had, bool) else 0
    latest = max(NEW_DEFAULTS)
    if had >= latest or not config:   # a new file: DEFAULTS give it all
        return False
    for version, changes in sorted(NEW_DEFAULTS.items()):
        if version <= had:
            continue
        for path, old, new in changes:
            group = _found(config, path[:-1])
            if isinstance(group, dict) and group.get(path[-1]) == old:
                group[path[-1]] = new
    config["defaults_version"] = latest
    return True


def _found(config: dict, path: tuple):
    """The value at this path of the settings, or None."""
    for key in path:
        if not isinstance(config, dict) or key not in config:
            return None
        config = config[key]
    return config


def _add_missing(settings: dict, defaults: dict) -> bool:
    """Add the settings of `defaults` that `settings` lacks, inside its groups too. True when one was added."""
    changed = False
    for key, value in defaults.items():
        if key not in settings:
            # deepcopy: a copy of the group, so changing config never changes DEFAULTS.
            settings[key] = copy.deepcopy(value)
            changed = True
        elif isinstance(value, dict) and isinstance(settings[key], dict):
            changed = _add_missing(settings[key], value) or changed
    return changed


def save_config(path: Path, config: dict) -> None:
    """Write the settings in a readable form (indented, Arabic letters kept as they are). P4: into a ".part" file
    first, then in the file's place, so a power cut never leaves half a file."""
    part = path.with_name(path.name + ".part")
    try:
        with open(part, "w", encoding="utf-8") as file:
            json.dump(config, file, ensure_ascii=False, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(part, path)
    except BaseException:
        part.unlink(missing_ok=True)   # the old file stays as it was
        raise
