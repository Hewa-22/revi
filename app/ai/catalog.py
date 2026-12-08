"""
R4 (L2, L6): the AIs the app knows (the user's addition: only the well-known good ones), and what each one is.
"My AIs" (Settings) adds them from here; config.json's "ai" group keeps each one's settings in a group of its name
(its models and efforts for the three groups of requests, as R3 gives Claude's).
"""
from dataclasses import dataclass

from app.ai import claude_cli, codex_cli, gemini_api, ollama, provider


@dataclass(frozen=True)
class KnownAi:
    name: str          # its group in config.json's "ai", and its provider's name
    label: str         # the AI's own name, shown
    tool: str          # its own program on this PC ("" when it needs none)
    models: tuple      # (the value given to it, the name shown)
    efforts: tuple     # from the least thinking to the most ("": it has none to choose)
    pictures: bool     # it reads page images (a scan Windows OCR could not read, a part's pages)
    way: str = "tool"  # "tool": its own program and your login; "key": a key you saved (R4b); "local": this PC (R4c)


KNOWN = {
    "claude": KnownAi("claude", "Claude", "Claude Code",
                      tuple((model, model.capitalize()) for model in claude_cli.MODELS), claude_cli.EFFORTS, True),
    "chatgpt": KnownAi("chatgpt", "ChatGPT", "Codex CLI", codex_cli.MODELS, claude_cli.EFFORTS, True),
    "gemini": KnownAi("gemini", "Gemini", "", gemini_api.MODELS, gemini_api.EFFORTS, True, "key"),
    # R4c: its models are the ones installed on this PC ("": the first of them); Settings lists them.
    "ollama": KnownAi("ollama", "Ollama", "Ollama", (("", ""),), ollama.EFFORTS, True, "local"),
}
GROUPS = tuple(provider.GROUPS)   # "analysis", "study", "exam"


def label_of(name: str) -> str:
    known = KNOWN.get(name)
    return known.label if known is not None else name


def model_label(name: str, model: str) -> str:
    """A model as Settings and the questions name it ("Sonnet", "GPT-6.2 Sol"); a value written by hand in config.json
    is shown as it is."""
    known = KNOWN.get(name)
    shown = dict(known.models) if known is not None else {}
    return shown.get(model, model)
