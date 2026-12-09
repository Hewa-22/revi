"""
Interface texts in several languages.

Each language has a JSON file in this folder (ar.json, fr.json, en.json) with the same keys.

Use:   t("menu_quit")  ->  "خروج"
"""
import json
import re
from pathlib import Path

# Interface language: "en" = English, "fr" = French, "ar" = Arabic. main.py sets it from config.json.
LANGUAGE = "en"

# If a text is missing in the chosen language, we use English instead.
FALLBACK_LANGUAGE = "en"

# Languages written from right to left.
RTL_LANGUAGES = {"ar"}

# Invisible Unicode "isolate" marks, put around inserted values (names, numbers, paths)
# so French words and numbers do not mix up the punctuation of an Arabic sentence.
_ISOLATE_START = "\u2068"
_ISOLATE_END = "\u2069"
# An invisible letter that is read right to left: put first, it makes a whole line right to left.
# \u062d\u0631\u0641 \u063a\u064a\u0631 \u0645\u0631\u0626\u064a \u064a\u064f\u0642\u0631\u0623 \u0645\u0646 \u0627\u0644\u064a\u0645\u064a\u0646 \u0625\u0644\u0649 \u0627\u0644\u064a\u0633\u0627\u0631: \u0641\u064a \u0623\u0648\u0644 \u0627\u0644\u0633\u0637\u0631\u060c \u064a\u062c\u0639\u0644 \u0627\u0644\u0633\u0637\u0631 \u0643\u0644\u0647 \u0645\u0646 \u0627\u0644\u064a\u0645\u064a\u0646 \u0625\u0644\u0649 \u0627\u0644\u064a\u0633\u0627\u0631.
RIGHT_TO_LEFT_MARK = "\u200f"

_FOLDER = Path(__file__).parent
_loaded: dict[str, dict[str, str]] = {}

# An Arabic count (the checks of 2026-11-15, Stage 16): "{days|يوم}" is the number with the right form of
# the word for 1, 2, 3-10 and 11-99 (ar_counts.json); "{count|ملف:nom}" when the count is the subject
# ("ملفان", not "ملفين").
_COUNTED = re.compile(r"\{(\w+)\|([^{}:]+?)(:nom)?\}")


def set_language(language: str) -> None:
    """Choose the interface language ("en", "fr" or "ar"). An unknown value means English."""
    # "global" means: change the LANGUAGE variable of this file, not create a new one.
    global LANGUAGE
    language = str(language).strip().lower()
    LANGUAGE = language if "_" not in language and (_FOLDER / f"{language}.json").exists() else "en"


def load_texts(language: str) -> dict[str, str]:
    """Read all texts of one language (the file is read only once)."""
    if language not in _loaded:
        path = _FOLDER / f"{language}.json"
        with open(path, encoding="utf-8") as file:
            _loaded[language] = json.load(file)
    return _loaded[language]


def t(key: str, **values) -> str:
    """Return the text for `key`, filling in the {placeholders}.

    Example:   t("folder_label", path="C:/Etudes")
    """
    text = load_texts(LANGUAGE).get(key)
    if text is None:
        # Not found: try French, and if it is still missing, show the key itself.
        text = load_texts(FALLBACK_LANGUAGE).get(key, key)
    if "|" in text:
        text = _count_words(text, values)
    if is_rtl():
        values = {name: f"{_ISOLATE_START}{value}{_ISOLATE_END}" for name, value in values.items()}
    return text.format(**values)


def counted_words() -> dict[str, list[str]]:
    """The forms of the Arabic counted words (ar_counts.json): word -> its 6 forms."""
    if "ar_counts" not in _loaded:
        with open(_FOLDER / "ar_counts.json", encoding="utf-8") as file:
            _loaded["ar_counts"] = {word: forms for word, forms in json.load(file).items()
                                    if not word.startswith("_")}
    return _loaded["ar_counts"]


def counted(number: int, forms: list[str], nominative: bool = False) -> str:
    """Arabic counting: 1 "ملف واحد", 2 "ملفان" (a subject) or "ملفين", 3-10 "3 ملفات",
    11-99 "11 ملفاً", and 0, 100, 101… "100 ملف"."""
    one, two, two_other, few, many, other = forms
    if number == 1:
        return one
    if number == 2:
        return two if nominative else two_other
    rest = number % 100
    word = few if 3 <= rest <= 10 else (many if 11 <= rest <= 99 else other)
    return f"{_ISOLATE_START}{number}{_ISOLATE_END} {word}"


def _count_words(text: str, values: dict) -> str:
    """Replace each "{name|word}" with the counted word. A value that is not a whole number (or a
    word without forms) keeps the plain "{name} word"."""
    def replace(match) -> str:
        name, word, nominative = match.groups()
        number, forms = values.get(name), counted_words().get(word)
        if forms is None or isinstance(number, bool) or not isinstance(number, int):
            return "{" + name + "} " + word
        return counted(number, forms, bool(nominative)).replace("{", "{{").replace("}", "}}")
    return _COUNTED.sub(replace, text)


def facts(*parts: str) -> str:
    """One line of facts: "Cours · 8 section(s) · 4 h 25 min". In Arabic each part keeps its own
    direction (French words too), and the line reads from right to left even when it starts with
    a French word: a line takes its direction from its first letter, so "Cours · 8 قسم" was mixed up."""
    parts = [part for part in parts if part]
    if not is_rtl():
        return " · ".join(parts)
    return RIGHT_TO_LEFT_MARK + " · ".join(f"{_ISOLATE_START}{part}{_ISOLATE_END}" for part in parts)


def duration(minutes: int) -> str:
    """C3f: a time of study: 265 -> '4 h 25 min', 60 -> '1 h', 45 -> '45 min'."""
    if minutes < 60:
        return t("time_minutes", minutes=minutes)
    if minutes % 60 == 0:
        return t("time_hours_only", hours=minutes // 60)
    return t("time_hours", hours=minutes // 60, minutes=minutes % 60)


def lines(*texts: str) -> str:
    """Several lines in one label. In Arabic the label reads right to left even when its first
    line is French or English (the first line decides the direction of the whole label)."""
    texts = [text for text in texts if text]
    if not is_rtl():
        return "\n".join(texts)
    return RIGHT_TO_LEFT_MARK + "\n".join(f"{_ISOLATE_START}{text}{_ISOLATE_END}" for text in texts)


def is_rtl() -> bool:
    """True if the interface language is written right-to-left."""
    return LANGUAGE in RTL_LANGUAGES
