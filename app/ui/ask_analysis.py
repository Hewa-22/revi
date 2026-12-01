"""
The questions asked BEFORE anything is sent to the AI (what to analyze is chosen on the AI page,
app/ui/ai_page.py, since G3):
  - confirm_analyze_all(): a second yes before several files are sent
  - ask_about_limit(): when a request needs more calls than are left today
  - ask_images(): the image fallback, for a scan Windows OCR could not read
"""
from collections import Counter
from pathlib import PurePosixPath


from app import analysis, i18n
from app.ai import catalog, claude_cli
from app.ai.provider import Provider
from app.analysis import FileToAnalyze
from app.i18n import t
from app.ui.text_dialog import format_number
from app.ui.widgets import question

# How each kind of file is counted in the estimate.
KIND_KEYS = {
    ".html": "what_pages", ".htm": "what_pages", ".mhtml": "what_pages", ".mht": "what_pages",
    ".pdf": "what_pdf", ".docx": "what_docx", ".pptx": "what_pptx",
}
KIND_ORDER = ("what_pages", "what_pdf", "what_docx", "what_pptx", "what_other")


def what_text(files: list[FileToAnalyze]) -> str:
    """'42 web page(s) + 9 PDF(s)'."""
    counts = Counter(KIND_KEYS.get(PurePosixPath(file.rel_path).suffix.lower(), "what_other") for file in files)
    return " + ".join(t(key, count=counts[key]) for key in KIND_ORDER if counts[key])


def ai_name(provider: Provider, purpose: str = "analysis") -> str:
    """R3: the AI as a question names it, with the model and the effort of this purpose ("Claude Sonnet (effort
    “low”)"); a provider with nothing to choose: its name alone."""
    model, effort = provider.model_for(purpose), provider.effort_for(purpose)
    if not effort:
        return provider.label
    # A value written by hand in config.json (not one of the lists) is shown as it is. One value for the whole name:
    # in Arabic two Latin values side by side were shown in the wrong order ("Sonnet Claude"). R4: no model ("") is
    # the AI's own tool's choice: its name alone.
    name = f"{provider.label} {catalog.model_label(provider.name, model)}" if model else provider.label
    return t("ai_with_model", name=name, effort=t("effort_word_" + effort) if effort in claude_cli.EFFORTS else effort)


def made_by(maker: tuple[str, str] | None) -> str:
    """R4e (L5): "Made by Claude (claude-sonnet-5-5)": which AI made a result ("": not known)."""
    if not maker or not maker[0]:
        return ""
    ai, model = catalog.label_of(maker[0]), maker[1]
    return t("made_by", ai=f"{ai} ({model})" if model and model not in (maker[0], "codex") else ai)


def again_warning(maker: tuple[str, str] | None, provider: Provider) -> str:
    """R4e (the user's words): made last time by another AI, the new version may differ ("": the same AI)."""
    if not maker or not maker[0] or maker[0] == provider.name or maker[0] == "fake":
        return ""
    return t("again_other_ai", old=catalog.label_of(maker[0]), new=provider.label)


USUAL_CHARS = 150_000   # R4f: the text of one call with the big services (Claude, ChatGPT, Gemini)


def more_calls_line(provider: Provider, calls: int, usual: int) -> str:
    """R4f (L6): an AI that takes less text a call needs more calls ("": as many as usual)."""
    if provider.max_chars_per_call >= USUAL_CHARS or calls <= usual:
        return ""
    return t("more_calls", ai=provider.label, calls=calls, usual=usual)


def free_note(provider: Provider) -> str:
    """R4f (L6, L5): what a free amount may do with your texts, said before each request to it ("": nothing)."""
    known = catalog.KNOWN.get(provider.name)
    return t("free_note_" + provider.name) if known is not None and known.way == "key" else ""


def use_lines(provider: Provider, purpose: str = "analysis", calls: int = 0, usual: int = 0) -> list[str]:
    """The lines a question adds about the AI it uses: a heavy effort, more calls, a free amount's note."""
    return [line for line in (heavy_line(provider, purpose), more_calls_line(provider, calls, usual),
                              free_note(provider)) if line]


def files_calls(files: list[FileToAnalyze], provider: Provider) -> tuple[int, int]:
    """(the calls these files need with this AI, with the text of a big service's call)."""
    mine = analysis.estimate_jobs(analysis.plan_jobs(files, provider.max_chars_per_call), provider).calls
    usual = sum(job.calls for job in analysis.plan_jobs(files, USUAL_CHARS))
    return mine, usual


def heavy_line(provider: Provider, purpose: str = "analysis") -> str:
    """R3: at a very high or max effort, the question says that it is slower and costs more ("": else)."""
    effort = provider.effort_for(purpose)
    return t("ai_effort_heavy", effort=t("effort_word_" + effort)) if effort in claude_cli.HEAVY_EFFORTS else ""


def estimate_text(files: list[FileToAnalyze], provider: Provider) -> str:
    """'42 web page(s) + 9 PDF(s) ≈ 210 000 tokens, about 6 AI call(s) with Claude Sonnet (effort “low”).'"""
    estimate = analysis.estimate_jobs(analysis.plan_jobs(files, provider.max_chars_per_call), provider)
    return t("estimate_line", what=what_text(files), tokens=format_number(estimate.tokens),
             calls=estimate.calls, provider=ai_name(provider))


BIG_COST = 50_000    # M1 (the user's choice, 2026-11-21): from this many tokens the question warns first
BIGGEST_SHOWN = 5


def total_tokens(files: list[FileToAnalyze], provider: Provider) -> int:
    return analysis.estimate_jobs(analysis.plan_jobs(files, provider.max_chars_per_call), provider).tokens


def biggest(files: list[FileToAnalyze]) -> list[FileToAnalyze]:
    return sorted(files, key=lambda file: file.chars, reverse=True)[:BIGGEST_SHOWN]


def ask_big_cost(parent, files: list[FileToAnalyze], provider: Provider, names: dict[int, str]) -> str:
    """M1: what you ticked costs much: it says so first, with the biggest files. "without" (send the rest: the
    biggest stay for later, unticked; the main answer), "all" or "cancel". P12: Enter and Esc cancel."""
    largest = biggest(files)
    lines = [t("big_cost_file", name=names.get(file.file_id, PurePosixPath(file.rel_path).name),
               tokens=format_number(provider.estimate(file.chars).tokens)) for file in largest]
    return question(parent, t("big_cost_title"),
                    t("big_cost_text", tokens=format_number(total_tokens(files, provider)), provider=provider.label),
                    i18n.lines(estimate_text(files, provider), *use_lines(provider, "analysis", *files_calls(
                        files, provider)), t("big_cost_biggest"), *lines),
                    [("without", t("big_cost_without", count=len(largest)), True), ("all", t("big_cost_all"), False),
                     ("cancel", t("cancel"), False)], safe="cancel", icon="triangle-alert")


def confirm_analyze_all(parent, files: list[FileToAnalyze], provider: Provider) -> bool:
    """A second question after "Analyze all", so one wrong click sends nothing.
    Cancel is the default button. Returns True only for a clear yes."""
    return question(parent, t("confirm_title"), t("confirm_text", count=len(files), provider=provider.label),
                    i18n.lines(estimate_text(files, provider), *use_lines(provider, "analysis", *files_calls(files,
                                                                                                         provider))),
                    [("send", t("confirm_send"), True), ("cancel", t("cancel"), False)], icon="sparkles") == "send"


def ask_resume(parent, count: int) -> bool:
    """At start: files were still in the queue when the app closed. Continue them, or cancel?
    Cancel is the default. Returns True to continue."""
    return question(parent, t("resume_title"), t("resume_text", count=count), "",
                    [("continue", t("resume_continue"), True), ("cancel", t("resume_cancel"), False)],
                    icon="play") == "continue"


def ask_images(parent, name: str, count: int, pages: int, provider: Provider) -> bool:
    """The image fallback: Windows OCR could not read this scan. Send `count` page images (of its
    `pages` pages) to the AI? Cancel is the default. Returns True only for a clear yes."""
    estimate = provider.estimate_images(count)
    details = [t("images_estimate", count=count, tokens=format_number(estimate.tokens), provider=ai_name(provider))]
    if pages > count:
        details.append(t("images_more", count=count, pages=pages))
    details += use_lines(provider)
    return question(parent, t("images_title"), t("images_text", name=name, provider=provider.label),
                    "\n".join(details), [("send", t("images_send"), True), ("cancel", t("cancel"), False)],
                    icon="scan-text") == "send"


def ask_about_limit(parent, calls: int, left: int, limit: int, other: tuple | None = None) -> str | None:
    """More calls are needed than are left today. Returns "continue", "spread", or None (cancel). P12: Enter and Esc
    cancel ("Spread" too sends today's calls). R4 (L4): `other` (an AI's name, its calls left today): "next" goes on
    with it until the next day."""
    buttons = [("spread", t("limit_spread"), True), ("continue", t("limit_continue"), False)]
    if other is not None:
        buttons.insert(0, ("next", t("limit_next", ai=other[0], left=other[1]), False))
    answer = question(parent, t("limit_title"), t("limit_text", calls=calls, left=left, limit=limit), t("limit_hint"),
                      buttons + [("cancel", t("cancel"), False)], safe="cancel", icon="clock")
    if answer in ("spread", "next"):
        return answer
    return "continue" if answer == "continue" else None