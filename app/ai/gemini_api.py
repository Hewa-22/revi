"""
R4 (L2): Gemini with a free key from Google AI Studio (the user's answer of 2026-11-27): Google's API, one HTTPS
request a call. The key goes in a header (never in an address, so never in a log line) and is kept in Windows'
Credential Manager (app/ai/keys.py). Google's pages, read on 2026-11-27 (never tried here with a real call):
    POST https://generativelanguage.googleapis.com/v1beta/models/<model>:generateContent
      systemInstruction: the app's instructions; contents: the text, and the page images (inlineData)
      generationConfig: responseMimeType "application/json", responseJsonSchema (the schema without references or
      defaults), thinkingConfig.thinkingLevel LOW, MEDIUM or HIGH
    The answer: candidates[0].content.parts[].text (the parts that are not thoughts); usageMetadata's counts.
  - The free models (2026-11): Gemini 4 Hydrogen, Gemini 3.8 Flash, 3.6 Flash, 3.5 Flash-Lite; "gemini-flash-latest"
    is Google's newest Flash. On the free amount Google may use what it receives to improve its products.
  - The day's free calls come back at midnight, Pacific time; a limit per minute says when to try again.
  - A key is checked for free by listing the models (no call).
"""
import json
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.ai import keys, schemas
from app.ai.claude_cli import HEAVY_EFFORTS, THINKING_TOKENS
from app.ai.connection import ClaudeState
from app.ai.provider import BadAnswer, HttpProvider, NotAvailable, Reply, base64_of, page_images, raise_if_stopped

API = "https://generativelanguage.googleapis.com/v1beta"
KEY_PAGE = "https://aistudio.google.com/apikey"
# Shown after the AI's name ("Gemini 3.8 Flash"); "latest" is Google's own word for its newest Flash.
MODELS = (("gemini-flash-latest", "Flash latest"), ("gemini-4-hydrogen", "4 Hydrogen"), ("gemini-3.8-flash", "3.8 Flash"),
          ("gemini-3.5-flash-lite", "3.5 Flash-Lite"))
EFFORTS = ("low", "medium", "high")
DEFAULTS = {"model": "gemini-flash-latest", "effort": "low", "study_model": "gemini-flash-latest",
            "study_effort": "high", "exam_model": "gemini-flash-latest", "exam_effort": "high"}


class GeminiApiProvider(HttpProvider):
    name = "gemini"
    label = "Gemini"
    max_chars_per_call = 150_000
    supports_images = True
    tokens_per_call = 3_000
    answer_share = 0.10
    thinking = THINKING_TOKENS
    heavy_efforts = HEAVY_EFFORTS

    def __init__(self, settings: dict | None, key=None, base_url: str = API, post=None):
        """`settings`: the "gemini" group of config.json. `key()`: the key (Windows' Credential Manager by default);
        `base_url` and `post`: only the tests change them."""
        super().__init__(post)
        self.key = key or (lambda: keys.load("gemini"))
        self.base_url = base_url.rstrip("/")
        self.follow(settings)

    def follow(self, settings: dict | None) -> None:
        settings = settings or {}
        for name, default in DEFAULTS.items():
            setattr(self, name, str(settings.get(name) or default))

    def body(self, text: str, instructions: str, schema: dict, effort: str, images: list[Path] = ()) -> dict:
        parts = [{"text": text}]
        for image in images:
            parts.append({"inlineData": {"mimeType": "image/png" if image.suffix.lower() == ".png" else "image/jpeg",
                                         "data": base64_of(image)}})
        config = {"responseMimeType": "application/json", "responseJsonSchema": answer_schema(schema)}
        if effort in EFFORTS:
            config["thinkingConfig"] = {"thinkingLevel": effort.upper()}
        return {"systemInstruction": {"parts": [{"text": instructions}]},
                "contents": [{"role": "user", "parts": parts}], "generationConfig": config}

    def extract(self, text: str, instructions: str, schema: dict, stop: threading.Event | None = None,
                purpose: str = "analysis") -> Reply:
        return self._call(text, instructions, schema, [], stop, purpose)

    def extract_images(self, text: str, folder: Path, instructions: str, schema: dict,
                       stop: threading.Event | None = None, purpose: str = "analysis") -> Reply:
        return self._call(text, instructions, schema, page_images(folder), stop, purpose)

    def _call(self, text: str, instructions: str, schema: dict, images: list[Path], stop: threading.Event | None,
              purpose: str) -> Reply:
        raise_if_stopped(stop)
        key = self.key()
        if not key:
            raise NotAvailable("login", "no Gemini key is saved")
        model, effort = self.model_for(purpose), self.effort_for(purpose)
        status, data, seconds = self.send(f"{self.base_url}/models/{model}:generateContent", self.timeout_for(effort),
                                          stop, json=self.body(text, instructions, schema, effort, images),
                                          headers={"x-goog-api-key": key})
        return read_response(status, data, seconds, model)


def answer_schema(schema: dict) -> dict:
    """The app's schema as Gemini takes it: no references, no defaults."""
    found = schemas.inlined(schema)

    def clean(node):
        if isinstance(node, dict):
            return {key: clean(value) for key, value in node.items() if key != "default"}
        if isinstance(node, list):
            return [clean(item) for item in node]
        return node

    return clean(found)


def read_response(status: int, data: dict, seconds: float, model: str) -> Reply:
    """A call's answer, or why it failed (Google's own words are kept short: they never hold the key)."""
    if status != 200:
        raise problem_of(status, data, datetime.now())
    usage = data.get("usageMetadata") if isinstance(data.get("usageMetadata"), dict) else {}
    tokens_in = int(usage.get("promptTokenCount") or 0)
    tokens_out = int(usage.get("candidatesTokenCount") or 0) + int(usage.get("thoughtsTokenCount") or 0)
    candidates = data.get("candidates") if isinstance(data.get("candidates"), list) else []
    if not candidates:
        blocked = (data.get("promptFeedback") or {}).get("blockReason") if isinstance(data.get("promptFeedback"),
                                                                                        dict) else None
        raise BadAnswer(f"Gemini gave no answer ({blocked or 'empty'})", tokens_in, tokens_out)
    candidate = candidates[0] if isinstance(candidates[0], dict) else {}
    parts = (candidate.get("content") or {}).get("parts") or []
    text = "".join(str(part.get("text") or "") for part in parts if isinstance(part, dict) and not part.get("thought"))
    try:
        answer = json.loads(text)
    except ValueError:
        reason = candidate.get("finishReason") or "no JSON"
        raise BadAnswer(f"Gemini did not answer with JSON ({reason})", tokens_in, tokens_out) from None
    if not isinstance(answer, dict):
        raise BadAnswer("Gemini answered something unexpected", tokens_in, tokens_out)
    return Reply(schemas.without_nulls(answer), tokens_in, tokens_out, seconds, str(data.get("modelVersion") or model))


def problem_of(status: int, data: dict, now: datetime) -> Exception:
    """An error of Google's API as the app's reasons: "limit" (with when it comes back), "login" (the key), "model",
    "offline"; anything else is about this request."""
    error = data.get("error") if isinstance(data.get("error"), dict) else {}
    message = str(error.get("message") or "")[:300]
    words = json.dumps(error).lower()
    if status == 429 or "resource_exhausted" in words:
        # The day's free calls ("...PerDay..." in Google's quota name, "daily" in its words), else a limit per minute.
        daily = "perday" in words.replace(" ", "").replace("_", "") or "daily" in words
        until = pacific_midnight_after(now) if daily else now + max(timedelta(minutes=1), retry_delay(error))
        return NotAvailable("limit", message or "Gemini's limit", until)
    if status in (401, 403) or (status == 400 and "api key" in words) or "permission_denied" in words:
        return NotAvailable("login", message or f"HTTP {status}")
    if status == 404 or (status == 400 and ("model" in words or "thinking" in words)):
        return NotAvailable("model", message or f"HTTP {status}")
    if status in (408, 500, 502, 503, 504):
        return NotAvailable("offline", message or f"HTTP {status}")
    return BadAnswer(f"Gemini: HTTP {status} {message}".strip())


def retry_delay(error: dict) -> timedelta:
    """Google's RetryInfo ("37s"), else a minute."""
    for detail in error.get("details") or []:
        if isinstance(detail, dict) and isinstance(detail.get("retryDelay"), str):
            found = re.fullmatch(r"(\d+(?:\.\d+)?)s", detail["retryDelay"].strip())
            if found:
                return timedelta(seconds=float(found.group(1)))
    return timedelta(minutes=1)


def pacific_midnight_after(now: datetime) -> datetime:
    """The next midnight in California (the free calls of a day come back then), as a time of this PC. Pacific time
    is UTC-8, and UTC-7 from the second Sunday of March to the first Sunday of November (2 a.m.)."""
    utc = now.astimezone(timezone.utc) if now.tzinfo else now.astimezone().astimezone(timezone.utc)
    for days in range(0, 3):
        day = (utc - timedelta(hours=8)).date() + timedelta(days=days)
        midnight = datetime(day.year, day.month, day.day, tzinfo=timezone.utc) + timedelta(hours=_offset(day))
        if midnight > utc:
            return midnight.astimezone().replace(tzinfo=None)
    return now + timedelta(days=1)


def _offset(day) -> int:
    """Hours from Pacific time to UTC at the start of that day: 7 in summer time, else 8."""
    march = datetime(day.year, 3, 8)
    start = march + timedelta(days=(6 - march.weekday()) % 7)      # the second Sunday of March
    november = datetime(day.year, 11, 1)
    end = november + timedelta(days=(6 - november.weekday()) % 7)  # the first Sunday of November
    return 7 if start.date() < day <= end.date() else 8


def key_state(key: str, get=None) -> ClaudeState:
    """A free check of the key (Google lists the models; no call): "installed" is a key saved, "logged_in" Google
    accepting it. The key and Google's words are never kept."""
    import requests

    if not key:
        return ClaudeState(False)
    get = get or requests.get
    try:
        response = get(f"{API.rstrip('/')}/models", params={"pageSize": 1}, headers={"x-goog-api-key": key},
                       timeout=30)
    except requests.RequestException as error:
        return ClaudeState(True, problem=type(error).__name__)
    if response.status_code == 200:
        return ClaudeState(True, True, True)
    if response.status_code in (400, 401, 403):
        return ClaudeState(True, False)
    return ClaudeState(True, problem=f"HTTP {response.status_code}")
