"""
"Translate existing titles" (Stage 14): after you change the translation language, the titles the
app already has (files, sections, dates, activities, yours too) are translated again, in one or two
small AI calls, after the usual question. No window here: the call goes through
app/ui/study_control.py like a study request, and counts in the daily limit.
"""
import sqlite3

from pydantic import BaseModel, Field

from app.analysis import TRANSLATION_NAMES, Studies, plain

# (table, its French title, its translation, which rows)
TABLES = (
    ("files", "ai_name", "ai_name_translated", "ai_name IS NOT NULL"),
    ("sections", "title_fr", "title_translated", "status = 'ok'"),
    ("deadlines", "title_fr", "title_translated", "hidden = 0"),
    ("activities", "title_fr", "title_translated", "hidden = 0"),
    ("own_deadlines", "title", "title_translated", "1 = 1"),
    ("own_activities", "title", "title_translated", "1 = 1"),
)
TOKENS_PER_TITLE = 20   # the answer: a short translation and its number


class Translated(BaseModel):
    number: int
    translated: str = Field(description="The title in the translation language")


class Answer(BaseModel):
    titles: list[Translated]


def schema() -> dict:
    return Answer.model_json_schema()


def instructions(language: str, studies: Studies = Studies()) -> str:
    words = " (cours, TP, série, examen)" if studies.french else ""
    return (f"Translate each numbered {studies.material} course title into {TRANSLATION_NAMES[language]}. Keep the"
            f" course words{words}, codes like A03 or TP02, and numbers as they are."
            " Give every number once, with its translation only.")


def titles(conn: sqlite3.Connection) -> list[str]:
    """Every French title the app shows, each once."""
    found, seen = [], set()
    for table, column, _translated, where in TABLES:
        for row in conn.execute(f"SELECT {column} FROM {table} WHERE {where} ORDER BY id"):
            title = " ".join((row[0] or "").split())
            if title and plain(title) not in seen:
                seen.add(plain(title))
                found.append(title)
    return found


def request_text(part: list[str]) -> str:
    return "\n".join(f"{number}. {title}" for number, title in enumerate(part, start=1))


def chunks(found: list[str], max_chars: int) -> list[list[str]]:
    """The titles in parts that each fit in one call (usually one part)."""
    parts, part, size = [], [], 0
    for title in found:
        if part and size + len(title) + 8 > max_chars:
            parts.append(part)
            part, size = [], 0
        part.append(title)
        size += len(title) + 8
    return parts + ([part] if part else [])


def check(data, count: int) -> dict[int, str]:
    """The AI's answer: number -> translation, for the numbers that were asked."""
    answer = Answer.model_validate(data)
    return {item.number: " ".join(item.translated.split()) for item in answer.titles
            if 1 <= item.number <= count and item.translated.strip()}


def save(conn: sqlite3.Connection, part: list[str], translations: dict[int, str]) -> int:
    """Write the translations into every row with the same title; returns how many titles got one."""
    by_title = {plain(title): translations[number] for number, title in enumerate(part, start=1)
                if number in translations}
    with conn:
        for table, column, translated, where in TABLES:
            rows = conn.execute(f"SELECT id, {column} FROM {table} WHERE {where}").fetchall()
            conn.executemany(f"UPDATE {table} SET {translated} = ? WHERE id = ?",
                             [(by_title[plain(row[1] or "")], row[0]) for row in rows if plain(row[1] or "") in by_title])
    return len(by_title)
