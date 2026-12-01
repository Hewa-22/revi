"""
R4 (L2, L3): the AIs of "My AIs" and which one makes each group of requests ("analysis", "study", "exam"): one AI for
everything ("one_ai"), or each group its own ("split" and "use"), as config.json's "ai" group says. Each AI's
provider is made once and kept, so that its running calls can be stopped. R4 (L4): while an AI is stopped, another
of the list may stand in for it until a moment (`stand_ins`, the user's answer: until the first comes back).
"""
from datetime import datetime

from app.ai.catalog import GROUPS, KNOWN
from app.ai.provider import Provider
from app.config import settings_group


class AiChoice:
    def __init__(self, settings: dict | None = None, make=None, fixed: Provider | None = None):
        """`settings`: config.json's "ai" group (Settings changes it in place). `make(name, settings)`: an AI's
        provider. `fixed`: one provider for everything (the pretend AI, and the tests)."""
        self.settings = settings if settings is not None else {}
        self.make = make
        self.fixed = fixed
        self.made: dict[str, Provider] = {}
        self.stand_ins: dict[str, tuple[str, datetime]] = {}   # R4 (L4): {the AI stopped: (the one in its place, until)}

    @classmethod
    def only(cls, provider: Provider) -> "AiChoice":
        return cls(fixed=provider)

    def listed(self) -> list[str]:
        """The AIs you added, in the order of use (L2): each known name once; Claude when the list is empty."""
        if self.fixed is not None:
            return [self.fixed.name]
        names = self.settings.get("my_ais")
        found: list[str] = []
        for name in names if isinstance(names, list) else []:
            if name in KNOWN and name not in found:
                found.append(name)
        return found or ["claude"]

    def name_for(self, purpose: str = "analysis") -> str:
        """The AI that makes this group's requests: your choice, if it is still in your list, else the first one."""
        listed = self.listed()
        if self.fixed is not None:
            return listed[0]
        if self.settings.get("split") is True:
            use = settings_group(self.settings, "use")
            name = use.get(purpose if purpose in GROUPS else "analysis")
        else:
            name = self.settings.get("one_ai")
        name = name if name in listed else listed[0]
        return self.standing_in(name) or name

    def standing_in(self, name: str) -> str:
        """R4 (L4): the AI that works in this one's place now ("": none)."""
        stand = self.stand_ins.get(name)
        if stand is not None and stand[0] in self.listed() and datetime.now() < stand[1]:
            return stand[0]
        return ""

    def for_purpose(self, purpose: str = "analysis") -> Provider:
        return self.provider(self.name_for(purpose))

    def provider(self, name: str) -> Provider:
        if self.fixed is not None:
            return self.fixed
        if name not in self.made:
            self.made[name] = self.make(name, self.settings)
        return self.made[name]

    def providers(self) -> list[Provider]:
        """Every provider made so far (the app closing stops their calls)."""
        return [self.fixed] if self.fixed is not None else list(self.made.values())

    def follow(self, settings: dict | None = None) -> None:
        """A model or an effort was changed in Settings: each provider takes its group's values again."""
        settings = self.settings if settings is None else settings
        for provider in self.providers():
            group = settings.get(provider.name)
            if isinstance(group, dict) and hasattr(provider, "follow"):
                provider.follow(group)
