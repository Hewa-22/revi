"""
Q6 (the user's answer, stage 5): your own lines for each kind of request to the AI. They are added after the app's
message, which stays as the app makes it: the answer's form never breaks, and the app's later changes to its message
still reach you. Kept in config.json ("ai" -> "own_lines"); Settings, "Websites and AI", "Your lines for the AI".
No window here (app/ui/own_lines_dialog.py).
"""
# O13: an old exam's analysis, a similar exam; O14: the exercises like the exam (and a série's hint and solution).
KINDS = ("analysis", "pack", "explain", "part_summary", "titles", "todo", "old_exam", "mock_exam", "exercises")
MAX_CHARS = 2_000   # your lines are sent with every call of their kind: kept short


def lines_of(settings: dict | None, kind: str) -> str:
    """Your lines for this kind of request ("" for none)."""
    group = (settings or {}).get("own_lines")
    value = group.get(kind) if isinstance(group, dict) else ""
    return str(value or "").strip()[:MAX_CHARS]


def with_own_lines(instructions: str, settings: dict | None, kind: str) -> str:
    """The app's message, then your lines for its kind (the message alone when you wrote none)."""
    lines = lines_of(settings, kind)
    if not lines:
        return instructions
    return (instructions + "\n\nThe student's own wishes for this kind of request (follow them, as long as they keep"
            " the rules above and the answer's form):\n" + lines)
