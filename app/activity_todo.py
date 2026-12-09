"""
K4, "what to do" for the activities there are (the sixth round): one short sentence per activity, in
the translation language, from its title, its dates and the start of its own sheet, in one small AI
call per subject, after the usual question ("Write them with AI" on the Activities page). The next
analyses give the line by themselves (analysis.Activity.todo). No window here: the calls go
through app/ui/study_control.py like a study request, and count in the daily limit.
"""
import sqlite3

from pydantic import BaseModel, Field

from app.analysis import TRANSLATION_NAMES, Studies

SHEET_CHARS = 2500     # at most this much of each activity's own sheet is sent
TOKENS_PER_TODO = 45   # the answer: a short sentence and its number


class Todo(BaseModel):
    number: int
    todo: str = Field(description="What the student must do or hand in, in one short sentence")


class Answer(BaseModel):
    activities: list[Todo]


def schema() -> dict:
    return Answer.model_json_schema()


def instructions(language: str, studies: Studies = Studies()) -> str:
    course = f"{studies.material} engineering course" if studies.heia else f"{studies.material} course"
    written = TRANSLATION_NAMES.get(language, studies.material)
    return (f"For each numbered activity of a {course} (a TP, a série of exercises, a project, a quiz),"
            f" write in {written} ONE short sentence (at most 20 words) that says"
            " what the student must do or hand in, from its title, its dates and the start of its sheet when it is"
            " given. Use only what is given; never invent a date or a grade. Give every number once.")


def missing(items: list) -> list:
    """The activities still to do that have no line yet (the done ones are not asked about)."""
    return [item for item in items if not item.todo and not item.done]


def request_text(subject: str, items: list, sheets: dict[str, str]) -> str:
    """One subject's activities, numbered, with their dates and the start of their sheet."""
    lines = [f"Subject: {subject}"]
    for number, item in enumerate(items, start=1):
        dates = ", ".join(item.dates) or "no date"
        hand_ins = ", ".join(f"{each.due_date} {each.due_time}".strip() for each in item.hand_ins)
        lines.append(f"{number}. {item.kind}: {item.title} | dates: {dates}"
                     + (f" | to hand in: {hand_ins}" if hand_ins else ""))
        sheet = " ".join(sheets.get(item.key, "").split())[:SHEET_CHARS]
        if sheet:
            lines.append(f"   Its sheet starts: {sheet}")
    return "\n".join(lines)


def check(data, count: int) -> dict[int, str]:
    """The AI's answer: number -> its sentence, for the numbers that were asked."""
    answer = Answer.model_validate(data)
    return {item.number: " ".join(item.todo.split()) for item in answer.activities
            if 1 <= item.number <= count and item.todo.strip()}


def save(conn: sqlite3.Connection, items: list, todos: dict[int, str]) -> int:
    """Write each sentence on the activity's rows (the AI's, or yours); returns how many got one."""
    with conn:
        for number, item in enumerate(items, start=1):
            if number not in todos:
                continue
            if item.yours:
                conn.execute("UPDATE own_activities SET todo = ? WHERE id = ?", (todos[number], item.own_id))
            else:
                conn.executemany("UPDATE activities SET todo = ? WHERE id = ?",
                                 [(todos[number], row_id) for row_id in item.ai_ids])
    return sum(1 for number in range(1, len(items) + 1) if number in todos)
