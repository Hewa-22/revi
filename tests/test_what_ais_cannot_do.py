"""Checks for R4f (L6): what an AI cannot do, said before (each AI's card in My AIs) and while using it (one plain line
where it happens: the pictures not read, more calls, a free amount's note). Pretend AIs only: nothing is ever sent."""
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QLabel

from app import analysis, db
from app.ai import ollama
from app.ai.claude_cli import ClaudeCliProvider
from app.ai.gemini_api import GeminiApiProvider
from app.ai.ollama import OllamaProvider
from app.i18n import t
from app.ui import analysis_control
from app.ui.analysis_control import AnalysisController
from app.ui.ask_analysis import files_calls, use_lines
from app.ui.main_window import PAGE_SETTINGS
from tests.test_my_ais import my_ais, two_ais_window
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the windows are deleted after each test)


def a_file(chars: int, file_id: int = 1) -> analysis.FileToAnalyze:
    return analysis.FileToAnalyze(file_id, "Web/C1.html", "a" * 64, "Web", chars)


def test_each_question_says_what_its_ai_cannot_do(tmp_path):
    claude = ClaudeCliProvider({}, tmp_path, command=["claude"])
    assert use_lines(claude) == []                       # nothing to say: the questions of before stay the same
    gemini = GeminiApiProvider({}, key=lambda: "k")
    assert use_lines(gemini) == [t("free_note_gemini")]
    local = OllamaProvider({"model": "gemma3:12b"}, address="http://127.0.0.1:9")
    files = [a_file(300_000)]
    mine, usual = files_calls(files, local)
    assert mine > usual == 2
    assert t("more_calls", ai="Ollama", calls=mine, usual=usual) in use_lines(local, "analysis", mine, usual)
    assert files_calls(files, claude) == (2, 2)


def test_ollama_says_which_models_read_pictures():
    def show(capabilities):
        return lambda url, json=None, timeout=None: SimpleNamespace(status_code=200,
                                                                    json=lambda: {"capabilities": capabilities})

    assert ollama.reads_pictures("http://127.0.0.1:9", "gemma3:12b", show(["completion", "vision"])) is True
    assert ollama.reads_pictures("http://127.0.0.1:9", "qwen3:8b", show(["completion", "thinking"])) is False
    assert ollama.reads_pictures("http://127.0.0.1:9", "qwen3:8b") is None   # nothing answers: not known
    provider = OllamaProvider({"model": "qwen3:8b"}, address="http://127.0.0.1:9")
    provider.pictures["qwen3:8b"] = False   # what Ollama said earlier in this run
    assert not provider.reads_pictures("analysis")


def test_a_scan_is_not_sent_to_a_model_that_cannot_read_pictures(qapp, monkeypatch):
    provider = OllamaProvider({"model": "qwen3:8b"}, address="http://127.0.0.1:9")
    provider.pictures["qwen3:8b"] = False
    control = AnalysisController(db.connect(":memory:"), Path("."), {"max_calls_per_day": 15}, "en", provider)
    said = []
    monkeypatch.setattr(analysis_control, "question", lambda parent, title, text, *rest, **values: said.append(text))
    control.ask_images({"id": 1})
    assert said == [t("images_model_cannot", model="qwen3:8b")]


def test_my_ais_says_what_each_ai_can_do(qapp, tmp_path):
    window, _made, _opened = two_ais_window(tmp_path)
    window.show_page(PAGE_SETTINGS)
    for name in ("chatgpt", "gemini", "ollama"):
        window.settings_page.add_ai(name)
    shown = [label.text() for label in my_ais(window).findChildren(QLabel) if label.isVisibleTo(my_ais(window))]
    for name in ("claude", "chatgpt", "gemini", "ollama"):
        assert t("my_ai_facts_" + name) in shown, name
    window.close()
