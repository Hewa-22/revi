"""Checks for the AI providers. The real Claude is never called: a small Python script plays "claude"."""
import json
import sys

import pytest

from app import ai
from app.ai.claude_cli import MOVED_AWAY, ClaudeCliProvider, claude_environment, find_claude, read_output
from app.ai.codex_cli import CodexCliProvider
from app.ai.fake import FakeProvider
from app.ai.gemini_api import GeminiApiProvider
from app.ai.ollama import OllamaProvider
from app.ai.provider import BadAnswer, NotAvailable

# A pretend "claude": it reads stdin, writes what it saw to seen.json, and prints an answer
# shaped like the real one (measured with the first real test call).
PRETEND_CLAUDE = r'''
import json, os, sys
from pathlib import Path
text = sys.stdin.buffer.read().decode("utf-8")
Path(sys.argv[0]).with_name("seen.json").write_text(json.dumps({
    "args": sys.argv[1:], "stdin": text, "cwd": os.getcwd(),
    "api_key": os.environ.get("ANTHROPIC_API_KEY"), "auth_token": os.environ.get("ANTHROPIC_AUTH_TOKEN"),
    "moved": sorted(name for name in os.environ
                    if name.upper().startswith(("ANTHROPIC_", "CLAUDE_CODE_USE_", "AWS_BEARER_TOKEN_BEDROCK"))),
}), encoding="utf-8")
answer = {"documents": [{"source": 1, "document_type": "cours", "display_title_fr": text.strip().splitlines()[-1]}],
          "sections": [], "deadlines": [], "grading_rules": [], "activities": []}
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "structured_output": answer,
                  "usage": {"input_tokens": 2, "cache_creation_input_tokens": 3902, "cache_read_input_tokens": 0,
                            "output_tokens": 943},
                  "modelUsage": {"claude-sonnet-5-5": {}}}))
'''


def test_get_provider_reads_config():
    assert isinstance(ai.get_provider({"ai": {"provider": "fake"}}), FakeProvider)
    claude = ai.get_provider({"ai": {"provider": "claude", "claude": {"model": "opus", "effort": "medium"}}})
    assert isinstance(claude, ClaudeCliProvider) and (claude.model, claude.effort) == ("opus", "medium")
    # An unknown name means Claude (which still asks first).
    assert isinstance(ai.get_provider({"ai": {"provider": "chatbot"}}), ClaudeCliProvider)
    assert isinstance(ai.get_provider({}), ClaudeCliProvider)


def test_claude_command_has_the_safe_flags(tmp_path):
    provider = ClaudeCliProvider({}, tmp_path, command=["claude"])
    command = provider.build_command("RULES", {"type": "object"})
    assert command[:2] == ["claude", "-p"]
    for flag in ("--safe-mode", "--no-session-persistence"):
        assert flag in command
    assert command[command.index("--tools") + 1] == ""  # no tools at all
    assert command[command.index("--model") + 1] == "sonnet"
    assert command[command.index("--effort") + 1] == "low"
    assert command[command.index("--output-format") + 1] == "json"
    assert json.loads(command[command.index("--json-schema") + 1]) == {"type": "object"}
    assert command[command.index("--system-prompt") + 1] == "RULES"
    assert "--bare" not in command  # it only works with an API key
    assert "--restricted" not in command and "--allowedTools" not in command


def test_claude_reads_page_images_only_in_their_folder(tmp_path, monkeypatch):
    # The image fallback (Stage 7): Claude may only READ, and only inside the folder of page images.
    script = tmp_path / "pretend_claude.py"
    script.write_text(PRETEND_CLAUDE, encoding="utf-8")
    folder = tmp_path / "StudyAssistant-pages-1"
    folder.mkdir()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret-key")

    provider = ClaudeCliProvider({}, tmp_path / "claude_cwd", command=[sys.executable, str(script)])
    provider.extract_images("Read page-01.png", folder, "RULES", {"type": "object"})

    seen = json.loads((tmp_path / "seen.json").read_text(encoding="utf-8"))
    arguments = seen["args"]
    assert arguments[arguments.index("--tools") + 1] == "Read"           # nothing but reading
    assert "--restricted" in arguments                                    # inside the working folder only
    assert arguments[arguments.index("--allowedTools") + 1] == "Read"
    assert "--safe-mode" in arguments and seen["cwd"] == str(folder)
    assert seen["api_key"] is None                                        # subscription only


def test_claude_call_uses_stdin_utf8_an_empty_folder_and_no_api_key(tmp_path, monkeypatch):
    script = tmp_path / "pretend_claude.py"
    script.write_text(PRETEND_CLAUDE, encoding="utf-8")
    work_dir = tmp_path / "claude_cwd"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret-key")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "secret-token")
    # P14: nor another server, nor a cloud's account.
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://elsewhere.example")
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")

    provider = ClaudeCliProvider({}, work_dir, command=[sys.executable, str(script)])
    reply = provider.extract("Cours n°3 : Électronique à émetteur commun", "RULES", {"type": "object"})

    seen = json.loads((tmp_path / "seen.json").read_text(encoding="utf-8"))
    assert seen["stdin"] == "Cours n°3 : Électronique à émetteur commun"  # accents arrive
    assert seen["api_key"] is None and seen["auth_token"] is None          # subscription only
    assert seen["moved"] == []
    assert seen["cwd"] == str(work_dir)
    assert reply.data["documents"][0]["display_title_fr"] == "Cours n°3 : Électronique à émetteur commun"
    assert (reply.tokens_in, reply.tokens_out, reply.model) == (3904, 943, "claude-sonnet-5-5")


def test_claude_not_installed(tmp_path):
    provider = ClaudeCliProvider({}, tmp_path, command=[str(tmp_path / "no-such-claude.exe")])
    with pytest.raises(NotAvailable) as error:
        provider.extract("text", "rules", {})
    assert error.value.reason == "not_installed"


def test_only_the_variables_that_move_claude_code_away_are_removed(monkeypatch):
    # P14: an API key or token, another server, a cloud's account: never in Claude Code's environment.
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_MODEL", "CLAUDE_CODE_USE_BEDROCK",
                 "CLAUDE_CODE_USE_VERTEX", "AWS_BEARER_TOKEN_BEDROCK"):
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("STUDY_APP_KEPT", "yes")
    environment = claude_environment()
    assert [name for name in environment if name.upper().startswith(MOVED_AWAY)] == []
    assert environment["STUDY_APP_KEPT"] == "yes"


def test_each_ai_keeps_its_wait_and_its_thinking(tmp_path):
    """C3a: the shared bases keep each AI's numbers. A very high effort waits twice as long, except for a model on
    this PC (20 minutes whatever its effort, and no thinking counted)."""
    pretend_post = object()
    ais = [ClaudeCliProvider({"effort": "high"}, tmp_path, command=["claude"]),
           CodexCliProvider({"effort": "high"}, tmp_path, command=["codex"]),
           GeminiApiProvider({"effort": "high"}, key=lambda: "", post=pretend_post),
           OllamaProvider({"effort": "high"}, post=pretend_post)]
    assert [ai.timeout_for("high") for ai in ais] == [600, 600, 600, 1200]
    assert [ai.timeout_for("max") for ai in ais] == [1200, 1200, 1200, 1200]
    assert [ai.thinking_tokens() for ai in ais] == [6_000, 6_000, 6_000, 0]
    assert [ai.model_for("exam") for ai in ais] == ["sonnet", "", "gemini-flash-latest", ""]
    assert [hasattr(ai, "program") for ai in ais] == [True, True, False, False]   # R4b: a key or an address


def test_claude_exe_only(tmp_path):
    """P14: an npm install gives claude.cmd, which runs through cmd.exe (the long instructions would be cut or
    changed): refused, said plainly, unless Claude Code's own claude.exe is in its usual place."""
    npm = {"claude": str(tmp_path / "npm" / "claude.CMD")}.get          # only the npm script is on PATH
    with pytest.raises(NotAvailable) as error:
        find_claude(npm, home=tmp_path)
    assert error.value.reason == "script" and "claude.CMD" in error.value.detail
    with pytest.raises(NotAvailable) as error:
        find_claude(lambda _name: None, home=tmp_path)
    assert error.value.reason == "not_installed"
    both = {"claude": str(tmp_path / "npm" / "claude.CMD"), "claude.exe": "C:/tools/claude.exe"}.get
    assert find_claude(both, home=tmp_path) == ["C:/tools/claude.exe"]   # the script comes first on PATH
    usual = tmp_path / ".local" / "bin" / "claude.exe"
    usual.parent.mkdir(parents=True)
    usual.write_bytes(b"")
    assert find_claude(npm, home=tmp_path) == [str(usual)]
    assert find_claude(lambda _name: None, home=tmp_path) == [str(usual)]


@pytest.mark.parametrize(
    "result, status, reason",
    [
        ("You've hit your limit · resets 5pm", None, "limit"),
        ("Claude AI usage limit reached|1767000000", None, "limit"),
        ("API Error", 429, "limit"),
        ("Not logged in · Please run /login", None, "login"),
        ("API Error: Connection error.", None, "offline"),
        ("API Error: Overloaded", 529, "offline"),
    ],
)
def test_claude_errors_that_mean_try_later(result, status, reason):
    output = {"type": "result", "subtype": "success", "is_error": True, "result": result, "api_error_status": status}
    with pytest.raises(NotAvailable) as error:
        read_output(json.dumps(output).encode(), b"", 1.0, "sonnet")
    assert error.value.reason == reason


def test_claude_bad_answers_keep_their_tokens():
    usage = {"input_tokens": 10, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 5}
    no_answer = {"type": "result", "subtype": "success", "is_error": False, "result": "{}", "usage": usage}
    with pytest.raises(BadAnswer) as error:
        read_output(json.dumps(no_answer).encode(), b"", 1.0, "sonnet")
    assert (error.value.tokens_in, error.value.tokens_out) == (10, 5)

    retries = {"type": "result", "subtype": "error_max_structured_output_retries", "is_error": True,
               "result": "could not produce valid output", "usage": usage}
    with pytest.raises(BadAnswer):
        read_output(json.dumps(retries).encode(), b"", 1.0, "sonnet")

    with pytest.raises(BadAnswer):
        read_output(b"this is not json", b"", 1.0, "sonnet")


def test_estimate_counts_calls_and_tokens():
    provider = FakeProvider(max_chars_per_call=1000)
    assert provider.estimate(0).calls == 0
    small, big = provider.estimate(350), provider.estimate(2500)
    assert small.calls == 1 and big.calls == 3
    # Each call also sends the instructions and the schema.
    assert small.tokens > 100 + provider.tokens_per_call
    assert (small + big).calls == 4
