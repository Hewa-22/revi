"""
Study help made by the AI, only when you ask for it (plan revision 5, Stage 8):
  - the STUDY PACK of a lecture: learning goals, a glossary of the key French terms (explained
    in English and Arabic), and practice questions (flashcards and multiple choice)
  - the EXPLANATION of one section, in English, Arabic or French
Like analysis.py, this file has no database and no windows: the tests check it with the pretend AI.
"""
import html
import json
import math
import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote_plus

from pydantic import BaseModel, Field, ValidationError

from app.ai.provider import BadAnswer, validation_problem
from app.analysis import TRANSLATION_NAMES, Studies, _remove_titles, in_material, plain

# The languages of an explanation (you choose each time).
EXPLAIN_LANGUAGES = {"en": "English", "ar": "Arabic", "fr": "French"}
OWN_LANGUAGE_NAMES = {"en": "English", "ar": "العربية", "fr": "Français"}   # as a summary may name them

# About how long the answers are, for the estimate shown before asking (in tokens). A study pack
# grows with the lecture's sections (1-2 questions each, with their translation); the other products are counted
# by PART_TOKENS (below). An explanation is 250-500 words.
MAX_KNOWN_QUESTIONS = 60   # I5, "New test": the old questions the AI sees, to write different ones
PACK_TOKENS_PER_SECTION = 300
EXPLANATION_ANSWER_TOKENS = 1_200
PART_SUMMARY_ANSWER_TOKENS = 600   # J8: a section's summary


# G4 (PLAN.md point 19): each product of a pack is a choice of its own, in the languages you choose. O11: "before"
# (Before studying) is the introduction and the goals in one product. A product is made of the pack's FIELDS.
PARTS = ("before", "summary", "glossary", "questions", "formulas")
# "Prepare study pack" on a lecture page (the user's answer, O11 and O12): all but the summary.
PACK_PARTS = ("before", "glossary", "questions", "formulas")
FIELDS = {"before": ("introduction", "goals"), "summary": ("summary",), "glossary": ("glossary",),
          "questions": ("questions",), "formulas": ("formulas", "no_formulas")}
OLD_PARTS = {"introduction": "before", "goals": "before"}   # O11: a product asked before it (pending_products)
LANGUAGE_FIELDS = {"en": "english", "ar": "arabic", "fr": "french"}   # a glossary term's explanations
# Intro and summary: per language.
PART_TOKENS = {"introduction": 300, "summary": 700, "goals": 300, "glossary": 500, "formulas": 600}


def products_of(parts) -> list[str]:
    """O11: the products of a list of parts, in the order of PARTS; a part saved before O11 ("introduction",
    "goals") is "before"."""
    wanted = {OLD_PARTS.get(part, part) for part in parts}
    return [part for part in PARTS if part in wanted]


def fields_of(parts) -> list[str]:
    """The pack's fields that these products are made of ("before" -> introduction and goals)."""
    return [field for part in products_of(parts) for field in FIELDS[part]]


def has(pack, part: str) -> bool:
    """Is this product in the pack? O11: "before" is there with its introduction or its goals (a pack made before
    O11 has goals and no introduction)."""
    return pack is not None and any(getattr(pack, field) for field in FIELDS[OLD_PARTS.get(part, part)])


def pack_answer_tokens(section_count: int, parts=PACK_PARTS, languages: int = 2) -> int:
    """About how many tokens the answer of these products has (intro and summary per language)."""
    fields = fields_of(parts)
    tokens = sum(PART_TOKENS[field] * (languages if field in ("introduction", "summary") else 1)
                 for field in fields if field in PART_TOKENS)
    if "glossary" in fields:
        tokens += 300 * languages
    if "questions" in fields:
        tokens += PACK_TOKENS_PER_SECTION * max(section_count, 1)
    return tokens


def translation_for(languages: list[str]) -> str:
    """The language of the *_translated fields when you chose `languages`: the first of English and Arabic
    (French alone: no translation, the lecture is in French)."""
    return next((code for code in languages if code in TRANSLATION_NAMES), "none")


# A lecture page line: "=== Page 3 ===" or "=== Slide 3 ===" (see extract.py).
PAGE_LINE = re.compile(r"^=== (?:Page|Slide) (\d+) ===$", re.MULTILINE)


# ======================================================================================
# 1. The study pack
# ======================================================================================

class Goal(BaseModel):
    """One learning goal: "After this lecture you can...". O11: with its section, whose "Hard" a "Not yet" marks (0: a
    goal made before O11, with no section)."""

    text_fr: str = Field(description="One goal in French, starting with a verb, e.g. 'Expliquer le rôle du noyau Linux'")
    text_translated: str = Field("", description="text_fr, translated")
    section: int = Field(0, description="The number of the section that teaches it (1 = the first section)")


class Term(BaseModel):
    """One key French term of the lecture, explained (in the languages you chose, G4)."""

    term_fr: str = Field(description="The French term as the lecture writes it")
    english: str = Field("", description="The English term, then a short explanation (one sentence)")
    arabic: str = Field("", description="The Arabic term, then a short explanation (one sentence), in Arabic")
    french: str = Field("", description="A short explanation in French (one sentence)")


class Question(BaseModel):
    """One practice question."""

    section: int = Field(description="The number of the section it is about (1 = the first section)")
    kind: Literal["flashcard", "choice"]
    question_fr: str
    question_translated: str = ""
    answer_fr: str = Field(description="The right answer, short (for choice: the right choice again)")
    answer_translated: str = ""
    choices_fr: list[str] = Field(default_factory=list, description="choice only: exactly 4 possible answers, in French")
    correct: int = Field(-1, description="choice only: the position of the right answer in choices_fr (0 to 3)")
    # Q4: shown after you answer ("" in a question made before stage 5).
    why_fr: str = Field("", description="Why the right answer is right, one or two sentences, in French")
    why_translated: str = ""


class Symbol(BaseModel):
    """O12: one symbol of a formula."""

    symbol: str = Field(description="The symbol as the formula writes it, e.g. 'U' or 'R<sub>1</sub>'")
    meaning_fr: str = Field(description="What it is, in French")
    meaning_translated: str = ""
    unit: str = Field("", description="Its unit, e.g. 'V' or 'Ω' ('' for none)")


class Formula(BaseModel):
    """O12: one formula of the lecture, with its symbols, their units and when to use it."""

    section: int = Field(description="The number of the section it is in (1 = the first section)")
    name_fr: str = Field(description="What it gives, in French, e.g. 'Loi d'Ohm'")
    name_translated: str = ""
    formula: str = Field(description="The formula on one line (see the rules)")
    symbols: list[Symbol] = Field(default_factory=list)
    when_fr: str = Field("", description="When to use it, one sentence in French")
    when_translated: str = ""


class StudyPack(BaseModel):
    """Everything the AI prepares for one lecture. A part made later joins the others (merge_pack)."""

    introduction: str = Field("", description="Before studying it: what the lecture is about and why it matters")
    summary: str = Field("", description="The lecture in short: its key ideas, definitions and results")
    goals: list[Goal] = Field(default_factory=list)
    glossary: list[Term] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list)
    formulas: list[Formula] = Field(default_factory=list)
    no_formulas: bool = Field(False, description="True when the lecture has no formula at all (formulas is empty)")


def pack_schema(translation_language: str, parts=PACK_PARTS, languages: list[str] | None = None,
                studies: Studies = Studies(), piece: tuple[int, int] = (1, 1)) -> dict:
    """The JSON schema of a study pack with only the `parts` asked for (like analysis.answer_schema:
    without translation, the *_translated fields are left out). `languages`: the glossary's explanations
    (None: English and Arabic, as before G4). `piece`: (number, count) of a long lecture's calls (Q1)."""
    schema = StudyPack.model_json_schema()
    fields = piece_fields(parts, piece)
    for name in [name for name in schema["properties"] if name not in fields]:
        del schema["properties"][name]
    schema["required"] = [name for name in StudyPack.model_fields if name in fields]
    definitions = schema.get("$defs", {})
    for name, required in (("Goal", ["text_fr", "section"]),    # O11: a goal's section, for its checklist
                           ("Question", ["section", "kind", "question_fr", "answer_fr", "why_fr"]),   # Q4: its "why"
                           ("Formula", ["section", "name_fr", "formula", "symbols", "when_fr"]),   # O12
                           ("Symbol", ["symbol", "meaning_fr", "unit"])):
        if name in definitions:
            definitions[name]["required"] = list(required)
    wanted = [LANGUAGE_FIELDS[code] for code in (languages if languages is not None else ["en", "ar"])]
    term = schema.get("$defs", {}).get("Term")
    if term is not None:
        for field in [field for field in LANGUAGE_FIELDS.values() if field not in wanted]:
            del term["properties"][field]
        term["required"] = ["term_fr"] + wanted
    for definition in schema.get("$defs", {}).values():
        properties = definition["properties"]
        for name in [name for name in properties if name.endswith("_translated")]:
            if translation_language not in TRANSLATION_NAMES:
                del properties[name]
            else:
                definition.setdefault("required", []).append(name)
    _remove_titles(schema)
    return in_material(used_definitions_only(schema), studies)


def used_definitions_only(schema: dict) -> dict:
    """Q7: the schema keeps only the definitions its fields use (a call for the summary alone carried the goals',
    terms' and questions' definitions: about 450 tokens). Followed through the definitions themselves (a formula's
    symbols)."""
    definitions = schema.get("$defs", {})
    used, waiting = set(), [schema.get("properties", {})]
    while waiting:
        for name in re.findall(r'"\$ref": "#/\$defs/([^"]+)"', json.dumps(waiting.pop())):
            if name not in used and name in definitions:
                used.add(name)
                waiting.append(definitions[name])
    for name in [name for name in definitions if name not in used]:
        del definitions[name]
    if "$defs" in schema and not definitions:
        del schema["$defs"]
    return schema


def piece_fields(parts, piece: tuple[int, int] = (1, 1)) -> list[str]:
    """Q1: the fields one call makes: a long lecture's introduction only in its first piece (the list of all its
    sections is in every piece)."""
    fields = fields_of(parts)
    return [field for field in fields if not (field == "introduction" and piece[0] > 1)]


def merge_pack(old: StudyPack | None, new: StudyPack, parts) -> StudyPack:
    """The products just made replace the same products of the saved pack; the others stay."""
    merged = old.model_copy(deep=True) if old is not None else StudyPack()
    for field in fields_of(parts):
        setattr(merged, field, getattr(new, field))
    return merged


def pack_instructions(translation_language: str, parts=PACK_PARTS, languages: list[str] | None = None,
                      studies: Studies = Studies(), piece: tuple[int, int] = (1, 1)) -> str:
    """The rules of a study pack call (the "system prompt"), for the `parts` asked for. `piece`: (number, count) of
    a long lecture's calls (Q1)."""
    chosen = languages if languages is not None else ["en", "ar"]
    names = [EXPLAIN_LANGUAGES[code] for code in chosen]
    material = studies.material
    parts = piece_fields(parts, piece)
    lines = [
        f"You prepare study help for one {material} course lecture{studies.where()}, for one student whose first"
        f" language is {studies.student}. The exams are in {material}.",
        "Rules:",
        "- Use only what the lecture says. Never invent facts that are not in it.",
        # O4: the questions, the summary... only for the parts to study.
        "- The sections listed are the parts to study. Leave out the course's organisation everywhere (the teacher,"
        " contact details, help, the schedule, how the course is graded).",
    ]
    if piece[1] > 1:
        lines.append("- The lecture is long: this call holds one part of its text (said before the text). Make every"
                     " part of the answer only for what this text holds (its sections), never for the others: the"
                     " other parts of the text come in calls of their own.")
    if "introduction" in parts:
        lines.append("- introduction: for before studying it: what the lecture is about, what it builds on and why"
                     " it matters, 4 to 8 sentences, in Markdown.")
    if "summary" in parts:
        # Q3 (the user's answer): by the lecture's parts, its length following the lecture's, with pages.
        lines.append("- summary: the lecture part by part, in Markdown: for each section of the list a line '#### '"
                     " with its number and title, then its key ideas, definitions, formulas and results as bullet"
                     " points, 2 to 6 per section (more for a longer section: the summary's length follows the"
                     " lecture's). After each point, where it comes from: (p. 12) for a page or (slide 3) for a slide,"
                     " as the lecture's text marks them ('=== Page 12 ==='); nothing when it has no such marks.")
    if "introduction" in parts or "summary" in parts:
        lines.append("- Write the introduction and the summary in " + " and ".join(names) + (
            ": one part per language, each starting with a line '### ' and the language's name." if len(names) > 1
            else "."))
        lines.append(f"- In the introduction and the summary, keep {material} technical terms in {material}, each"
                     " with its meaning the first time, so the student recognizes them in the exam.")
    if "goals" in parts:
        examples = " ('Expliquer...', 'Calculer...')" if studies.french else ""
        goals = "2 to 4" if piece[1] > 1 else "3 to 6"   # Q1: a piece of a long lecture: fewer, joined after
        lines.append(f"- goals: {goals} learning goals in {material}, each starting with a verb{examples}: what the"
                     " student must be able to do after studying this lecture. section: the number of the section"
                     " in the list given that teaches it.")
    if "glossary" in parts:
        explained = {"en": "english: the English term, then a one-sentence explanation",
                     "ar": "arabic: the Arabic term, then a one-sentence explanation, in Arabic",
                     "fr": "french: a one-sentence explanation in French"}
        terms = "4 to 10" if piece[1] > 1 else "8 to 20"
        lines.append(f"- glossary: the {terms} most important {material} technical terms of the lecture. "
                     + ". ".join(explained[code] for code in chosen) + ".")
    if "questions" in parts:
        lines += [
            f"- questions: 1 or 2 per section, at least 5 and at most 20 in total, in {material}, about half"
            " flashcards and half multiple choice. section: the number of the section in the list given.",
            "- flashcard: a question that needs remembering, not a yes/no question; answer_fr: the short answer.",
            "- choice: exactly 4 choices_fr, one right (correct = its position, 0 to 3), three wrong but"
            " believable; answer_fr: the right choice again.",
            f"- why_fr: why the right answer is right, in one or two short sentences in {material}, from the lecture"
            " (the student reads it after answering).",
        ]
    if "formulas" in parts:
        lines += [
            "- formulas: every formula the lecture gives (none of your own), each with name_fr (what it gives),"
            " formula, symbols (each symbol of the formula with its meaning and its unit, '' for none), when_fr (when"
            " to use it, one sentence) and section (the number of the section in the list given). A lecture without"
            " any formula: formulas is empty and no_formulas is true.",
            "- formula: one line of plain text with Unicode symbols (×, ·, ÷, √, π, Ω, Δ, α, ≤, ≥, ≠, ≈, ∑, ∫, →);"
            " <sub>…</sub> for indices and <sup>…</sup> for powers, no other HTML and no LaTeX; a fraction as"
            " (a)/(b).",
        ]
    lines.append("- Write French in correct French with its accents." if studies.french else
                 f"- Write {material} correctly, with its accents.")
    if translation_language in TRANSLATION_NAMES:
        lines.append("- Every field ending in _translated is the " + TRANSLATION_NAMES[translation_language]
                     + f" translation of the {material} field next to it.")
    lines.append("Answer only with the structured output.")
    return "\n".join(lines)


def pack_text(subject: str, lecture: str, text: str, sections: list, max_chars: int) -> str:
    """What the AI reads for a study pack: the sections (numbered), then the lecture's text. `sections`: titles, or
    (number, title): O4 sends only the parts to study, each with its number in the lecture's list.
    A text longer than `max_chars` is cut (no lecture of this course was that long on 2026-11-08)."""
    numbered = [item if isinstance(item, tuple) else (number, item) for number, item in enumerate(sections, start=1)]
    lines = [f"Course: {subject}", f"Lecture: {lecture}", "", "Sections of the lecture:"]
    lines += [f"{number}. {title}" for number, title in numbered] or ["1. (the whole lecture)"]
    if len(text) > max_chars:
        text = text[:max_chars] + "\n[... the rest of the lecture is not included]"
    lines += ["", "=== The lecture ===", text.strip()]
    return "\n".join(lines)


# Q1 (the user's answer): a lecture longer than one call gets its products in pieces, then joined. A piece leaves
# this much of a call for the rest of its text (the sections listed, which part it is, "New test"'s questions).
PIECE_ROOM = 10_000


def piece_budget(max_chars: int) -> int:
    return max(1_000, max_chars - PIECE_ROOM)


def pack_calls(text_chars: int, max_chars: int) -> int:
    """Q1: how many calls a lecture's products need: one per piece."""
    return max(1, math.ceil(text_chars / piece_budget(max_chars)))


@dataclass
class Piece:
    """Q1: one piece of a long lecture's text, with the pages (or slides) it runs over (0: the text has no marks)."""

    text: str
    first: int = 0
    last: int = 0
    word: str = "pages"


NEW_LINE = re.compile(r"\n")
SPACE = re.compile(r" ")


def split_text(text: str, budget: int, starts=frozenset()) -> list[Piece]:
    """Q1: a text longer than `budget` characters in about equal pieces of at most `budget`, exactly as many as
    pack_calls() says: each cut as near its equal share as can be, where a page begins (a PDF's "=== Page N ===", a
    presentation's slides; a section's first page, `starts`, when one is near), else where a paragraph begins (a
    text without page marks), else at a line (a page longer than a call: the batch of stage 5)."""
    total = len(text)
    count = max(1, math.ceil(total / budget))
    marks = [(found.start(), int(found.group(1))) for found in PAGE_LINE.finditer(text)]
    bounds = ([(position, page) for position, page in marks if position > 0] if marks
              else [(found.end(), None) for found in re.finditer(r"\n\n+", text)])
    cuts, start = [], 0
    for index in range(count - 1):
        left = count - index
        share = (total - start) / left
        ideal = start + share
        # Never more than a call, and the rest must still fit in the pieces after this one.
        lowest, latest = max(start + 1, total - (left - 1) * budget), start + budget
        window = [(position, page) for position, page in bounds if lowest <= position <= latest]
        near = [item for item in window if item[1] in starts and abs(item[0] - ideal) <= 0.15 * share]
        if near or window:
            cut = min(near or window, key=lambda item: abs(item[0] - ideal))[0]
        else:   # at a line, else between two words, else anywhere
            lines = ([found.end() for found in NEW_LINE.finditer(text, lowest - 1, latest)]
                     or [found.end() for found in SPACE.finditer(text, lowest - 1, latest)])
            cut = min(lines, key=lambda position: abs(position - ideal)) if lines else round(min(max(ideal, lowest),
                                                                                                    latest))
        cuts.append(cut)
        start = cut

    def page_at(position: int) -> int:
        """The page a place of the text is on (the last mark before it); 0 before the first mark."""
        return max((page for place, page in marks if place <= position), default=0)

    result = []
    for begin, end in zip([0, *cuts], [*cuts, total]):
        piece = text[begin:end]
        first = page_at(begin) or next((page for place, page in marks if begin <= place < end), 0)
        word = "slides" if re.search(r"^=== Slide \d+ ===$", piece, re.MULTILINE) else "pages"
        result.append(Piece(piece, first, page_at(end - 1) or first, word))
    return result


def pack_pieces(subject: str, lecture: str, text: str, sections: list, max_chars: int, suffix: str = "",
                firsts: dict | None = None) -> list[tuple[str, list[int]]]:
    """Q1: what the AI reads for a study pack, one text per call: as pack_text(), or for a long lecture one piece of
    it in each call (which part it is, its pages and its sections said before it). With each text, the numbers of the
    sections it holds ([]: as far as the text tells, all). `firsts`: {a section's number: its first page}."""
    firsts = firsts or {}
    pieces = split_text(text.strip(), piece_budget(max_chars), set(firsts.values()))
    if len(pieces) == 1:
        return [(pack_text(subject, lecture, text, sections, max_chars) + suffix, [])]
    numbered = [item if isinstance(item, tuple) else (number, item) for number, item in enumerate(sections, start=1)]
    header = pack_text(subject, lecture, "", sections, max_chars).removesuffix("\n=== The lecture ===\n").rstrip()
    found = []
    for index, piece in enumerate(pieces, start=1):
        held = [number for number, _title in numbered
                if piece.first and number in firsts and piece.first <= firsts[number] <= piece.last]
        if piece.first and piece.first not in {firsts.get(number) for number, _title in numbered}:
            # The piece starts inside a section: that section goes on in it.
            before = [number for number, _title in numbered if number in firsts and firsts[number] < piece.first]
            if before:
                held.insert(0, max(before, key=lambda number: firsts[number]))
        where = f" ({piece.word} {piece.first} to {piece.last})" if piece.first else ""
        holds = f": its sections {', '.join(str(number) for number in held)}" if held else ""
        lines = [header, "", f"This call holds part {index} of {len(pieces)} of the lecture's text{where}{holds}.", "",
                 f"=== The lecture (part {index} of {len(pieces)}) ===", piece.text.strip()]
        found.append(("\n".join(lines) + suffix, held))
    return found


def join_packs(packs: list, languages: list[str] | None = None) -> "StudyPack":
    """Q1: one pack of a long lecture's pieces: the first piece's introduction, the summaries joined language by
    language, then the goals and terms (each once), the questions and the formulas one piece after the other."""
    if len(packs) == 1:
        return packs[0]
    joined = StudyPack(introduction=packs[0].introduction,
                       summary=_join_summaries([pack.summary for pack in packs], languages or ["en", "ar"]))
    goals, terms = set(), set()
    for pack in packs:
        joined.goals += [goal for goal in pack.goals if plain(goal.text_fr) not in goals]
        goals |= {plain(goal.text_fr) for goal in pack.goals}
        joined.glossary += [term for term in pack.glossary if plain(term.term_fr) not in terms]
        terms |= {plain(term.term_fr) for term in pack.glossary}
        joined.questions += pack.questions
        joined.formulas += pack.formulas
    joined.no_formulas = all(pack.no_formulas for pack in packs) and not joined.formulas
    return joined


LANGUAGE_HEADING = re.compile(r"^###[ \t]+([^#\n][^\n]*?)[ \t]*$", re.MULTILINE)


def _join_summaries(texts: list[str], languages: list[str]) -> str:
    """The pieces' summaries, one after the other; in several languages ("### English" before each language's part),
    each language's parts are joined under one heading."""
    texts = [text.strip() for text in texts if text.strip()]
    if len(languages) < 2:
        return "\n\n".join(texts)
    names = {}
    for code in languages:
        for name in (EXPLAIN_LANGUAGES.get(code, code), OWN_LANGUAGE_NAMES.get(code, code), code):
            names[name.casefold()] = code
    parts: dict[str, list[str]] = {code: [] for code in languages}
    for text in texts:
        headings = [found for found in LANGUAGE_HEADING.finditer(text) if found.group(1).casefold() in names]
        if not headings:
            parts[languages[0]].append(text)
            continue
        if text[:headings[0].start()].strip():
            parts[languages[0]].append(text[:headings[0].start()].strip())
        for index, heading in enumerate(headings):
            end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
            parts[names[heading.group(1).casefold()]].append(text[heading.end():end].strip())
    return "\n\n".join(f"### {EXPLAIN_LANGUAGES.get(code, code)}\n\n" + "\n\n".join(found)
                       for code, found in parts.items() if found)


def keep_answered(old: list, new: list, answered: set) -> list:
    """R8 (the user's answer): questions made again take the old ones' place, but the ones you answered stay, first
    (`answered`: their (kind, plain text)); a new question with the same words as one of them is not added twice."""
    kept = [question for question in old if (question.kind, plain(question.question_fr)) in answered]
    seen = {(question.kind, plain(question.question_fr)) for question in kept}
    return kept + [question for question in new if (question.kind, plain(question.question_fr)) not in seen]


def known_questions_text(questions: list) -> str:
    """I5, "New test": the questions the student has already (at most MAX_KNOWN_QUESTIONS), so the AI writes
    different ones; they are added after the lecture."""
    shown = [f"- {question.question_fr}" for question in questions[:MAX_KNOWN_QUESTIONS]]
    return "\n".join(["", "=== Questions the student already has: write NEW ones, different from these ===", *shown])


def check_pack(data, section_count: int, numbers: list[int] | None = None) -> StudyPack:
    """Check the AI's JSON, then tidy it: questions without a usable answer are dropped. `numbers`: the sections that
    were sent (O4: the parts to study); a question on another one goes to the nearest of them.
    Raises BadAnswer when the form is wrong (or when nothing is in it)."""
    try:
        pack = StudyPack.model_validate(data)
    except ValidationError as error:
        raise BadAnswer(validation_problem("study pack", error)) from error
    pack.goals = [goal for goal in pack.goals if goal.text_fr.strip()]
    for goal in pack.goals:
        goal.section = _sent_section(goal.section, section_count, numbers)
    pack.glossary = [term for term in pack.glossary if term.term_fr.strip()]
    questions = []
    for question in pack.questions:
        if not question.question_fr.strip() or not question.answer_fr.strip():
            continue
        if question.kind == "choice" and not (len(question.choices_fr) >= 2 and 0 <= question.correct < len(question.choices_fr)):
            continue  # a multiple choice without a right answer is useless
        question.section = _sent_section(question.section, section_count, numbers)
        question.why_fr, question.why_translated = question.why_fr.strip(), question.why_translated.strip()
        questions.append(question)
    pack.questions = questions
    pack.introduction, pack.summary = pack.introduction.strip(), pack.summary.strip()
    pack.formulas = [formula for formula in pack.formulas if formula.formula.strip() and formula.name_fr.strip()]
    for formula in pack.formulas:
        formula.section = _sent_section(formula.section, section_count, numbers)
        formula.symbols = [symbol for symbol in formula.symbols if symbol.symbol.strip()]
    pack.no_formulas = pack.no_formulas and not pack.formulas
    if not (pack.introduction or pack.summary or pack.goals or pack.glossary or pack.questions or pack.formulas
            or pack.no_formulas):
        raise BadAnswer("the study pack is empty")
    return pack


def formula_html(text: str) -> str:
    """O12: a formula as the AI wrote it, for Qt's rich text (the lecture page, the Fiche de cours): only <sub> and
    <sup> stay tags; anything else is shown as it was written."""
    shown = html.escape(text.strip(), quote=False)
    for tag in ("sub", "sup"):
        shown = re.sub(rf"&lt;(/?){tag}&gt;", rf"<\1{tag}>", shown, flags=re.IGNORECASE)
    return shown


def _sent_section(number: int, section_count: int, numbers: list[int] | None) -> int:
    """A question's (or goal's) section kept among the lecture's, and among the ones sent (O4): the nearest."""
    number = min(max(number, 1), max(section_count, 1))
    if numbers and number not in numbers:
        number = min(numbers, key=lambda sent: abs(sent - number))
    return number


# ======================================================================================
# 2. Explaining one section
# ======================================================================================

class Explanation(BaseModel):
    explanation: str = Field(description="The explanation, in Markdown")


def explain_schema() -> dict:
    schema = Explanation.model_json_schema()
    schema["required"] = ["explanation"]
    _remove_titles(schema)
    return schema


def explain_instructions(language: str, studies: Studies = Studies()) -> str:
    """The rules of an explanation call."""
    name, material = EXPLAIN_LANGUAGES.get(language, "English"), studies.material
    return "\n".join([
        f"You explain one section of a {material} course lecture{studies.where()} to one student whose first language"
        f" is {studies.student}. The exams are in {material}.",
        f"Write the explanation in simple {name}, in Markdown: a short introduction, the key ideas step by step,"
        f" one small example, and the 3 to 5 {material} terms to remember, each with its meaning.",
        f"Keep {material} technical terms in {material} (with their meaning) so the student recognizes them in the"
        " exam.",
        "Use what the lecture says; you may add common knowledge to make it clear, but never contradict it.",
        "About 250 to 500 words. Answer only with the structured output.",
    ])


def part_summary_instructions(language: str, studies: Studies = Studies()) -> str:
    """J8: the rules of a call for the summary of one section (its answer has the explanation's form)."""
    name, material = EXPLAIN_LANGUAGES.get(language, "English"), studies.material
    return "\n".join([
        f"You summarize one section of a {material} course lecture{studies.where()} for one student whose first"
        f" language is {studies.student}. The exams are in {material}.",
        f"Write in simple {name}, in Markdown: 5 to 12 bullet points with the section's key ideas, definitions and"
        f" formulas, in the order of the lecture. Keep {material} technical terms in {material}.",
        "Use only what the lecture says. Answer only with the structured output, in the field \"explanation\".",
    ])


def explain_text(subject: str, lecture: str, section: str, text: str) -> str:
    """What the AI reads for an explanation."""
    return "\n".join([f"Course: {subject}", f"Lecture: {lecture}", f"Section to explain: {section}", "",
                      "=== The lecture text (this section, or the whole lecture) ===", text.strip()])


# Q5 (the user's answer): a part's explanation also gets its pages as pictures (the figures: circuits, diagrams,
# tables), at most this many; not the other products.
EXPLAIN_PAGES = 6


def explain_pages(start_page: int | None, end_page: int | None) -> list[int]:
    """Q5: the pages of a section sent as pictures with its explanation: its own pages, at most EXPLAIN_PAGES (none
    when the analysis gave it no page)."""
    if not start_page:
        return []
    return list(range(start_page, max(start_page, end_page or start_page) + 1))[:EXPLAIN_PAGES]


def pictures_text(names: list[str], pages: list[int]) -> str:
    """Q5: what an explanation's text says about the pictures of its pages (in the working folder)."""
    where = f"page {pages[0]}" if len(pages) == 1 else f"pages {pages[0]} to {pages[-1]}"
    return (f"\n\n=== The section's {where} as pictures ===\nThe picture files {', '.join(names)} in the working folder"
            f" are the section's {where}. Read each with the Read tool and use what their figures show (circuits,"
            " diagrams, tables, formulas drawn as pictures); explain a figure in words when it helps.")


def section_text(text: str, start_page: int | None, end_page: int | None, max_chars: int) -> str:
    """The text of one section: its pages when they are known (with one page before and after,
    for context), else the whole lecture. Cut at `max_chars`."""
    marks = list(PAGE_LINE.finditer(text))
    if start_page and marks:
        first = max(1, start_page - 1)
        last = (end_page or start_page) + 1
        parts = []
        for index, mark in enumerate(marks):
            if first <= int(mark.group(1)) <= last:
                end = marks[index + 1].start() if index + 1 < len(marks) else len(text)
                parts.append(text[mark.start():end].strip())
        if parts:
            text = "\n\n".join(parts)
    return text[:max_chars]


def part_chars(text_chars: int, section, sections: list, max_chars: int) -> int:
    """O16: about how long section_text() is, without reading the lecture: the share of its pages (with one before and
    after) in the lecture's pages, as far as its sections give them; else the whole lecture. At most `max_chars`."""
    pages = max((other["end_page"] or other["start_page"] or 0 for other in sections), default=0)
    start = section["start_page"]
    if not start or pages <= 0:
        return min(text_chars, max_chars)
    first, last = max(1, start - 1), min(pages, (section["end_page"] or start) + 1)
    return min(max_chars, math.ceil(text_chars * max(1, last - first + 1) / pages))


def check_explanation(data) -> str:
    """The explanation's text, or BadAnswer."""
    try:
        text = Explanation.model_validate(data).explanation.strip()
    except ValidationError as error:
        raise BadAnswer(f"unexpected explanation: {error.error_count()} problem(s)") from error
    if not text:
        raise BadAnswer("the explanation is empty")
    return text


# ======================================================================================
# 3. Links to search the web (free, no AI)
# ======================================================================================

def search_url(site: str, words: list[str]) -> str:
    """The address of a search: site = "youtube" or "google"."""
    query = quote_plus(" ".join(word for word in words if word.strip()))
    if site == "youtube":
        return f"https://www.youtube.com/results?search_query={query}"
    return f"https://www.google.com/search?q={query}"
