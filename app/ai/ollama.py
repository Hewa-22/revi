"""
R4 (L2): a model on this PC, through Ollama (the user's answer of 2026-11-27): free and private, nothing leaves the
PC, it works without the internet. You install Ollama (ollama.com) and one model; the app asks Ollama's own service
on this PC (127.0.0.1:11434), never anything else. Ollama's API (never tried here with a real model):
    POST /api/chat {"model", "messages": [system: the instructions, user: the text (and its page images)],
                    "stream": false, "format": the JSON Schema, "options": {"num_ctx", "temperature"}, "think"}
    -> {"message": {"content": the JSON answer, "thinking"}, "prompt_eval_count", "eval_count"}
    GET /api/tags -> the models installed (a free check)
A model on a laptop is weaker and slower than the big services: a call takes less text (more calls), and only a model
that reads pictures (Gemma 3, for one) gets the page images.
"""
import json
import threading
from dataclasses import dataclass, field
from pathlib import Path

from app.ai import schemas
from app.ai.connection import ClaudeState
from app.ai.provider import (GROUPS, BadAnswer, HttpProvider, NotAvailable, Reply, base64_of, json_of, page_images,
                             raise_if_stopped)

ADDRESS = "http://127.0.0.1:11434"
SITE = "https://ollama.com/download"
# The model the guide proposes: Google's Gemma 3 (12 billion parameters, about 8 GB): it reads pictures and fits a
# laptop with 16 GB of memory.
SUGGESTED = "gemma3:12b"
PULL_COMMAND = f"ollama pull {SUGGESTED}"
EFFORTS = ("none", "low", "medium", "high")   # "none": the model's own way; the others only for a model that thinks
CONTEXT_TOKENS = 32_768   # what one call may hold (Ollama's own default is much smaller)


@dataclass
class LocalState(ClaudeState):
    """Ollama on this PC: "installed" is Ollama answering, "logged_in" at least one model installed."""

    models: tuple = field(default=())


class OllamaProvider(HttpProvider):
    name = "ollama"
    label = "Ollama"
    max_chars_per_call = 40_000   # a laptop's model: about 12,000 tokens of text a call
    supports_images = True        # only a model that reads pictures uses them (said where it happens: R4f)
    tokens_per_call = 3_000
    answer_share = 0.15
    timeout_seconds = 1200        # whatever the effort: no thinking is counted for a model on this PC
    unreachable = ("not_installed", "Ollama does not answer on this PC")

    def __init__(self, settings: dict | None, address: str | None = None, post=None):
        """`settings`: the "ollama" group of config.json; `address` and `post`: only the tests change them."""
        super().__init__(post)
        self.follow(settings)
        if address:
            self.address = address.rstrip("/")
        self.pictures: dict[str, bool] = {}   # R4f: whether each model reads pictures, as Ollama said (this run)

    def reads_pictures(self, purpose: str = "analysis") -> bool:
        """R4f (L6): asked of Ollama once per model in a run ("vision" among its capabilities); unknown: no."""
        model = self.model_for(purpose) or next(iter(state(self.address).models), "")
        if not model:
            return False
        if model not in self.pictures:
            found = reads_pictures(self.address, model)
            if found is None:
                return False
            self.pictures[model] = found
        return self.pictures[model]

    def follow(self, settings: dict | None) -> None:
        settings = settings or {}
        self.address = str(settings.get("address") or ADDRESS).rstrip("/")
        for model, effort in GROUPS.values():
            setattr(self, model, str(settings.get(model) or ""))
            setattr(self, effort, str(settings.get(effort) or "none"))

    def body(self, text: str, instructions: str, schema: dict, model: str, effort: str,
             images: list[Path] = ()) -> dict:
        user = {"role": "user", "content": text}
        if images:
            user["images"] = [base64_of(path) for path in images]
        body = {"model": model, "stream": False, "format": schemas.inlined(schema),
                "messages": [{"role": "system", "content": instructions}, user],
                "options": {"num_ctx": CONTEXT_TOKENS, "temperature": 0}}
        if effort in ("low", "medium", "high"):
            body["think"] = effort
        return body

    def extract(self, text: str, instructions: str, schema: dict, stop: threading.Event | None = None,
                purpose: str = "analysis") -> Reply:
        return self._call(text, instructions, schema, [], stop, purpose)

    def extract_images(self, text: str, folder: Path, instructions: str, schema: dict,
                       stop: threading.Event | None = None, purpose: str = "analysis") -> Reply:
        return self._call(text, instructions, schema, page_images(folder), stop, purpose)

    def _call(self, text: str, instructions: str, schema: dict, images: list[Path], stop: threading.Event | None,
              purpose: str) -> Reply:
        raise_if_stopped(stop)
        model, effort = self.model_for(purpose), self.effort_for(purpose)
        if not model:   # "": the first model installed on this PC
            installed = state(self.address).models
            if not installed:
                raise NotAvailable("model", "no model is installed in Ollama")
            model = installed[0]
        status, data, seconds = self.send(f"{self.address}/api/chat", self.timeout_for(effort), stop,
                                          json=self.body(text, instructions, schema, model, effort, images))
        return read_response(status, data, seconds, model)


def read_response(status: int, data: dict, seconds: float, model: str) -> Reply:
    if status != 200:
        message = str(data.get("error") or f"HTTP {status}")[:300]
        words = message.lower()
        if status == 404 or "not found" in words or "does not support" in words or "more system memory" in words:
            raise NotAvailable("model", message)   # not installed, cannot think, or too big for this PC
        if status >= 500:
            raise NotAvailable("offline", message)
        raise BadAnswer(f"Ollama: {message}")
    tokens_in, tokens_out = int(data.get("prompt_eval_count") or 0), int(data.get("eval_count") or 0)
    message = data.get("message") if isinstance(data.get("message"), dict) else {}
    try:
        answer = json.loads(str(message.get("content") or ""))
    except ValueError:
        raise BadAnswer("Ollama's model did not answer with JSON", tokens_in, tokens_out) from None
    if not isinstance(answer, dict):
        raise BadAnswer("Ollama's model answered something unexpected", tokens_in, tokens_out)
    return Reply(schemas.without_nulls(answer), tokens_in, tokens_out, seconds, str(data.get("model") or model))


def reads_pictures(address: str, model: str, post=None) -> bool | None:
    """R4f: Ollama's `/api/show` of a model (local, free): "vision" among its capabilities. None: not known."""
    import requests

    post = post or requests.post
    try:
        response = post(f"{address.rstrip('/')}/api/show", json={"model": model}, timeout=10)
    except requests.RequestException:
        return None
    if response.status_code != 200:
        return None
    capabilities = json_of(response).get("capabilities")
    return "vision" in capabilities if isinstance(capabilities, list) else None


def state(address: str = ADDRESS, get=None, timeout: float = 10) -> LocalState:
    """A free check: is Ollama answering on this PC, and which models are installed."""
    import requests

    get = get or requests.get
    try:
        response = get(f"{address.rstrip('/')}/api/tags", timeout=timeout)
    except requests.ConnectionError:
        return LocalState(False)
    except requests.RequestException as error:
        return LocalState(True, problem=type(error).__name__)
    if response.status_code != 200:
        return LocalState(True, problem=f"HTTP {response.status_code}")
    data = json_of(response)
    models = tuple(str(model.get("name") or model.get("model") or "") for model in data.get("models") or []
                   if isinstance(model, dict) and (model.get("name") or model.get("model")))
    return LocalState(True, bool(models), True, models=models)
