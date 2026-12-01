"""Checks for R4c: a model on this PC, through Ollama. The real Ollama is never reached (tests/conftest.py refuses its
port): a pretend `post`, the tests' own small web site, and a closed local port."""
import json
from datetime import date, datetime
from types import SimpleNamespace

import pytest
import requests
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QComboBox, QPushButton

from app import analysis, popups
from app.ai import ollama
from app.ai.ollama import LocalState, OllamaProvider, state
from app.ai.provider import BadAnswer, NoAnswer, NotAvailable
from app.i18n import t
from app.ui.main_window import PAGE_SETTINGS
from tests.test_my_ais import labels, my_ais, stop_message, two_ais_window
from tests.test_study import wait_until
from tests.test_today_page import visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the windows are deleted after each test)

CLOSED = "http://127.0.0.1:9"   # nothing answers there
ANSWER = {"model": "gemma3:12b", "message": {"role": "assistant", "content": json.dumps({"title": "Cours 1",
                                                                                        "note": None})},
          "done": True, "prompt_eval_count": 900, "eval_count": 150}


class Pretend:
    def __init__(self, status=200, data=None, error=None):
        self.status, self.data, self.error = status, ANSWER if data is None else data, error
        self.sent = []

    def __call__(self, url, json=None, timeout=None):
        self.sent.append(SimpleNamespace(url=url, body=json, timeout=timeout))
        if self.error is not None:
            raise self.error
        return SimpleNamespace(status_code=self.status, json=lambda: self.data)


def test_the_request_to_ollama_on_this_pc(tmp_path):
    post = Pretend()
    provider = OllamaProvider({"study_model": "qwen3:8b", "study_effort": "high", "model": "gemma3:12b"},
                              address="http://127.0.0.1:5", post=post)
    reply = provider.extract("Cours 1", "RULES", analysis.answer_schema("en"), purpose="study")
    sent = post.sent[-1]
    assert sent.url == "http://127.0.0.1:5/api/chat" and sent.body["model"] == "qwen3:8b"
    assert sent.body["messages"] == [{"role": "system", "content": "RULES"}, {"role": "user", "content": "Cours 1"}]
    assert sent.body["stream"] is False and sent.body["think"] == "high"
    assert sent.body["options"] == {"num_ctx": ollama.CONTEXT_TOKENS, "temperature": 0}
    assert "$ref" not in json.dumps(sent.body["format"])
    assert reply.data == {"title": "Cours 1"} and (reply.tokens_in, reply.tokens_out) == (900, 150)
    provider.extract("Cours 2", "RULES", {"type": "object"})   # the analysis: no thinking asked ("none")
    assert post.sent[-1].body["model"] == "gemma3:12b" and "think" not in post.sent[-1].body
    # A laptop's model takes less text a call: more calls for a long lecture.
    assert provider.max_chars_per_call < 150_000


def test_ollama_gets_the_page_images(tmp_path):
    folder = tmp_path / "StudyAssistant-pages-1"
    folder.mkdir()
    (folder / "page-01.png").write_bytes(b"png")
    post = Pretend()
    OllamaProvider({"model": "gemma3:12b"}, address=CLOSED, post=post).extract_images("page-01.png", folder, "R", {})
    assert post.sent[-1].body["messages"][1]["images"] == ["cG5n"]


def test_no_model_chosen_takes_the_first_one_on_this_pc(course_site):
    course_site.add("/api/tags", json.dumps({"models": [{"name": "gemma3:12b"}, {"name": "qwen3:8b"}]}),
                    "application/json")
    course_site.add("POST /api/chat", json.dumps(ANSWER), "application/json")
    reply = OllamaProvider({}, address=course_site.url).extract("Cours 1", "RULES", {"type": "object"})
    assert reply.data == {"title": "Cours 1"} and json.loads(course_site.posted[-1])["model"] == "gemma3:12b"
    assert state(course_site.url) == LocalState(True, True, True, models=("gemma3:12b", "qwen3:8b"))
    course_site.add("/api/tags", json.dumps({"models": []}), "application/json")
    assert not state(course_site.url).logged_in
    with pytest.raises(NotAvailable) as raised:
        OllamaProvider({}, address=course_site.url).extract("Cours 1", "RULES", {})
    assert raised.value.reason == "model"


@pytest.mark.parametrize("status, message, reason", [
    (404, "model 'gemma3:27b' not found, try pulling it first", "model"),
    (400, "\"gemma3:12b\" does not support thinking", "model"),
    (500, "model requires more system memory (12.4 GiB) than is available (9.1 GiB)", "model"),
    (500, "llama runner process has terminated", "offline"),
])
def test_an_ollama_problem_says_its_reason(status, message, reason):
    provider = OllamaProvider({"model": "gemma3:12b"}, address=CLOSED, post=Pretend(status, {"error": message}))
    with pytest.raises(NotAvailable) as raised:
        provider.extract("Cours", "R", {})
    assert raised.value.reason == reason


def test_ollama_not_running_or_too_slow(tmp_path):
    with pytest.raises(NotAvailable) as raised:   # a real request to a port where nothing answers
        OllamaProvider({"model": "gemma3:12b"}, address=CLOSED).extract("Cours", "R", {})
    assert raised.value.reason == "not_installed"
    assert state(CLOSED) == LocalState(False)
    with pytest.raises(NoAnswer):
        OllamaProvider({"model": "gemma3:12b"}, address=CLOSED, post=Pretend(error=requests.Timeout())).extract(
            "Cours", "R", {})
    with pytest.raises(BadAnswer):
        OllamaProvider({"model": "gemma3:12b"}, address=CLOSED, post=Pretend(200, {"message": {
            "content": "Voici le résumé"}})).extract("Cours", "R", {})


def test_my_ais_with_ollama_and_its_models(qapp, tmp_path):
    states = [LocalState(False)]
    window, _made, _opened = two_ais_window(tmp_path)
    window.tools.readers["ollama"] = lambda address: states[0]
    page = window.settings_page
    links = []
    page.open_link = lambda address, *_arguments: links.append(address)
    window.show_page(PAGE_SETTINGS)
    page.add_ai("ollama")
    wait_until(qapp, lambda: "ollama" in window.tools.states and not window.tools.busy("ollama"))
    assert t("local_not_running") in labels(my_ais(window))
    visible(page, QPushButton, "tool_open_local:ollama")[0].click()
    assert links == [ollama.SITE]
    states[0] = LocalState(True, False, True)
    visible(page, QPushButton, "conn_check")[0].click()
    wait_until(qapp, lambda: t("local_no_model", command=ollama.PULL_COMMAND) in labels(my_ais(window)))
    visible(page, QPushButton, "tool_copy_pull:ollama")[0].click()
    assert QGuiApplication.clipboard().text() == ollama.PULL_COMMAND
    states[0] = LocalState(True, True, True, models=("gemma3:12b", "qwen3:8b"))
    one = visible(page, QComboBox, "one_ai")[0]
    one.setCurrentIndex(one.findData("ollama"))
    window.tools.check("ollama", force=True)
    wait_until(qapp, lambda: t("local_models", models="gemma3:12b, qwen3:8b") in labels(my_ais(window)))
    model = visible(page, QComboBox, "model")[0]   # the rows list the models of this PC
    assert [model.itemData(index) for index in range(model.count())] == ["", "gemma3:12b", "qwen3:8b"]
    assert model.itemText(0) == t("model_first_local")
    effort = visible(page, QComboBox, "effort")[0]
    assert effort.itemText(0) == t("settings_effort_none")
    window.close()


def test_ollama_that_does_not_answer_says_so_on_its_card(qapp, tmp_path):
    data = {"reason": "not_installed", "until": datetime.now().isoformat(timespec="minutes"), "exact": False,
            "files": 2, "products": 0, "since": datetime.now().isoformat(timespec="seconds"), "ai": "ollama"}
    view = popups.describe(stop_message(data), date.today())
    assert view.title == t("pop_ai_other_stop_title", ai="Ollama")
    assert view.line == t("pop_ai_local_why_not_installed")
    assert [action for action, _label in view.buttons] == ["ai_try_now", "ai_remind"]
    data["reason"] = "model"
    assert popups.describe(stop_message(data), date.today()).buttons[0][0] == "ai_settings"
