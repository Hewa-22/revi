"""Checks for R3 (stage 9): every Claude model and every effort, the user's choice, in three groups of requests (the
analysis, the study help, the old exams: max by default), a model the subscription does not include said plainly. The
real Claude is never called: a small Python script plays "claude", or the pretend AI answers."""
import json
import sys
from datetime import datetime

from PySide6.QtWidgets import QComboBox

from app import config, db, i18n, popups, study_store
from app.ai import claude_cli
from app.ai.claude_cli import THINKING_TOKENS, ClaudeCliProvider, read_output
from app.ai.fake import FakeProvider
from app.ai.provider import NotAvailable, Reply
from app.config import load_config
from app.i18n import t
from app.ui import ask_analysis, study_control
from app.ui.main_window import MainWindow
from app.ui.study_control import purpose_of_kind
from tests.test_ai import PRETEND_CLAUDE
from tests.test_ai_requests import long_lecture  # noqa: F401  (a fixture: one analyzed lecture of 3 parts)
from tests.test_analysis_control import controller
from tests.test_analysis_control import course  # noqa: F401  (a fixture: two course files, found by a scan)
from tests.test_settings_page import make_window
from tests.test_study import Answers, wait_until
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the windows are deleted after each test)

PRO_PLAN = ("Claude Fable 5.2 is not available with the Claude Pro plan. If you have updated your subscription plan "
            "recently, run /logout and /login for the plan to take effect.")


class Details:
    """Answers "no" to the questions before a study request, and keeps what they said under the question."""

    def __init__(self, monkeypatch):
        self.seen: list[str] = []
        monkeypatch.setattr(study_control, "ask_first", self)

    def __call__(self, parent, title, text, details, yes, no) -> bool:
        self.seen.append(details)
        return False


def boxes(page) -> dict[str, QComboBox]:
    return {box.objectName(): box for box in page.findChildren(QComboBox) if box.isVisibleTo(page)
            and box.objectName() in claude_cli.SETTINGS}


# ----- the provider -----

def test_each_group_has_its_model_and_its_effort(tmp_path):
    provider = ClaudeCliProvider({"model": "haiku", "effort": "medium", "study_effort": "xhigh", "exam_model": "fable"},
                                 tmp_path, command=["claude"])
    assert [(provider.model_for(purpose), provider.effort_for(purpose)) for purpose in ("analysis", "study", "exam")] \
        == [("haiku", "medium"), ("haiku", "xhigh"), ("fable", "max")]   # the study help keeps the one model of before
    assert provider.model_for("anything else") == "haiku"
    # A config.json made before R3 (one model, two efforts): every group starts from it, the old exams at max.
    before = ClaudeCliProvider({"model": "opus", "effort": "low"}, tmp_path, command=["claude"])
    assert (before.study_model, before.study_effort, before.exam_model, before.exam_effort) == \
        ("opus", "high", "opus", "max")
    defaults = config.DEFAULTS["ai"]["claude"]
    assert (defaults["exam_model"], defaults["exam_effort"]) == ("sonnet", "max")
    assert set(claude_cli.SETTINGS) == set(defaults)
    # Every effort has its thinking in the estimate, more for each one.
    assert [THINKING_TOKENS[effort] for effort in claude_cli.EFFORTS] == sorted(THINKING_TOKENS.values())
    exam, analysis = provider.estimate(35_000, 1_000, "exam"), provider.estimate(35_000, 1_000)
    assert exam.tokens - analysis.tokens == THINKING_TOKENS["max"] - THINKING_TOKENS["medium"]


def test_a_call_sends_its_groups_model_and_effort(tmp_path):
    script = tmp_path / "pretend_claude.py"
    script.write_text(PRETEND_CLAUDE, encoding="utf-8")
    provider = ClaudeCliProvider({"model": "haiku", "exam_model": "fable", "exam_effort": "max"}, tmp_path / "cwd",
                                 command=[sys.executable, str(script)])
    for purpose, model, effort in (("exam", "fable", "max"), ("study", "haiku", "high"), ("analysis", "haiku", "low")):
        provider.extract("Examen 2024", "RULES", {"type": "object"}, purpose=purpose)
        arguments = json.loads((tmp_path / "seen.json").read_text(encoding="utf-8"))["args"]
        assert arguments[arguments.index("--model") + 1] == model, purpose
        assert arguments[arguments.index("--effort") + 1] == effort, purpose


def test_a_very_high_or_max_effort_waits_twice_as_long(tmp_path):
    provider = ClaudeCliProvider({"study_effort": "xhigh"}, tmp_path, command=["claude"], timeout_seconds=600)
    waited = []

    def run(command, text, folder, stop=None, model="", timeout=None):
        waited.append((model, timeout))
        return Reply({}, 0, 0, 0.0, model)

    provider._run = run
    for purpose in ("analysis", "study", "exam"):
        provider.extract("text", "RULES", {}, purpose=purpose)
    assert waited == [("sonnet", 600), ("sonnet", 1200), ("sonnet", 1200)]


def test_a_model_the_subscription_does_not_include_has_its_own_reason():
    unknown = ("There's an issue with the selected model (claude-fable-5-2). It may not exist or you may not have "
               "access to it. Run /model to pick a different model.")
    for message, status in ((PRO_PLAN, None), (unknown, None), ("API Error", 404),
                            ("Claude Opus 4.1 is not available on your plan", None)):
        output = {"type": "result", "subtype": "success", "is_error": True, "result": message,
                  "api_error_status": status}
        try:
            read_output(json.dumps(output).encode(), b"", 1.0, "fable")
        except NotAvailable as error:
            assert error.reason == "model", message    # never "login" (the plan's words end with "/login")
        else:
            raise AssertionError(message)
    # An effort this Claude Code does not take: it says so on its error output, with no JSON.
    refused = b"error: option '--effort <level>' argument 'ultra' is invalid. Allowed choices are low, medium, high."
    try:
        read_output(b"", refused, 1.0, "sonnet")
    except NotAvailable as error:
        assert error.reason == "model"
    # The other stops keep their reasons.
    assert claude_cli.unavailable_reason("Claude Opus limit reached · resets 5pm") == "limit"
    assert claude_cli.unavailable_reason("Not logged in · Please run /login") == "login"
    assert claude_cli.unavailable_reason("API Error: Connection error.") == "offline"


# ----- config.json -----

def test_a_config_made_before_gets_each_groups_model_and_effort(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"ai": {"claude": {"model": "opus", "effort": "medium"}, "own_lines": {}}}),
                    encoding="utf-8")
    settings = load_config(path)
    assert settings["ai"]["claude"] == {"model": "opus", "effort": "medium", "study_model": "opus",
                                        "study_effort": "high", "exam_model": "opus", "exam_effort": "max"}
    # Every depth gets its missing settings (before R3 only two levels did).
    assert set(settings["ai"]["own_lines"]) == set(config.DEFAULTS["ai"]["own_lines"])
    assert json.loads(path.read_text(encoding="utf-8"))["ai"]["claude"]["exam_effort"] == "max"
    assert load_config(path) == settings


# ----- the questions -----

def test_each_kind_of_request_has_its_group():
    assert {kind: purpose_of_kind(kind) for kind in ("old_exam", "mock", "pack", "explain", "summary", "exercises",
                                                      "serie", "translate", "todo")} == {
        "old_exam": "exam", "mock": "exam", "pack": "study", "explain": "study", "summary": "study",
        "exercises": "study", "serie": "study", "translate": "analysis", "todo": "analysis"}


def test_the_question_names_the_model_and_the_effort(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    details = Details(monkeypatch)
    window = MainWindow(db.connect(":memory:"), tmp_path, provider=FakeProvider())
    MADE.append(window)
    window.analysis.provider = ClaudeCliProvider({"exam_model": "opus"}, tmp_path, command=["claude"])
    for kind in ("old_exam", "pack", "translate"):
        assert not window.study._ask("Title", "Text", 1_000, "Yes", "No", 100, 1, kind=kind)
    exam, pack, titles = details.seen
    assert "Claude Opus (effort “max”)" in exam and t("ai_effort_heavy", effort="max") in exam
    assert "Claude Sonnet (effort “high”)" in pack and "much longer" not in pack
    assert "Claude Sonnet (effort “low”)" in titles
    # A provider with nothing to choose (the pretend AI) is named alone.
    assert ask_analysis.ai_name(FakeProvider(), "exam") == FakeProvider.label
    assert ask_analysis.heavy_line(FakeProvider(), "exam") == ""


# ----- Settings -----

def test_settings_has_a_model_and_an_effort_for_each_group(qapp, tmp_path):
    window = make_window(db.connect(":memory:"), tmp_path)
    page = window.settings_page
    window.analysis.provider = provider = ClaudeCliProvider({}, tmp_path, command=["claude"])
    found = boxes(page)
    assert set(found) == set(claude_cli.SETTINGS)
    for name, box in found.items():
        expected = claude_cli.MODELS if name.endswith("model") else claude_cli.EFFORTS
        assert [box.itemData(index) for index in range(box.count())] == list(expected)
    assert {name: box.currentData() for name, box in found.items()} == config.DEFAULTS["ai"]["claude"]
    found["exam_model"].setCurrentIndex(found["exam_model"].findData("fable"))
    found["exam_effort"].setCurrentIndex(found["exam_effort"].findData("xhigh"))
    assert window.config["ai"]["claude"]["exam_model"] == "fable" and provider.exam_model == "fable"
    assert provider.exam_effort == "xhigh" and (provider.model, provider.study_model) == ("sonnet", "sonnet")
    # A value written by hand in config.json is shown as it is (not as the list's first choice).
    window.config["ai"]["claude"]["study_model"] = "claude-opus-4-1"
    page.build()
    assert boxes(page)["study_model"].currentData() == "claude-opus-4-1"
    page.defaults("web", "Websites and AI")
    assert window.config["ai"]["claude"] == config.DEFAULTS["ai"]["claude"]
    window.close()


# ----- a model or an effort that cannot be used -----

def test_the_analysis_stops_for_its_model_with_a_card_and_goes_on_once_changed(qapp, course):  # noqa: F811
    conn, etudes = course
    provider = FakeProvider()
    provider.fail_next = NotAvailable("model", PRO_PLAN)
    control = controller(conn, etudes, provider)
    asked = []
    control.paused.connect(lambda: asked.append(control.pause_info()))
    control.queue(control.waiting_rows())
    wait_until(qapp, lambda: control.thread is None)
    assert control.pauses[control.provider.name].reason == "model" and control.queued_count() == 2   # waits
    assert t("claude_group_analysis") in control.status_text()
    now = datetime.now()
    (stop,) = [found for found in popups.candidates(conn, now, ai_stop=asked[0]) if found.kind == "ai_stop"]
    (message,) = popups.save(conn, [stop], now)
    view = popups.describe(message, now.date())
    assert view.line == t("pop_ai_why_model") and [action for action, _text in view.buttons][0] == "ai_settings"
    control.model_changed()   # Settings: another model or effort
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    assert not control.is_paused() and {control.state(row) for row in control.rows()} == {"done"}


def test_choose_another_model_opens_its_settings_and_a_change_ends_the_stop(qapp, tmp_path):
    window = make_window(db.connect(":memory:"), tmp_path)
    window._popup_page("settings_ai")
    assert window.pages.currentWidget() is window.settings_page
    window.analysis.pause_for(NotAvailable("model", PRO_PLAN))
    box = boxes(window.settings_page)["model"]
    box.setCurrentIndex(box.findData("haiku"))
    assert not window.analysis.is_paused() and window.config["ai"]["claude"]["model"] == "haiku"
    window.close()


def test_a_study_request_says_why_and_the_analysis_goes_on(qapp, long_lecture, monkeypatch):  # noqa: F811
    conn, etudes, file_id = long_lecture
    Answers(monkeypatch, yes=True)
    provider = FakeProvider()
    window = MainWindow(conn, etudes, provider=provider)
    MADE.append(window)
    row, section = study_store.document(conn, file_id), study_store.sections_of(conn, file_id)[0]
    provider.fail_next = NotAvailable("model", PRO_PLAN)
    window.study.explain_again(row, section, "en")
    wait_until(qapp, lambda: not window.study.running)
    assert t("claude_group_study") in window.study.problem and not window.analysis.is_paused()


def test_the_products_wait_for_their_model(qapp, long_lecture, monkeypatch):  # noqa: F811
    conn, etudes, file_id = long_lecture
    provider = FakeProvider()
    window = MainWindow(conn, etudes, provider=provider)
    MADE.append(window)
    messages = []
    window.study.message.connect(messages.append)
    row = study_store.document(conn, file_id)
    provider.fail_next = NotAvailable("model", PRO_PLAN)
    window.study.make_products([(row, ["summary"])], ["en"])
    wait_until(qapp, lambda: not window.study.running)
    assert window.study.model_held and len(window.study.product_queue) == 1 and len(provider.calls) == 1
    assert messages and t("claude_group_study") in messages[-1]
    window.study.go_on()   # a search for files, a pause's end...: still nothing is sent
    assert len(provider.calls) == 1 and not window.study.running
    window.study.model_changed()
    wait_until(qapp, lambda: not window.study.running)
    assert not window.study.model_held and not window.study.product_queue and len(provider.calls) == 2
    assert study_store.pack_for(conn, row["sha256"], "fake").summary
