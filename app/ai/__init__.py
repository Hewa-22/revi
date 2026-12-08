"""
AI providers. get_choice(config) gives the AIs of "My AIs" (R4) as config.json's "ai" group says, and which one makes
each group of requests; "provider": "fake" is the pretend AI for everything.
Adding an AI = one module, its name in catalog.KNOWN and in make_provider(): the rest of the app does not change.
"""
import logging

from app.ai.choice import AiChoice
from app.ai.claude_cli import ClaudeCliProvider
from app.ai.codex_cli import CodexCliProvider
from app.ai.fake import FakeProvider
from app.ai.gemini_api import GeminiApiProvider
from app.ai.ollama import OllamaProvider
from app.ai.provider import Provider
from app.config import settings_group
from app.paths import CLAUDE_WORK_DIR, CODEX_WORK_DIR

logger = logging.getLogger(__name__)


def make_provider(name: str, settings: dict) -> Provider:
    """R4: the provider of one AI of "My AIs", from its group in config.json's "ai" (`settings`)."""
    group = settings.get(name) if isinstance(settings.get(name), dict) else {}
    if name == "chatgpt":
        return CodexCliProvider(group, CODEX_WORK_DIR)
    if name == "gemini":
        return GeminiApiProvider(group)
    if name == "ollama":
        return OllamaProvider(group)
    return ClaudeCliProvider(group, CLAUDE_WORK_DIR)


def get_choice(config: dict) -> AiChoice:
    """The AIs chosen in config.json. An unknown "provider" means the real AIs (they still ask you first)."""
    settings = settings_group(config, "ai")
    name = str(settings.get("provider", "claude")).strip().lower()
    if name == "fake":
        return AiChoice.only(FakeProvider())
    if name != "claude":
        logger.warning("config.json: unknown AI provider %r, using the AIs of My AIs", name)
    return AiChoice(settings, make_provider)


def get_provider(config: dict) -> Provider:
    """The provider of the analysis (the one AI before R4)."""
    return get_choice(config).for_purpose("analysis")
