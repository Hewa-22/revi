"""Checks for the interface texts."""
import re
import unicodedata

import pytest

from app import i18n

LANGUAGES = ("ar", "fr", "en")


def test_all_languages_have_the_same_keys():
    # Every text must exist in Arabic, French AND English.
    arabic_keys = i18n.load_texts("ar").keys()
    for language in LANGUAGES:
        assert i18n.load_texts(language).keys() == arabic_keys, language


def test_no_key_is_written_twice():
    # A key written twice in a file silently replaces the first text (it happened in part D1:
    # a second "done_count" broke the Activities page).
    import json

    for language in LANGUAGES:
        def check(pairs, language=language):
            keys = [key for key, _text in pairs]
            twice = sorted({key for key in keys if keys.count(key) > 1})
            assert twice == [], f"{language}: written twice: {twice}"
            return dict(pairs)

        path = i18n._FOLDER / f"{language}.json"
        json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=check)


def test_no_empty_texts():
    for language in LANGUAGES:
        for key, text in i18n.load_texts(language).items():
            assert text.strip(), f"{language}: '{key}' is empty"


def test_unknown_key_returns_the_key_itself():
    # A missing text shows its key instead of crashing the app.
    assert i18n.t("this_key_does_not_exist") == "this_key_does_not_exist"


@pytest.mark.parametrize("language, right_to_left", [("ar", True), ("fr", False), ("en", False)])
def test_only_arabic_is_right_to_left(monkeypatch, language, right_to_left):
    # monkeypatch changes a value for this test only, then puts it back.
    monkeypatch.setattr(i18n, "LANGUAGE", language)
    assert i18n.is_rtl() == right_to_left


def test_set_language(monkeypatch):
    # Setting LANGUAGE to its own value makes monkeypatch restore it after the test.
    monkeypatch.setattr(i18n, "LANGUAGE", i18n.LANGUAGE)
    i18n.set_language("AR")
    assert i18n.LANGUAGE == "ar"
    assert i18n.t("menu_quit") == "خروج"
    i18n.set_language("xx")  # unknown language -> English
    assert i18n.LANGUAGE == "en"
    assert i18n.t("menu_quit") == "Quit"


def test_inserted_values_are_isolated_only_in_arabic(monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "ar")
    assert "⁨Analyse⁩" in i18n.t("folder_label", path="Analyse")
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    assert "⁨" not in i18n.t("folder_label", path="Analyse")


def test_arabic_texts_made_of_values_read_right_to_left():
    """An Arabic text with several values and no Arabic letter of its own ("{first} – {last}") starts
    with the right-to-left mark: the values are isolated, so nothing else gave the line its direction
    and it read left to right (a week's range read backwards; found in the checks after Stage 15)."""
    wrong = []
    for key, value in i18n.load_texts("ar").items():
        outside = re.sub(r"\{\w+\}", "", value)   # a counted word ("{count|ملف}") is Arabic of its own
        if (value.count("{") >= 2 and not re.search("[\u0600-\u06ff]", outside)
                and not value.startswith(i18n.RIGHT_TO_LEFT_MARK)):
            wrong.append(key)
    assert wrong == []


def test_arabic_texts_that_start_with_a_latin_word_read_right_to_left():
    """An Arabic text whose first letter is Latin ("Claude Code غير مسجَّل الدخول") starts with the right-to-left mark:
    Qt takes a line's direction from its first letter, so it read left to right (the checks of 2026-11-21). The
    values put into a text are isolated: they do not count."""
    wrong = []
    for key, value in i18n.load_texts("ar").items():
        outside = re.sub(r"\{[^{}]*\}", "", value)
        first = next((kind for kind in map(unicodedata.bidirectional, outside) if kind in ("L", "R", "AL")), None)
        if (first == "L" and re.search("[\u0600-\u06ff]", outside)
                and not value.startswith(i18n.RIGHT_TO_LEFT_MARK)):
            wrong.append(key)
    assert wrong == []


def test_arabic_counts(monkeypatch):
    forms = i18n.counted_words()["يوم"]

    def number(value: int) -> str:
        return f"⁨{value}⁩"

    assert [i18n.counted(value, forms) for value in (1, 2)] == ["يوم واحد", "يومين"]
    assert i18n.counted(2, forms, nominative=True) == "يومان"
    assert i18n.counted(3, forms) == f"{number(3)} أيام" and i18n.counted(10, forms) == f"{number(10)} أيام"
    assert i18n.counted(11, forms) == f"{number(11)} يوماً" and i18n.counted(99, forms) == f"{number(99)} يوماً"
    assert i18n.counted(100, forms) == f"{number(100)} يوم" and i18n.counted(103, forms) == f"{number(103)} أيام"
    monkeypatch.setattr(i18n, "LANGUAGE", "ar")
    assert i18n.t("state_in_days", days=2) == "بعد يومين"
    assert i18n.t("subject_files", count=2) == "ملفان"
    # A value that is not a whole number keeps the plain form.
    assert i18n.t("subject_files", count="2") == "⁨2⁩ ملف"


def test_arabic_counted_words_use_their_forms():
    """A number before a counted word in an Arabic text uses its forms ("{days|يوم}", not "{days} يوم")."""
    words = i18n.counted_words()
    assert all(len(forms) == 6 for forms in words.values())
    first_words = {form.split()[0] for forms in words.values() for form in forms}
    plain = re.compile(r"\{\w+\}\s+(" + "|".join(sorted(map(re.escape, first_words), key=len, reverse=True))
                       + r")(?![؀-ۿ])")
    unknown, wrong = [], []
    for key, value in i18n.load_texts("ar").items():
        unknown += [word for word in re.findall(r"\{\w+\|([^{}:]+?)(?::nom)?\}", value) if word not in words]
        if plain.search(value):
            wrong.append(key)
    assert unknown == [] and wrong == []
