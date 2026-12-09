"""Checks for R4 (several AIs, like L2 to L6): the strict answer form, ChatGPT through Codex CLI (a small Python script
plays "codex": the real ChatGPT and the real Codex CLI are never used), and which AI makes each group of requests."""
import json
import sys
from datetime import date, datetime, timedelta

import pytest
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QPushButton

from app import ai, analysis, analysis_store, db, popups, study_store
from app.ai import catalog, codex_cli, schemas
from app.ai.choice import AiChoice
from app.ai.claude_cli import ClaudeCliProvider
from app.ai.codex_cli import CodexCliProvider, find_codex, login_state
from app.ai.connection import ClaudeState
from app.ai.fake import FakeProvider
from app.ai.provider import BadAnswer, NotAvailable
from app.config import load_config
from app.i18n import t
from app.ui.analysis_control import _when
from app.ui.main_window import PAGE_SETTINGS, MainWindow
from app.ui.widgets import Card
from tests.test_planner import add_document, add_subject
from tests.test_study import wait_until
from tests.test_today_page import MADE, visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the windows are deleted after each test)

PRETEND_CODEX = r'''
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
here = Path(sys.argv[0]).parent
plan = json.loads((here / "plan.json").read_text(encoding="utf-8")) if (here / "plan.json").exists() else {}
text = sys.stdin.buffer.read().decode("utf-8") if args[-1:] == ["-"] else ""
schema = None
if "--output-schema" in args:
    schema = json.loads(Path(args[args.index("--output-schema") + 1]).read_text(encoding="utf-8"))
(here / "seen.json").write_text(json.dumps({
    "args": args, "stdin": text, "cwd": os.getcwd(), "schema": schema,
    "moved": sorted(name for name in os.environ
                    if name.upper().startswith(("OPENAI_", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN"))),
}), encoding="utf-8")
if args[:2] == ["login", "status"]:
    sys.stdout.write(plan.get("status", "Logged in using ChatGPT\n"))
    sys.exit(plan.get("status_code", 0))
print(json.dumps({"type": "thread.started", "thread_id": "t1"}))
print(json.dumps({"type": "turn.started"}))
if "error" in plan:
    print(json.dumps({"type": "turn.failed", "error": {"message": plan["error"]}}))
    sys.exit(1)
answer = plan.get("answer", {"documents": [{"source": 1, "document_type": "cours",
                                            "display_title_fr": text.strip().splitlines()[-1]}],
                              "sections": [], "deadlines": [], "grading_rules": [], "activities": []})
Path(args[args.index("-o") + 1]).write_text(answer if isinstance(answer, str) else json.dumps(answer),
                                            encoding="utf-8")
print(json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "{}"}}))
print(json.dumps({"type": "turn.completed",
                  "usage": {"input_tokens": 1200, "cached_input_tokens": 0, "output_tokens": 300}}))
'''


def pretend_codex(tmp_path, plan: dict | None = None, settings: dict | None = None) -> CodexCliProvider:
    script = tmp_path / "pretend_codex.py"
    script.write_text(PRETEND_CODEX, encoding="utf-8")
    if plan is not None:
        (tmp_path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    return CodexCliProvider(settings or {}, tmp_path / "codex_cwd", command=[sys.executable, str(script)])


def seen(tmp_path) -> dict:
    return json.loads((tmp_path / "seen.json").read_text(encoding="utf-8"))


# ----- the answer's form -----

def objects(node, found: list):
    if isinstance(node, dict):
        if isinstance(node.get("properties"), dict):
            found.append(node)
        for key, value in node.items():
            if key == "properties":
                for item in value.values():
                    objects(item, found)
            else:
                objects(value, found)
    elif isinstance(node, list):
        for item in node:
            objects(item, found)
    return found


def test_the_strict_form_asks_every_field_and_the_answer_reads_as_before():
    schema = analysis.answer_schema("en")
    strict = schemas.strict(schema)
    assert "default" not in json.dumps(strict) and strict != schema   # the app's own schema is not changed
    for node in objects(strict, []):
        assert node["additionalProperties"] is False and node["required"] == list(node["properties"])
    activity = strict["$defs"]["Activity"]["properties"]
    assert "required" in activity            # a field of that name stays a field
    assert {"type": "null"} in activity["week"]["anyOf"] and "anyOf" not in activity["title_fr"]
    # What a strict answer gives for a field it did not have to give (null) is read with the app's default.
    answer = {"documents": [{"source": 1, "document_type": "cours", "display_title_fr": "Cours 1",
                             "display_title_translated": None}],
              "sections": [], "deadlines": [], "grading_rules": [], "activities": [], "announced": None}
    read = analysis.Answer.model_validate(schemas.without_nulls(answer))
    assert read.documents[0].display_title_fr == "Cours 1" and read.announced == []


def test_an_inlined_schema_has_no_references():
    inlined = schemas.inlined(analysis.answer_schema("en"))
    assert "$ref" not in json.dumps(inlined) and "$defs" not in inlined
    assert inlined["properties"]["activities"]["items"]["properties"]["kind"]["enum"][0] == "tp"


# ----- ChatGPT through Codex CLI -----

def test_the_codex_command_runs_nothing_and_reads_nothing_else(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "a-paid-key")
    monkeypatch.setenv("CODEX_API_KEY", "another-key")
    provider = pretend_codex(tmp_path, settings={"study_model": "gpt-6.2-sol", "exam_effort": "xhigh"})
    reply = provider.extract("Cours 1", "RULES", analysis.answer_schema("en"), purpose="study")
    found = seen(tmp_path)
    arguments = found["args"]
    assert arguments[0] == "exec" and arguments[-1] == "-"
    for flag in ("--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--json"):
        assert flag in arguments
    assert arguments[arguments.index("--sandbox") + 1] == "read-only"
    settings = [arguments[index + 1] for index, value in enumerate(arguments) if value == "-c"]
    assert {"features.shell_tool=false", 'web_search="disabled"', 'model_reasoning_effort="high"'} <= set(settings)
    assert arguments[arguments.index("-m") + 1] == "gpt-6.2-sol"
    assert found["moved"] == []                      # never a paid key: your ChatGPT account
    assert found["stdin"].startswith("RULES") and found["stdin"].rstrip().endswith("Cours 1")
    assert found["cwd"] == str(tmp_path / "codex_cwd")
    assert found["schema"]["additionalProperties"] is False   # the strict form
    assert reply.data["documents"][0]["display_title_fr"] == "Cours 1"
    assert (reply.tokens_in, reply.tokens_out, reply.model) == (1200, 300, "gpt-6.2-sol")
    # The analysis: no model given (Codex chooses), its own effort.
    provider.extract("Cours 2", "RULES", {"type": "object", "properties": {}})
    arguments = seen(tmp_path)["args"]
    assert "-m" not in arguments and 'model_reasoning_effort="low"' in arguments
    assert not list((tmp_path / "codex_cwd").iterdir())       # nothing left in its folder


def test_codex_reads_the_page_images_and_nothing_else(tmp_path):
    folder = tmp_path / "StudyAssistant-pages-1"
    folder.mkdir()
    for name in ("page-02.png", "page-01.png", "notes.txt"):
        (folder / name).write_bytes(b"x")
    provider = pretend_codex(tmp_path)
    provider.extract_images("Read page-01.png and page-02.png", folder, "RULES", {"type": "object"})
    arguments = seen(tmp_path)["args"]
    images = [arguments[index + 1] for index, value in enumerate(arguments) if value == "-i"]
    assert images == [str(folder / "page-01.png"), str(folder / "page-02.png")]
    assert seen(tmp_path)["cwd"] == str(folder)


@pytest.mark.parametrize("message, reason", [
    ("You've hit your usage limit. Upgrade to Plus to continue, or try again in 2 days 3 hours 4 minutes.", "limit"),
    ("stream error: 429 Too Many Requests", "limit"),
    ("Not logged in. Please run codex login", "login"),
    ("Your access token could not be refreshed. Please log in again.", "login"),
    ("The model 'gpt-6.2-sol' is not supported when using Codex with a ChatGPT account.", "model"),
    ("Unsupported value: 'max' is not supported with this model. Supported values: low, medium, high.", "model"),
    ("error: unexpected argument '--ignore-user-config' found", "update"),
    ("stream disconnected before completion: error sending request", "offline"),
])
def test_a_codex_problem_says_its_reason(tmp_path, message, reason):
    provider = pretend_codex(tmp_path, {"error": message})
    with pytest.raises(NotAvailable) as raised:
        provider.extract("Cours", "RULES", {"type": "object"})
    assert raised.value.reason == reason
    if "2 days" in message:
        back = raised.value.until - datetime.now()
        assert timedelta(days=2, hours=3) < back <= timedelta(days=2, hours=3, minutes=4)


def test_a_codex_answer_that_is_not_json_is_a_bad_answer(tmp_path):
    with pytest.raises(BadAnswer):
        pretend_codex(tmp_path, {"answer": "Here is the summary you asked for."}).extract("Cours", "R", {})
    with pytest.raises(BadAnswer):
        pretend_codex(tmp_path, {"error": "Your input exceeds the context window of this model."}).extract(
            "Cours", "R", {})
    fenced = pretend_codex(tmp_path, {"answer": '```json\n{"title": "Cours"}\n```'}).extract("Cours", "R", {})
    assert fenced.data == {"title": "Cours"}


def test_the_reset_time_of_chatgpt_in_its_message():
    now = datetime(2026, 11, 27, 14, 0)
    assert codex_cli.back_at("try again at 7:52 PM.", now) == datetime(2026, 11, 27, 19, 52)
    assert codex_cli.back_at("try again in 45 minutes", now) == now + timedelta(minutes=45)
    assert codex_cli.back_at("Upgrade to Pro", now) is None


def test_chatgpts_login_is_read_for_free(tmp_path):
    provider = pretend_codex(tmp_path)
    state = login_state(provider.program())
    assert (state.installed, state.logged_in, state.subscription) == (True, True, True)
    assert seen(tmp_path)["args"] == ["login", "status"]
    pretend_codex(tmp_path, {"status": "Logged in using an API key - sk-proj-***ABCD\n"})
    state = login_state(provider.program())
    assert state.logged_in and not state.subscription and "ABCD" not in repr(state)
    pretend_codex(tmp_path, {"status": "Not logged in\n", "status_code": 1})
    assert not login_state(provider.program()).logged_in
    assert not login_state(None).installed


def test_codex_is_found_where_openai_or_npm_put_it(tmp_path):
    nothing = lambda name: None  # noqa: E731
    local, roaming = tmp_path / "Local", tmp_path / "Roaming"
    with pytest.raises(NotAvailable):
        find_codex(nothing, str(local), str(roaming))
    npm = roaming / "npm" / "node_modules" / "@openai" / "codex" / "vendor" / "x86_64-pc-windows-msvc" / "codex"
    npm.mkdir(parents=True)
    (npm / "codex.exe").write_bytes(b"")
    assert find_codex(nothing, str(local), str(roaming)) == [str(npm / "codex.exe")]
    installed = local / "Programs" / "OpenAI" / "Codex" / "bin"
    installed.mkdir(parents=True)
    (installed / "codex.exe").write_bytes(b"")
    assert find_codex(nothing, str(local), str(roaming)) == [str(installed / "codex.exe")]
    on_path = lambda name: r"C:\Tools\codex.exe" if name == "codex.exe" else None  # noqa: E731
    assert find_codex(on_path, str(local), str(roaming)) == [r"C:\Tools\codex.exe"]
    script = lambda name: r"C:\npm\codex.cmd" if name == "codex.cmd" else None  # noqa: E731
    assert find_codex(script, str(tmp_path / "none"), str(tmp_path / "none")) == [r"C:\npm\codex.cmd"]


# ----- which AI makes each group of requests -----

def test_one_ai_for_everything_or_each_group_its_own(tmp_path):
    settings = {"my_ais": ["claude", "chatgpt"], "split": False, "one_ai": "chatgpt",
                "use": {"analysis": "claude", "study": "chatgpt", "exam": "claude"},
                "claude": {"model": "opus"}, "chatgpt": {"study_model": "gpt-6-luna"}}
    choice = AiChoice(settings, ai.make_provider)
    assert [choice.name_for(purpose) for purpose in ("analysis", "study", "exam")] == ["chatgpt"] * 3
    settings["split"] = True
    assert [choice.name_for(purpose) for purpose in ("analysis", "study", "exam")] == ["claude", "chatgpt", "claude"]
    assert isinstance(choice.for_purpose("study"), CodexCliProvider) and choice.for_purpose("exam").model == "opus"
    assert choice.for_purpose("study") is choice.for_purpose("study")   # made once: its calls can be stopped
    # An AI taken out of your list: its groups go to the first one left.
    settings["my_ais"] = ["claude"]
    assert choice.name_for("study") == "claude" and choice.listed() == ["claude"]
    settings["my_ais"] = ["unknown", "chatgpt", "chatgpt"]
    assert choice.listed() == ["chatgpt"] and choice.name_for("exam") == "chatgpt"
    # A model changed in Settings reaches the provider made before.
    settings["chatgpt"]["study_model"] = "gpt-6.2-astra"
    choice.follow()
    assert choice.provider("chatgpt").study_model == "gpt-6.2-astra"


def test_the_pretend_ai_makes_everything():
    choice = ai.get_choice({"ai": {"provider": "fake", "my_ais": ["chatgpt"], "split": True}})
    assert isinstance(choice.for_purpose("exam"), FakeProvider) and choice.listed() == ["fake"]
    real = ai.get_choice({"ai": {"provider": "claude"}})
    assert isinstance(real.for_purpose("study"), ClaudeCliProvider) and real.listed() == ["claude"]


# ----- My AIs in Settings, and the app with two AIs -----

READY = ClaudeState(True, True, True)


def two_ais_window(tmp_path, conn=None, states: list | None = None):
    """A window whose AIs are two pretend ones that play Claude and ChatGPT (nothing is ever sent): My AIs and the
    groups as config.json says. `states`: what ChatGPT's tool says of its login, the first one now."""
    config_path = tmp_path / "config.json"
    config = load_config(config_path)
    made = {}

    def make(name, _settings):
        provider = FakeProvider()
        provider.name, provider.label = name, catalog.label_of(name)
        provider.program = lambda: ["pretend"]
        made[name] = provider
        return provider

    choice = AiChoice(config["ai"], make)
    window = MainWindow(conn or db.connect(":memory:"), tmp_path, provider=choice, config=config,
                        config_path=config_path)
    MADE.append(window)
    states = states if states is not None else [READY]
    window.connection.reader = lambda program: READY
    window.analysis.read_login = lambda: READY
    window.analysis.read_tool_login = lambda provider: states[0]
    window.tools.readers["chatgpt"] = lambda program: states[0]
    window.tools.readers["gemini"] = lambda program: READY   # R4b: never Google's real check of a key
    window.tools.readers["ollama"] = lambda address: READY   # R4c: never the real Ollama
    opened = []
    window.tools.open_terminal = lambda command: opened.append(command) or True
    window.settings_page.ask = lambda parent, title, text, yes: True
    return window, made, opened


def labels(widget) -> list[str]:
    return [found.text() for found in widget.findChildren(QLabel) if found.isVisibleTo(widget)]


def stop_message(data: dict) -> popups.Message:
    return popups.Message(1, f"ai_stop:{data['since']}", "ai_stop", True, None, data, "", None, None, None, None)


def my_ais(window):
    (box,) = visible(window.settings_page, Card, "settings:ai_connection")
    return box


def test_my_ais_adds_chatgpt_with_its_steps_and_its_own_calls(qapp, tmp_path):
    states = [ClaudeState(False)]
    window, _made, opened = two_ais_window(tmp_path, states=states)
    page = window.settings_page
    window.show_page(PAGE_SETTINGS)
    assert t("my_ais_title") in labels(my_ais(window)) and "1. Claude" in labels(my_ais(window))
    page.show_menu = lambda menu, button: menu.actions()[0].trigger()   # the menu's only AI: ChatGPT
    visible(page, QPushButton, "my_ais_add")[0].click()
    assert window.config["ai"]["my_ais"] == ["claude", "chatgpt"]
    assert json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))["ai"]["my_ais"] == ["claude", "chatgpt"]
    wait_until(qapp, lambda: "chatgpt" in window.tools.states and not window.tools.busy("chatgpt"))
    assert "2. ChatGPT" in labels(my_ais(window)) and t("tool_not_installed_chatgpt") in labels(my_ais(window))
    visible(page, QPushButton, "tool_copy:chatgpt")[0].click()
    assert QGuiApplication.clipboard().text() == codex_cli.INSTALL_COMMAND
    # Installed, not logged in: "Log in to ChatGPT…" opens PowerShell with Codex's own login.
    states[0] = ClaudeState(True, False)
    visible(page, QPushButton, "conn_check")[0].click()
    wait_until(qapp, lambda: visible(page, QPushButton, "tool_login:chatgpt"))
    visible(page, QPushButton, "tool_login:chatgpt")[0].click()
    assert opened[-1][-1].endswith("'pretend' login")
    states[0] = READY
    window.tools.check("chatgpt", force=True)
    wait_until(qapp, lambda: t("tool_logged_in", ai="ChatGPT") in labels(my_ais(window)))
    assert t("conn_ready", used=0, limit=15) in labels(my_ais(window))
    # Its own calls a day: Claude's stay as they are.
    calls = visible(page, QLineEdit, "calls_per_day:chatgpt")[0]
    calls.setText("40")
    calls.editingFinished.emit()
    assert window.analysis.max_calls_of("chatgpt") == 40 and window.analysis.max_calls_of("claude") == 15
    # The order of use, and out of the list.
    visible(page, QPushButton, "my_ai_move:chatgpt:-1")[0].click()
    assert window.config["ai"]["my_ais"] == ["chatgpt", "claude"]
    visible(page, QPushButton, "my_ai_remove:claude")[0].click()
    assert window.config["ai"]["my_ais"] == ["chatgpt"] and window.analysis.provider.name == "chatgpt"
    assert not visible(page, QPushButton, "my_ai_remove:chatgpt")   # the last one stays
    window.close()


def test_one_ai_for_everything_or_each_group_its_own_in_settings(qapp, tmp_path):
    window, made, _opened = two_ais_window(tmp_path)
    page = window.settings_page
    window.show_page(PAGE_SETTINGS)
    assert not visible(page, QComboBox, "split")          # one AI: nothing to choose
    page.add_ai("chatgpt")
    one = visible(page, QComboBox, "one_ai")[0]
    one.setCurrentIndex(one.findData("chatgpt"))
    assert [window.analysis.provider_for(group).name for group in ("analysis", "study", "exam")] == ["chatgpt"] * 3
    texts = labels(page)
    assert t("settings_group_analysis", ai="ChatGPT") in texts and t("settings_group_exam", ai="ChatGPT") in texts
    model = visible(page, QComboBox, "study_model")[0]
    assert model.itemText(0) == t("model_tool_choice", tool="Codex CLI") and model.findData("gpt-6-luna") > 0
    model.setCurrentIndex(model.findData("gpt-6-luna"))
    assert window.config["ai"]["chatgpt"]["study_model"] == "gpt-6-luna"
    # Each group its own: it starts from the AI each group uses now.
    split = visible(page, QComboBox, "split")[0]
    split.setCurrentIndex(split.findData(True))
    study = visible(page, QComboBox, "use:study")[0]
    assert window.config["ai"]["use"] == {"analysis": "chatgpt", "study": "chatgpt", "exam": "chatgpt"}
    study.setCurrentIndex(study.findData("claude"))
    assert window.study.provider.name == "claude" and window.analysis.provider.name == "chatgpt"
    assert t("settings_group_study", ai="Claude") in labels(page) and not visible(page, QComboBox, "one_ai")
    assert window.study.provider_for("old_exam").name == "chatgpt"
    assert window.study.provider_for("todo").name == "chatgpt"
    window.close()


def test_each_ai_has_its_own_calls_and_its_own_pause(qapp, tmp_path):
    conn = db.connect(":memory:")
    web = add_subject(conn, "Web")
    (tmp_path / "Web").mkdir()
    lecture = add_document(conn, web, "C1.html", "cours", [30, 20])
    (tmp_path / "Web" / "C1.html").write_text("<h1>Le Web</h1><p>HTTP et HTML.</p>", encoding="utf-8")
    window, made, _opened = two_ais_window(tmp_path, conn)
    window.config["ai"].update({"my_ais": ["claude", "chatgpt"], "split": True,
                                "use": {"analysis": "claude", "study": "chatgpt", "exam": "claude"}})
    control, study = window.analysis, window.study
    for _ in range(15):   # Claude's calls of today are used up
        analysis_store.log_call(conn, analysis.CallRecord(datetime.now().isoformat(timespec="seconds"), "claude", 1,
                                                          10, outcome="ok"))
    assert control.calls_left("claude") == 0 and control.calls_left("chatgpt") == 15
    asked = []
    control.paused.connect(lambda: asked.append(control.pause_info()))
    row = next(row for row in study_store.documents(conn, "Web") if row["id"] == lecture)
    study.provider_for("pack").fail_next = NotAvailable("limit", "try again in 2 hours",
                                                        datetime.now() + timedelta(hours=2))
    study.make_products([(row, ["summary"])], ["en"])
    wait_until(qapp, lambda: not study.running)
    # ChatGPT stopped: its product waits; Claude (the analysis) does not.
    assert len(study.product_queue) == 1 and control.is_paused("chatgpt") and not control.is_paused("claude")
    assert asked[-1]["ai"] == "chatgpt" and asked[-1]["products"] == 1
    message = stop_message(asked[-1])
    view = popups.describe(message, date.today())
    assert view.title == t("pop_ai_other_stop_title", ai="ChatGPT")
    until = datetime.fromisoformat(asked[-1]["until"])   # after 22:00, two hours later is tomorrow
    when = t("pop_ai_at" if until.date() == date.today() else "pop_ai_tomorrow_at", time=until.strftime("%H:%M"))
    assert t("pop_ai_other_back_at", ai="ChatGPT", time=when) in view.detail
    assert control.status_text() == t("ai_other_paused", ai="ChatGPT", reason=t("reason_other_limit", ai="ChatGPT"),
                                      time=_when(control.pauses["chatgpt"].until))
    # Back: made by ChatGPT, saved under its name, counted in its own calls.
    control.pauses["chatgpt"].until = datetime.now() - timedelta(seconds=1)
    control.start()
    wait_until(qapp, lambda: not study.running and not study.product_queue)
    sha = conn.execute("SELECT sha256 FROM files WHERE id = ?", (lecture,)).fetchone()[0]
    assert conn.execute("SELECT provider FROM study_packs WHERE sha256 = ?", (sha,)).fetchone()[0] == "chatgpt"
    assert control.calls_used("chatgpt") == 1 and control.calls_used("claude") == 15   # a stopped call does not count
    window.close()


def test_chatgpt_with_an_api_key_stops_and_its_card_logs_in(qapp, tmp_path):
    window, made, opened = two_ais_window(tmp_path, states=[ClaudeState(True, True, False)])
    window.config["ai"].update({"my_ais": ["claude", "chatgpt"], "one_ai": "chatgpt"})
    control = window.analysis
    assert not control.may_send()          # P14 for ChatGPT too: never a paid key
    assert control.pauses["chatgpt"].reason == "subscription" and not control.is_paused("claude")
    assert t("reason_other_subscription", ai="ChatGPT", tool="Codex CLI") in control.status_text()
    data = {"reason": "subscription", "until": datetime.now().isoformat(timespec="minutes"), "exact": False,
            "files": 1, "products": 0, "since": datetime.now().isoformat(timespec="seconds"), "ai": "chatgpt"}
    message = stop_message(data)
    view = popups.describe(message, date.today())
    assert ("tool_login", t("tool_log_in", ai="ChatGPT")) in view.buttons
    window.popups._run(message, "tool_login")
    assert opened and opened[-1][-1].endswith("'pretend' login")
    # Logged in with the ChatGPT account: it goes on by itself.
    window.tools.readers["chatgpt"] = lambda program: READY
    window.tools.check("chatgpt", force=True)
    wait_until(qapp, lambda: not control.is_paused("chatgpt"))
    window.close()
