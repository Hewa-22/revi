"""
A pretend AI, for the tests and for trying the app without using your subscription.
It never uses the internet: it builds a simple answer from the text itself
(a title from the first heading, one section per heading, a deadline for each date like 15.12.2026).

To use it: "ai" -> "provider": "fake" in config.json. Its results are only placeholders:
names start with "[fake]", and when you switch back to Claude those files are offered again.
"""
import json
import re
import threading
from pathlib import Path

from app import extract
from app.ai.provider import Provider, Reply, raise_if_stopped

SOURCE_LINE = re.compile(r"^=== Source (\d+) \| (.*) ===$", re.MULTILINE)
SWISS_DATE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(20\d\d)\b")
# A line that announces new material (part 17d): "Le cours 7 sera publié le 1.12.2026".
ANNOUNCES = re.compile(r"\b(sera (publié|ajouté|mis en ligne|disponible)|will be (added|published|available))",
                       re.IGNORECASE)


class FakeProvider(Provider):
    name = "fake"
    label = "Fake AI (test)"
    is_real = False
    supports_images = True

    def __init__(self, max_chars_per_call: int = 150_000):
        self.max_chars_per_call = max_chars_per_call
        # Every text received, so the tests can count the calls.
        self.calls: list[str] = []
        # The tests put an error here (for example NotAvailable): the next call raises it.
        self.fail_next: Exception | None = None
        # ... or for the call of this number (1 = the first): a long file stopped in the middle (O1).
        self.fail_on_call: dict[int, Exception] = {}
        # The page images of each image call.
        self.image_calls: list[list[str]] = []
        # The tests' hook, called with the number of each call before it answers (P33: "Stop" in the middle).
        self.on_call = None
        self.purposes: list[str] = []   # Q2: each call's purpose ("analysis" or "study")
        self.instructions: list[str] = []   # each call's instructions (Q6: your own lines in them)

    def extract(self, text: str, instructions: str, schema: dict, stop: threading.Event | None = None,
                purpose: str = "analysis") -> Reply:
        raise_if_stopped(stop)   # like Claude: a call after "Stop" is not sent
        self.calls.append(text)
        self.purposes.append(purpose)
        self.instructions.append(instructions)
        if self.on_call is not None:
            self.on_call(len(self.calls))
        if self.fail_next is not None:
            error, self.fail_next = self.fail_next, None
            raise error
        if len(self.calls) in self.fail_on_call:
            raise self.fail_on_call.pop(len(self.calls))
        translate = "_translated" in json.dumps(schema)
        # Study help (Stage 8) has its own forms.
        properties = schema.get("properties", {})
        if properties.keys() & {"introduction", "summary", "goals", "glossary", "questions", "formulas"}:
            data = fake_pack(text, translate, list(properties))
        elif "titles" in properties:
            # "Translate existing titles" (Stage 14): each numbered line comes back marked.
            data = {"titles": [{"number": int(number), "translated": "[fake] " + title}
                               for number, _dot, title in (line.partition(". ") for line in text.splitlines())
                               if number.isdigit()]}
        elif set(properties) == {"activities"}:
            # K4, "what to do" for the activities there are: each numbered one comes back with a marked line.
            data = {"activities": [{"number": int(number), "todo": "[fake] do " + rest.split(" | ")[0]}
                                   for number, _dot, rest in (line.partition(". ") for line in text.splitlines())
                                   if number.isdigit()]}
        elif "explanation" in properties:
            data = {"explanation": "[fake] " + text.strip().splitlines()[2].removeprefix("Section to explain: ")}
        elif "exam_year" in properties:
            data = fake_old_exam(text)   # O13: an old exam's analysis
        elif "title_fr" in properties and "exercises" in properties:
            data = fake_mock_exam(text, translate)   # O13: a similar exam
        elif set(properties) == {"exercises"}:
            data = fake_exercises(text, translate)   # O14: exercises like the exam, a série's hint and solution
        else:
            data = fake_answer(text, translate)
        return Reply(data, extract.estimate_tokens(len(text)), 200, 0.0, "fake")

    def extract_images(self, text: str, folder: Path, instructions: str, schema: dict,
                       stop: threading.Event | None = None, purpose: str = "analysis") -> Reply:
        # The tests check which page images were in the folder.
        self.image_calls.append(sorted(path.name for path in folder.iterdir()))
        return self.extract(text, instructions, schema, stop, purpose)


def fake_pack(text: str, translate: bool, parts: list[str] | None = None) -> dict:
    """A study pack made from the list of sections: one goal, one term and two questions each; only the
    `parts` asked for (G4), with a short introduction and summary when they are asked for."""
    sections = re.findall(r"^(\d+)\. (.+)$", text, re.MULTILINE)

    def translated(field: str, words: str) -> dict:
        return {field: f"(EN) {words}"} if translate else {}

    pack: dict = {"goals": [], "glossary": [], "questions": [], "formulas": [], "no_formulas": False}
    for number, title in sections:
        pack["formulas"].append({
            "section": int(number), "name_fr": f"[fake] Loi de {title}", "formula": "U = R·I<sub>1</sub>",
            "symbols": [{"symbol": "U", "meaning_fr": "[fake] tension", "unit": "V",
                         **translated("meaning_translated", "voltage")}],
            "when_fr": "[fake] toujours", **translated("name_translated", "Law"), **translated("when_translated", "always"),
        })
        pack["goals"].append({"text_fr": f"[fake] Expliquer {title}", "section": int(number),
                              **translated("text_translated", f"Explain {title}")})
        pack["glossary"].append({"term_fr": title.split()[0], "english": "[fake] term", "arabic": "[fake] مصطلح"})
        pack["questions"].append({
            "section": int(number), "kind": "flashcard", "question_fr": f"[fake] Qu'est-ce que {title} ?",
            "answer_fr": f"[fake] {title}", "why_fr": f"[fake] parce que {title}",
            **translated("question_translated", "What is it?"), **translated("answer_translated", title),
            **translated("why_translated", "because"),
        })
        pack["questions"].append({
            "section": int(number), "kind": "choice", "question_fr": f"[fake] Choisir : {title}",
            "answer_fr": "A", "choices_fr": ["A", "B", "C", "D"], "correct": 0, "why_fr": "[fake] A est juste",
            **translated("question_translated", "Choose"), **translated("answer_translated", "A"),
            **translated("why_translated", "A is right"),
        })
    lecture = next((line.removeprefix("Lecture: ") for line in text.splitlines() if line.startswith("Lecture: ")), "")
    pack["introduction"] = f"[fake] introduction: {lecture}"
    pack["summary"] = f"[fake] summary: {lecture}"
    return {part: value for part, value in pack.items() if parts is None or part in parts}


PART_NUMBER = re.compile(r"^(\d+)\. \[", re.MULTILINE)
EXERCISE_LINE = re.compile(r"^\s*(?:Question|Exercice|Exercise|Problème)\s*(\d+)", re.MULTILINE | re.IGNORECASE)


def fake_old_exam(text: str) -> dict:
    """O13: an old exam's exercises ("Question 2", "Exercice 3": else two), 5 points and 10 minutes each, each needing
    the first part of the list."""
    exam = text.partition("=== The old exam ===")[2].partition("=== Its correction ===")[0]
    numbers = EXERCISE_LINE.findall(exam) or ["1", "2"]
    first = PART_NUMBER.search(text)
    parts = [int(first.group(1))] if first else []
    return {"exam_year": "", "duration_minutes": None, "total_points": None,
            "exercises": [{"number": number, "title_fr": f"[fake] Question {number}", "points": 5.0, "kind": "theory",
                           "minutes": 10, "parts": parts} for number in dict.fromkeys(numbers)]}


def fake_mock_exam(text: str, translate: bool) -> dict:
    """O13: a similar exam of two exercises on the first part listed (the second one not sure of its result)."""
    first = PART_NUMBER.search(text)
    parts = [int(first.group(1))] if first else []
    exercises = []
    for number, sure in (("1", True), ("2", False)):
        exercise = {"number": number, "points": 10.0, "kind": "calculation", "parts": parts,
                    "statement_fr": f"[fake] Calculer U<sub>{number}</sub> pour R = 2 Ω et I = 3 A.",
                    "solution_fr": "[fake] 1. U = R·I\n2. U = 2 · 3 = 6 V", "answer_fr": "[fake] 6 V",
                    "check_fr": "[fake] 6 V ÷ 2 Ω = 3 A", "sure": sure}
        if translate:
            exercise["statement_translated"] = f"(EN) Compute U{number}."
        exercises.append(exercise)
    return {"title_fr": "[fake] Examen blanc", "duration_minutes": 60, "total_points": 20.0, "exercises": exercises}


def fake_exercises(text: str, translate: bool) -> dict:
    """O14: a série's exercises ("Exercice 2"... in its text), else two new exercises; each on the first section."""
    serie = text.partition("=== The série ===")[2].partition("=== Its lecture")[0]
    numbers = list(dict.fromkeys(EXERCISE_LINE.findall(serie))) if serie else []
    exercises = []
    for number in numbers or ["1", "2"]:
        exercise = {"number": number, "kind": "calculation", "parts": [1],
                    "statement_fr": f"[fake] Exercice {number} : calculer I pour U = 6 V et R = 2 Ω.",
                    "hint_fr": "[fake] Utiliser la loi d'Ohm.", "solution_fr": "[fake] 1. I = U/R\n2. I = 3 A",
                    "answer_fr": "[fake] 3 A", "check_fr": "[fake] 3 A × 2 Ω = 6 V", "sure": number != "2"}
        if translate:
            exercise.update({"statement_translated": f"(EN) Exercise {number}", "hint_translated": "(EN) Ohm's law"})
        exercises.append(exercise)
    return {"exercises": exercises}


def fake_answer(text: str, translate: bool) -> dict:
    """A simple answer in the form of the schema, made from the text alone."""
    answer: dict[str, list] = {name: [] for name in ("documents", "sections", "deadlines", "grading_rules", "activities",
                                                     "announced")}
    matches = list(SOURCE_LINE.finditer(text))
    for index, match in enumerate(matches):
        number = int(match.group(1))
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        lines = [line.strip() for line in text[match.end():end].splitlines()]
        lines = [line for line in lines if line and not line.startswith("===")]
        headings = [line.lstrip("#").strip() for line in lines if line.startswith("#")]
        title = (headings or lines or [match.group(2)])[0][:80]

        def translated(words: str, key: str = "title_translated") -> dict:
            return {key: f"(EN) {words}"} if translate else {}

        answer["documents"].append({
            "source": number, "document_type": "autre", "display_title_fr": f"[fake] {title}",
            **translated(f"[fake] {title}", "display_title_translated"),
        })
        for heading in (headings or [title])[:10]:
            answer["sections"].append({
                "source": number, "title_fr": heading, **translated(heading),
                "est_minutes": 30, "difficulty": 3, "keywords_en": [], "keywords_fr": [],
            })
        for line in lines:
            for day, month, year in SWISS_DATE.findall(line):
                if ANNOUNCES.search(line):
                    answer["announced"].append({
                        "source": number, "what_fr": line[:60], "date": f"{year}-{int(month):02d}-{int(day):02d}",
                        "source_quote": line[:200]})
                    continue
                answer["deadlines"].append({
                    "source": number, "title_fr": line[:60], **translated(line[:60]), "kind": "autre",
                    "date": f"{year}-{int(month):02d}-{int(day):02d}", "source_quote": line[:200],
                    "confidence": "low",
                })
    return answer
