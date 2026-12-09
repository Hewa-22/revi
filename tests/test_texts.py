"""Checks for part 5n (stage 4), P44: the interface texts keep the words chosen for them: French says "vous", Arabic
says استدعاء for an AI call and المصطلحات for the glossary, no Arabic "I", the "?" texts name the buttons as they
are labelled, no text says "French" for the course's language (O5) or sends you to config.json for a setting."""
import json
import re
from pathlib import Path

FOLDER = Path(__file__).resolve().parent.parent / "app" / "i18n"
TEXTS = {language: json.loads((FOLDER / f"{language}.json").read_text(encoding="utf-8")) for language in ("en", "fr", "ar")}


def test_french_says_vous():
    tu = re.compile(r"(?<![\w'])(tu|te|t'|ton|ta|tes|toi)(?![\w'])|\b(Ajoutes-en|Clique|Reprends|Choisis|Coche)\b")
    found = [key for key, text in TEXTS["fr"].items() if tu.search(text) and key != "grade_title_hint"]
    assert found == []
    assert not [key for key, text in TEXTS["fr"].items() if re.search(r"(?i)\bune vacance\b|\bjetons?\b", text)]


def test_arabic_keeps_one_word_for_a_call_and_for_the_glossary():
    calls = [key for key, text in TEXTS["en"].items() if re.search(r"\b(AI )?calls?\b", text)]
    assert calls
    wrong = [key for key in calls if re.search(r"نداء|طلب واحد|طلباً|الطلبات|الطلب نفسه|هذا الطلب", TEXTS["ar"][key])]
    assert wrong == []
    assert not [key for key, text in TEXTS["ar"].items() if re.search("قاموس|مسرد", text)]
    assert TEXTS["ar"]["ai_part_glossary"] == "المصطلحات"


def test_arabic_words_are_not_in_the_first_person():
    for word in ("درستُ", "بدأته", "الفصول", "شريط المهام"):
        assert not [key for key, text in TEXTS["ar"].items() if word in text], word


def test_the_question_marks_name_the_buttons_as_they_are_labelled():
    for language, quote in (("en", r"“([^”]+)”"), ("fr", r"« ?([^»]+?) ?»"), ("ar", r"«([^»]+)»")):
        labels = {text.strip(" .…") for text in TEXTS[language].values()}
        # A label with a value in it ("Continue reading (page {page})") is named by its words before the value.
        starts = {re.split(r"[({]", text)[0].strip() for text in TEXTS[language].values() if "{" in text}
        wrong = []
        for key, text in TEXTS[language].items():
            if not key.startswith(("page_help_", "tour_")):   # V6: the pages' tours too
                continue
            for name in re.findall(quote, text):
                name = name.strip(" .…")
                if len(name) > 1 and name not in labels and name not in starts:
                    wrong.append(f"{key}: {name}")
        assert wrong == [], (language, wrong)


def test_no_text_says_french_for_the_courses_language_or_sends_you_to_config_json():
    named = {"language_fr", "search_google_fr", "search_youtube_fr", "explain_in_fr", "help_material_language"}
    assert not [key for key, text in TEXTS["en"].items() if "French" in text and key not in named]
    config = {key for key, text in TEXTS["en"].items() if "config.json" in text}
    assert config <= {"config_broken_text", "config_broken_none", "conn_pretend", "settings_not_saved",
                      "help_second_backup"}, config
    assert all("{block" in TEXTS[language]["focus_timer_tip"] for language in TEXTS)
