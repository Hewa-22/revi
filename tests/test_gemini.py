"""Checks for R4b: Gemini with a free key, kept in Windows' Credential Manager. The real Credential Manager, the real
browser and Google are never reached: a store in memory, a pretend `post`, and the tests' own small web site."""
import json
import logging
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import requests
from PySide6.QtWidgets import QLineEdit, QPushButton

from app import analysis, popups
from app.ai import gemini_api, keys
from app.ai.connection import ClaudeState
from app.ai.gemini_api import GeminiApiProvider, key_state, pacific_midnight_after
from app.ai.provider import BadAnswer, NoAnswer, NotAvailable
from app.i18n import t
from app.ui.main_window import PAGE_SETTINGS
from tests.test_my_ais import READY, labels, my_ais, stop_message, two_ais_window
from tests.test_study import wait_until
from tests.test_today_page import visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the windows are deleted after each test)

KEY = "AIza-test-key-0123456789"
ANSWER = {"candidates": [{"content": {"parts": [{"text": "thinking about it", "thought": True},
                                                {"text": json.dumps({"title": "Cours 1", "note": None})}]},
                          "finishReason": "STOP"}],
          "usageMetadata": {"promptTokenCount": 1200, "candidatesTokenCount": 200, "thoughtsTokenCount": 500},
          "modelVersion": "gemini-3.8-flash-001"}


class MemoryKeys:
    def __init__(self):
        self.saved: dict[str, str] = {}

    def read(self, target):
        return self.saved.get(target, "")

    def write(self, target, secret):
        self.saved[target] = secret

    def delete(self, target):
        self.saved.pop(target, None)


@pytest.fixture
def memory_keys(monkeypatch):
    store = MemoryKeys()
    monkeypatch.setattr(keys, "STORE", store)
    return store


class Pretend:
    """Plays Google's API: keeps each request, answers with `status` and `data` (or raises `error`)."""

    def __init__(self, status=200, data=None, error=None):
        self.status, self.data, self.error = status, ANSWER if data is None else data, error
        self.sent = []

    def __call__(self, url, json=None, headers=None, timeout=None, params=None):
        self.sent.append(SimpleNamespace(url=url, body=json, headers=headers or {}, timeout=timeout, params=params))
        if self.error is not None:
            raise self.error
        return SimpleNamespace(status_code=self.status, json=lambda: self.data)


def test_a_key_lives_in_the_credential_manager_only(memory_keys):
    assert not keys.has("gemini") and keys.load("gemini") == ""
    keys.save("gemini", KEY)
    assert memory_keys.saved == {"StudyAssistant/gemini": KEY} and keys.has("gemini")
    keys.forget("gemini")
    assert memory_keys.saved == {} and not keys.has("gemini")


def test_the_gemini_request_has_the_key_in_a_header_and_the_answers_form(tmp_path):
    post = Pretend()
    provider = GeminiApiProvider({"study_model": "gemini-3.8-flash"}, key=lambda: KEY, post=post)
    reply = provider.extract("Cours 1", "RULES", analysis.answer_schema("en"), purpose="study")
    sent = post.sent[-1]
    assert sent.url == f"{gemini_api.API}/models/gemini-3.8-flash:generateContent" and KEY not in sent.url
    assert sent.headers == {"x-goog-api-key": KEY}
    assert sent.body["systemInstruction"] == {"parts": [{"text": "RULES"}]}
    assert sent.body["contents"] == [{"role": "user", "parts": [{"text": "Cours 1"}]}]
    config = sent.body["generationConfig"]
    assert config["responseMimeType"] == "application/json" and config["thinkingConfig"] == {"thinkingLevel": "HIGH"}
    shown = json.dumps(config["responseJsonSchema"])
    assert "$ref" not in shown and "$defs" not in shown and '"default"' not in shown
    # The thought parts are left out; a null field is taken out (the app's default comes back).
    assert reply.data == {"title": "Cours 1"} and (reply.tokens_in, reply.tokens_out) == (1200, 700)
    assert reply.model == "gemini-3.8-flash-001"
    provider.extract("Cours 2", "RULES", {"type": "object"})   # the analysis: its own model and effort
    assert post.sent[-1].url.endswith("/gemini-flash-latest:generateContent")
    assert post.sent[-1].body["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "LOW"}


def test_gemini_reads_the_page_images(tmp_path):
    folder = tmp_path / "StudyAssistant-pages-1"
    folder.mkdir()
    (folder / "page-01.png").write_bytes(b"png")
    (folder / "notes.txt").write_bytes(b"no")
    post = Pretend()
    GeminiApiProvider({}, key=lambda: KEY, post=post).extract_images("Read page-01.png", folder, "RULES", {})
    parts = post.sent[-1].body["contents"][0]["parts"]
    assert parts[1] == {"inlineData": {"mimeType": "image/png", "data": "cG5n"}} and len(parts) == 2


def error(status: int, message: str, extra: dict | None = None) -> dict:
    return {"error": {"code": status, "message": message, **(extra or {})}}


@pytest.mark.parametrize("status, data, reason", [
    (429, error(429, "Quota exceeded for metric: generate_content_free_tier_requests, limit: 250",
                {"status": "RESOURCE_EXHAUSTED", "details": [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                                                              "violations": [{"quotaId": "GenerateRequestsPerDayPerP"
                                                                              "rojectPerModel-FreeTier"}]}]}),
     "limit"),
    (429, error(429, "Resource has been exhausted", {"status": "RESOURCE_EXHAUSTED", "details": [
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "37s"}]}), "limit"),
    (400, error(400, "API key not valid. Please pass a valid API key.", {"status": "INVALID_ARGUMENT"}), "login"),
    (403, error(403, "Your API key was reported as leaked. Please use another API key.",
                {"status": "PERMISSION_DENIED"}), "login"),
    (404, error(404, "models/gemini-9-flash is not found for API version v1beta", {"status": "NOT_FOUND"}), "model"),
    (400, error(400, "Thinking level XHIGH is not supported for this model.", {"status": "INVALID_ARGUMENT"}),
     "model"),
    (503, error(503, "The model is overloaded. Please try again later.", {"status": "UNAVAILABLE"}), "offline"),
])
def test_a_gemini_problem_says_its_reason(status, data, reason):
    provider = GeminiApiProvider({}, key=lambda: KEY, post=Pretend(status, data))
    with pytest.raises(NotAvailable) as raised:
        provider.extract("Cours", "RULES", {})
    assert raised.value.reason == reason and KEY not in str(raised.value)
    if "PerDay" in json.dumps(data):   # the day's free calls: back at midnight, Pacific time
        assert raised.value.until == pacific_midnight_after(datetime.now())
    elif "37s" in json.dumps(data):    # a limit per minute: tried again soon (a minute at least)
        assert timedelta(seconds=50) < raised.value.until - datetime.now() <= timedelta(minutes=1)


def test_other_gemini_problems():
    with pytest.raises(BadAnswer):   # about this request: the file is "failed"
        GeminiApiProvider({}, key=lambda: KEY, post=Pretend(400, error(400, "Request contains an invalid "
                                                                            "argument."))).extract("C", "R", {})
    with pytest.raises(BadAnswer):
        GeminiApiProvider({}, key=lambda: KEY, post=Pretend(200, {"candidates": [{"content": {"parts": [
            {"text": "Here is your summary"}]}, "finishReason": "STOP"}]})).extract("C", "R", {})
    with pytest.raises(BadAnswer):
        GeminiApiProvider({}, key=lambda: KEY, post=Pretend(200, {"promptFeedback": {"blockReason": "SAFETY"}})
                          ).extract("C", "R", {})
    with pytest.raises(NotAvailable) as raised:
        GeminiApiProvider({}, key=lambda: "", post=Pretend()).extract("C", "R", {})
    assert raised.value.reason == "login"   # no key saved
    with pytest.raises(NotAvailable) as raised:
        GeminiApiProvider({}, key=lambda: KEY, post=Pretend(error=requests.ConnectionError("no network"))
                          ).extract("C", "R", {})
    assert raised.value.reason == "offline"
    with pytest.raises(NoAnswer):
        GeminiApiProvider({}, key=lambda: KEY, post=Pretend(error=requests.Timeout())).extract("C", "R", {})


def test_the_day_of_free_calls_ends_at_midnight_in_california():
    def local(year, month, day, hour):
        return datetime(year, month, day, hour, tzinfo=timezone.utc).astimezone().replace(tzinfo=None)

    assert pacific_midnight_after(datetime(2026, 11, 27, 20, tzinfo=timezone.utc)) == local(2026, 11, 28, 8)
    assert pacific_midnight_after(datetime(2026, 7, 10, 6, tzinfo=timezone.utc)) == local(2026, 7, 10, 7)
    assert pacific_midnight_after(datetime(2026, 3, 8, 9, tzinfo=timezone.utc)) == local(2026, 3, 9, 7)
    assert pacific_midnight_after(datetime(2026, 11, 1, 7, 30, tzinfo=timezone.utc)) == local(2026, 11, 2, 8)


def test_a_key_is_checked_for_free():
    get = Pretend(200, {"models": []})
    assert key_state(KEY, get=get) == ClaudeState(True, True, True)
    assert get.sent[-1].url == f"{gemini_api.API}/models" and get.sent[-1].headers == {"x-goog-api-key": KEY}
    assert not key_state(KEY, get=Pretend(400, error(400, "API key not valid."))).logged_in
    assert key_state(KEY, get=Pretend(error=requests.ConnectionError())).problem
    assert not key_state("").installed


def test_a_real_request_to_the_tests_own_site(course_site):
    course_site.add("POST /v1beta/models/gemini-flash-latest:generateContent", json.dumps(ANSWER),
                    "application/json")
    provider = GeminiApiProvider({}, key=lambda: KEY, base_url=course_site.url + "/v1beta")
    reply = provider.extract("Cours 1", "RULES", {"type": "object", "properties": {"title": {"type": "string"}}})
    assert reply.data == {"title": "Cours 1"}
    sent = json.loads(course_site.posted[-1])
    assert sent["generationConfig"]["responseJsonSchema"]["properties"]["title"] == {"type": "string"}


# ----- My AIs with Gemini -----

def test_my_ais_keeps_the_gemini_key_out_of_every_file(qapp, tmp_path, memory_keys, caplog):
    caplog.set_level(logging.INFO)
    states = [ClaudeState(False)]
    window, _made, _opened = two_ais_window(tmp_path, states=[READY])
    window.tools.readers["gemini"] = lambda program: states[0]
    page = window.settings_page
    links = []
    page.open_link = lambda address, *_arguments: links.append(address)
    window.show_page(PAGE_SETTINGS)
    page.add_ai("gemini")
    wait_until(qapp, lambda: "gemini" in window.tools.states and not window.tools.busy("gemini"))
    assert t("key_missing_gemini") in labels(my_ais(window))
    visible(page, QPushButton, "tool_open:gemini")[0].click()
    assert links == [gemini_api.KEY_PAGE]
    field = visible(page, QLineEdit, "key:gemini")[0]
    assert field.echoMode() == QLineEdit.EchoMode.Password
    field.setText(f"  {KEY} \n")
    states[0] = READY
    visible(page, QPushButton, "key_save:gemini")[0].click()
    assert memory_keys.saved == {"StudyAssistant/gemini": KEY} and field.text() == ""
    wait_until(qapp, lambda: t("key_works", ai="Gemini") in labels(my_ais(window)))
    assert t("key_saved") in labels(my_ais(window)) and not visible(page, QLineEdit, "key:gemini")
    assert KEY not in (tmp_path / "config.json").read_text(encoding="utf-8")
    assert not [record for record in caplog.records if KEY in record.getMessage()]
    # "Forget the key" asks first.
    page.ask = lambda parent, title, text, yes: False
    visible(page, QPushButton, "tool_forget:gemini")[0].click()
    assert memory_keys.saved
    page.ask = lambda parent, title, text, yes: True
    states[0] = ClaudeState(False)
    visible(page, QPushButton, "tool_forget:gemini")[0].click()
    assert memory_keys.saved == {}
    wait_until(qapp, lambda: visible(page, QLineEdit, "key:gemini"))
    window.close()


def test_gemini_without_a_key_stops_and_its_card_opens_my_ais(qapp, tmp_path, memory_keys):
    window, _made, _opened = two_ais_window(tmp_path)
    window.config["ai"].update({"my_ais": ["claude", "gemini"], "one_ai": "gemini"})
    control = window.analysis
    assert not control.may_send()
    assert control.pauses["gemini"].reason == "login" and not control.is_paused("claude")
    assert t("reason_key_login", ai="Gemini") in control.status_text()
    data = {"reason": "login", "until": datetime.now().isoformat(timespec="minutes"), "exact": False, "files": 1,
            "products": 0, "since": datetime.now().isoformat(timespec="seconds"), "ai": "gemini"}
    view = popups.describe(stop_message(data), date.today())
    assert view.line == t("pop_ai_key_why_login", ai="Gemini")
    assert ("my_ais", t("pop_ai_open_my_ais")) in view.buttons
    window.popups._run(stop_message(data), "my_ais")
    assert window.pages.currentWidget() is window.settings_page
    # A key saved: it goes on.
    keys.save("gemini", KEY)
    assert control.may_send()
    window.close()
