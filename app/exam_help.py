"""
O13 and O14 (stage 8): what the AI is asked about old exams, as study.py is for the study products:
  - an old exam's analysis: each exercise, its points, its kind and the parts of this year's lectures it needs
  - a similar exam: a new exam of the old ones' form on the parts an exam covers this year, with its solution step
    by step, a check of each result, and the statement's translation
  - O14: 2 to 4 exercises like the exam for one lecture (a hint, then the solution step by step and its check), and
    a série's hint and solution for each of its exercises (a série without a corrigé, to practise)
No database and no windows here: the tests check it with the pretend AI.
"""
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from app.ai.provider import BadAnswer, validation_problem
from app.analysis import TRANSLATION_NAMES, Studies, _remove_titles, in_material

ExerciseKind = Literal["calculation", "theory", "code", "qcm", "other"]

# About how long the answers are (tokens), for the estimate before asking.
OLD_EXAM_ANSWER_TOKENS = 900
MOCK_ANSWER_TOKENS = 7_000
# A similar exam reads the lectures the exam covers: at most this much of their text in all, and of its model exam.
MOCK_LECTURE_CHARS = 80_000
MODEL_EXAM_CHARS = 20_000
PART_LINE_CHARS = 140   # a part's line in a request's list (its lecture and its title), cut there

FORMULA_RULE = ("- Formulas: plain text with Unicode symbols (×, ·, ÷, √, π, Ω, Δ, α, ≤, ≥, ≠, ≈, ∑, ∫, →);"
                " <sub>…</sub> for indices and <sup>…</sup> for powers, no other HTML and no LaTeX; a fraction as"
                " (a)/(b). Code in a Markdown code block.")


@dataclass(frozen=True)
class Part:
    """One part of this year's course as a request lists it: its number in the list, its section and its lecture."""

    number: int
    section_id: int
    file_id: int
    lecture: str
    title: str


def parts_text(parts: list[Part]) -> str:
    """The numbered list of parts a request sends ("12. [Cours 3 - Thévenin] Le théorème de Thévenin")."""
    return "\n".join(f"{part.number}. [{part.lecture}] {part.title}"[:PART_LINE_CHARS] for part in parts) or "(none)"


def _ids(numbers: list[int], known: dict[int, int]) -> list[int]:
    """The parts' numbers of an answer as section ids, each once (a number not in the list sent is dropped)."""
    return list(dict.fromkeys(known[number] for number in numbers if number in known))


# ======================================================================================
# 1. An old exam's analysis
# ======================================================================================

class ExamExercise(BaseModel):
    """One exercise of an old exam. Saved with `parts` as section ids (the AI gives their numbers in the list)."""

    number: str = Field(description="Its number as the exam writes it, e.g. '1' or '2b'")
    title_fr: str = Field(description="What it asks, in a few words, in French")
    points: float | None = Field(None, description="Its points as the exam or its correction gives them; null when"
                                                   " neither gives them")
    kind: ExerciseKind
    minutes: int = Field(0, description="About how many minutes a student needs for it in the exam")
    parts: list[int] = Field(default_factory=list, description="The numbers of this year's parts (in the list given)"
                                                               " that it needs")


class OldExamAnalysis(BaseModel):
    """What the AI read in an old exam (O13)."""

    exam_year: str = Field("", description="The exam's year or session as it says it, e.g. '2024' or 'janvier 2024';"
                                           " '' when it does not say")
    duration_minutes: int | None = Field(None, description="The exam's length as it says it; null when it does not")
    total_points: float | None = Field(None, description="Its points in all as it says them; null when it does not")
    exercises: list[ExamExercise] = Field(default_factory=list)

    def weights(self) -> list[float]:
        """What each exercise weighs in its exam: its points, else its minutes, else 1 each."""
        if any(exercise.points for exercise in self.exercises):
            return [exercise.points or 0.0 for exercise in self.exercises]
        if any(exercise.minutes for exercise in self.exercises):
            return [float(exercise.minutes) for exercise in self.exercises]
        return [1.0] * len(self.exercises)

    @property
    def points(self) -> float | None:
        """Its points in all: as it says them, else its exercises' (None when it gives none)."""
        given = sum(exercise.points or 0 for exercise in self.exercises)
        return self.total_points or given or None

    @property
    def minutes(self) -> int:
        """Its length: as it says it, else its exercises' (0 when nothing says it)."""
        return self.duration_minutes or sum(exercise.minutes for exercise in self.exercises)


def old_exam_schema(studies: Studies = Studies()) -> dict:
    schema = OldExamAnalysis.model_json_schema()
    schema["required"] = list(OldExamAnalysis.model_fields)
    schema["$defs"]["ExamExercise"]["required"] = list(ExamExercise.model_fields)
    _remove_titles(schema)
    return in_material(schema, studies)


def old_exam_instructions(studies: Studies = Studies()) -> str:
    """The rules of an old exam's analysis (the "system prompt")."""
    material = studies.material
    return "\n".join([
        f"You read an old exam of a {material} course{studies.where()}: an exam of a past year, for one student who"
        " prepares this year's exam of the same course.",
        "Rules:",
        "- exercises: every exercise (or question) of the exam, in its order. number: as the exam writes it. title_fr:"
        f" what it asks, in a few words in {material}. points: as the exam or its correction gives them (null when"
        " neither does). kind: calculation (numbers to compute), theory (explain, define, compare), code (write,"
        " complete or read code), qcm (choose among given answers), other. minutes: about how long a student needs"
        " for it in the exam (the exam's length shared out by the points, when it gives a length).",
        "- parts: the numbers of this year's parts of the course (the list given) that the exercise needs, the main"
        " one first; [] when none of them teaches it.",
        "- exam_year, duration_minutes and total_points: as the exam says them ('' or null when it does not).",
        "- Use only what the exam and its correction say. Never invent points or a length.",
        "Answer only with the structured output.",
    ])


def old_exam_text(subject: str, name: str, year: str, parts: list[Part], exam: str, correction: str,
                  max_chars: int) -> str:
    """What the AI reads for an old exam's analysis: this year's parts (numbered), the exam, then its correction (cut
    first when the call is too long)."""
    header = "\n".join([f"Course: {subject}", f"Old exam: {name}" + (f" ({year})" if year else ""), "",
                        "This year's parts of the course (number. [lecture] part):", parts_text(parts), "",
                        "=== The old exam ==="])
    room = max(1_000, max_chars - len(header) - 100)
    exam = exam.strip()[:room]
    lines = [header, exam]
    rest = room - len(exam) - 40
    if correction.strip() and rest > 500:
        lines += ["", "=== Its correction ===", correction.strip()[:rest]]
    return "\n".join(lines)


def check_old_exam(data, numbers: dict[int, int]) -> OldExamAnalysis:
    """The AI's JSON checked and tidied: an exercise without a title is dropped, its parts become section ids
    (`numbers`: a part's number in the list sent -> its section id). Raises BadAnswer."""
    try:
        analysis = OldExamAnalysis.model_validate(data)
    except ValidationError as error:
        raise BadAnswer(validation_problem("old exam analysis", error)) from error
    exercises = []
    for exercise in analysis.exercises:
        if not exercise.title_fr.strip():
            continue
        exercise.number, exercise.title_fr = exercise.number.strip()[:12], exercise.title_fr.strip()
        exercise.points = exercise.points if exercise.points is not None and exercise.points > 0 else None
        exercise.minutes = max(0, exercise.minutes)
        exercise.parts = _ids(exercise.parts, numbers)
        exercises.append(exercise)
    if not exercises:
        raise BadAnswer("the old exam's analysis has no exercise")
    analysis.exercises = exercises
    analysis.exam_year = analysis.exam_year.strip()[:40]
    if analysis.duration_minutes is not None and analysis.duration_minutes <= 0:
        analysis.duration_minutes = None
    if analysis.total_points is not None and analysis.total_points <= 0:
        analysis.total_points = None
    return analysis


# ======================================================================================
# 2. A similar exam
# ======================================================================================

class MockExercise(BaseModel):
    """One exercise of a similar exam, with its solution. Saved with `parts` as section ids."""

    number: str = Field(description="Its number, e.g. '1'")
    points: float = Field(description="Its points")
    kind: ExerciseKind
    parts: list[int] = Field(default_factory=list, description="The numbers of the parts (in the list given) it needs")
    statement_fr: str = Field(description="The exercise as the exam would write it, in French, in Markdown")
    statement_translated: str = Field("", description="statement_fr, translated")
    solution_fr: str = Field(description="The solution step by step, in French, in Markdown")
    answer_fr: str = Field(description="The result(s) alone, short")
    check_fr: str = Field(description="How the result was checked: put back into the problem, or the code tried on"
                                      " one input")
    sure: bool = Field(True, description="false when the result may be wrong")


class MockExam(BaseModel):
    """A similar exam (O13): the old exams' form on this year's parts."""

    title_fr: str = Field(description="A short title, e.g. 'Examen blanc'")
    duration_minutes: int = Field(description="Its length in minutes")
    total_points: float = Field(0, description="The sum of the exercises' points")
    exercises: list[MockExercise] = Field(default_factory=list)


def mock_schema(translation: str, studies: Studies = Studies()) -> dict:
    schema = MockExam.model_json_schema()
    schema["required"] = list(MockExam.model_fields)
    exercise = schema["$defs"]["MockExercise"]
    exercise["required"] = [name for name in MockExercise.model_fields if name != "statement_translated"]
    if translation in TRANSLATION_NAMES:
        exercise["required"].append("statement_translated")
    else:
        del exercise["properties"]["statement_translated"]
    _remove_titles(schema)
    return in_material(schema, studies)


def mock_instructions(translation: str, studies: Studies = Studies()) -> str:
    """The rules of a similar exam's call."""
    material = studies.material
    lines = [
        f"You write a new practice exam of a {material} course{studies.where()} for one student whose first language"
        f" is {studies.student}, to prepare this year's exam. The exams are in {material}.",
        "Rules:",
        "- The form of the old exams described: about as many exercises, the same kinds and points per exercise, the"
        " same length (duration_minutes), in the style of the old exam given as a model. New exercises: never one of"
        " the old exam's again, and other values in a calculation.",
        "- Only on this year's parts listed, and only what their lectures teach (their text follows), at the level of"
        " the exam. parts: the numbers of the parts (in the list given) each exercise needs.",
        f"- statement_fr: the exercise as the exam would write it, in {material}, in Markdown, with everything needed"
        " to solve it (the values with their units, the code to read, a QCM's choices).",
        f"- solution_fr: the solution step by step, in {material}, in Markdown, as a good student writes it in the"
        " exam. answer_fr: the result(s) alone, short.",
        "- check_fr: check each result: put it back into the problem (or try the code by hand on one input) and say"
        " what that gives. sure: false when the result may be wrong (say why in check_fr).",
        FORMULA_RULE,
        "- total_points: the sum of the exercises' points.",
    ]
    if translation in TRANSLATION_NAMES:
        lines.append(f"- statement_translated: the {TRANSLATION_NAMES[translation]} translation of statement_fr (the"
                     " solution is not translated).")
    lines.append("- Write French in correct French with its accents." if studies.french else
                 f"- Write {material} correctly, with its accents.")
    lines.append("Answer only with the structured output.")
    return "\n".join(lines)


def form_lines(year: str, analysis: OldExamAnalysis, numbers: dict[int, int],
               other: str = "a part this exam does not cover") -> list[str]:
    """An analyzed old exam's form, as a request describes it (`numbers`: a section id -> its number in the list
    sent; `other`: what a part not in the list is called)."""
    facts = [f"{len(analysis.exercises)} exercises"]
    if analysis.points:
        facts.append(f"{analysis.points:g} points")
    if analysis.minutes:
        facts.append(f"{analysis.minutes} minutes")
    lines = [f"- {year or 'An old exam'}: " + ", ".join(facts)]
    for exercise in analysis.exercises:
        points = f"{exercise.points:g} points, " if exercise.points else ""
        where = [str(numbers[section]) for section in exercise.parts if section in numbers]
        parts = (f"parts {', '.join(where)}" if where else
                 other if exercise.parts else "no part of this year's course")
        lines.append(f"  {exercise.number or '-'}. ({points}{exercise.kind}) {exercise.title_fr} · {parts}")
    return lines


def mock_text(subject: str, exam: str, forms: list[str], parts: list[Part], model: tuple[str, str] | None,
              lectures: list[tuple[str, str]], max_chars: int) -> str:
    """What the AI reads for a similar exam: the old exams' form, the parts the exam covers, one old exam as a model,
    then the covered lectures' text (MOCK_LECTURE_CHARS in all, shared out: a short lecture leaves its rest to the
    others)."""
    lines = [f"Course: {subject}", f"The exam to prepare: {exam}", "", "=== The old exams' form (as analyzed) ===",
             *forms, "", "=== This year's parts the exam covers (number. [lecture] part) ===", parts_text(parts)]
    if model is not None:
        lines += ["", f"=== A model: the old exam {model[0]} ===", model[1].strip()[:MODEL_EXAM_CHARS]]
    room = max(0, min(MOCK_LECTURE_CHARS, max_chars - len("\n".join(lines)) - 200 * (len(lectures) + 1)))
    texts = {}
    for index, (_name, text) in sorted(enumerate(lectures), key=lambda item: len(item[1][1])):
        share = room // max(1, len(lectures) - len(texts))
        texts[index] = text.strip()[:share]
        room -= len(texts[index])
    for index, (name, _text) in enumerate(lectures):
        lines += ["", f"=== Lecture: {name} ===", texts[index]]
    return "\n".join(lines)


def check_mock(data, numbers: dict[int, int]) -> MockExam:
    """The AI's JSON checked and tidied: an exercise without a statement or a solution is dropped, its parts become
    section ids, the points in all are its exercises'. Raises BadAnswer."""
    try:
        exam = MockExam.model_validate(data)
    except ValidationError as error:
        raise BadAnswer(validation_problem("similar exam", error)) from error
    exercises = []
    for exercise in exam.exercises:
        if not exercise.statement_fr.strip() or not exercise.solution_fr.strip():
            continue
        exercise.points = max(0.0, exercise.points)
        exercise.parts = _ids(exercise.parts, numbers)
        for name in ("number", "statement_fr", "statement_translated", "solution_fr", "answer_fr", "check_fr"):
            setattr(exercise, name, getattr(exercise, name).strip())
        exercises.append(exercise)
    if not exercises:
        raise BadAnswer("the similar exam has no exercise")
    for position, exercise in enumerate(exercises, start=1):
        exercise.number = exercise.number or str(position)
    exam.exercises = exercises
    exam.total_points = sum(exercise.points for exercise in exercises)
    exam.duration_minutes = max(0, exam.duration_minutes)
    exam.title_fr = exam.title_fr.strip()
    return exam


# ======================================================================================
# 3. O14: exercises like the exam, and a série's hint and solution
# ======================================================================================

EXERCISES_ANSWER_TOKENS = 3_500   # 2 to 4 exercises with their hints and solutions
SERIE_ANSWER_TOKENS = 5_000       # every exercise of a série
EXERCISES_LECTURE_CHARS = 60_000  # the lecture's text an exercises' request reads at most
MODEL_CHARS = 12_000              # ... and its model (an old exam or a série)
MAX_KNOWN_EXERCISES = 30          # "More exercises": the ones made before that the AI sees, to write others


class PracticeExercise(BaseModel):
    """O14: one exercise to practise, with a hint, its solution and its check. Saved with `parts` as section ids."""

    number: str = Field(description="Its number ('1', '2'...; for a série: its exercise's number as the série writes"
                                    " it)")
    kind: ExerciseKind
    parts: list[int] = Field(default_factory=list, description="The numbers of the lecture's sections it needs")
    statement_fr: str = Field(description="The exercise in French, in Markdown (for a série: what it asks, in short)")
    statement_translated: str = Field("", description="statement_fr, translated")
    hint_fr: str = Field(description="A hint in French that helps start without giving the solution")
    hint_translated: str = Field("", description="hint_fr, translated")
    solution_fr: str = Field(description="The solution step by step, in French, in Markdown")
    answer_fr: str = Field(description="The result(s) alone, short")
    check_fr: str = Field(description="How the result was checked: put back into the problem, or the code tried on"
                                      " one input")
    sure: bool = Field(True, description="false when the result may be wrong")


class ExerciseSet(BaseModel):
    exercises: list[PracticeExercise] = Field(default_factory=list)


def exercises_schema(translation: str, studies: Studies = Studies()) -> dict:
    schema = ExerciseSet.model_json_schema()
    schema["required"] = ["exercises"]
    exercise = schema["$defs"]["PracticeExercise"]
    translated = ("statement_translated", "hint_translated")
    exercise["required"] = [name for name in PracticeExercise.model_fields if name not in translated]
    for name in translated:
        if translation in TRANSLATION_NAMES:
            exercise["required"].append(name)
        else:
            del exercise["properties"][name]
    _remove_titles(schema)
    return in_material(schema, studies)


def _solution_rules(material: str, translation: str, french: bool) -> list[str]:
    """The rules a hint, a solution and its check follow (O14's conditions, the user's of 2026-11-26)."""
    lines = [
        f"- hint_fr: one or two sentences in {material} that help to start (the idea, the law or the step to use),"
        " never the solution.",
        f"- solution_fr: the solution step by step, in {material}, in Markdown, as a good student writes it in the"
        " exam. answer_fr: the result(s) alone, short.",
        "- check_fr: check each result: put it back into the problem (or try the code by hand on one input) and say"
        " what that gives. sure: false when the result may be wrong (say why in check_fr).",
        FORMULA_RULE,
    ]
    if translation in TRANSLATION_NAMES:
        lines.append(f"- statement_translated and hint_translated: the {TRANSLATION_NAMES[translation]} translation"
                     " of statement_fr and of hint_fr (the solution is not translated).")
    lines.append("- Write French in correct French with its accents." if french else
                 f"- Write {material} correctly, with its accents.")
    return lines


def exercises_instructions(translation: str, studies: Studies = Studies()) -> str:
    """The rules of a lecture's exercises like the exam."""
    material = studies.material
    return "\n".join([
        f"You write exercises to practise one lecture of a {material} course{studies.where()} for one student whose"
        f" first language is {studies.student}, in the style of the course's exams. The exams are in {material}.",
        "Rules:",
        "- 2 to 4 new exercises, each on what this lecture teaches and nothing else (its sections are listed), at the"
        " level and in the form of the course's exams: their kinds and points (described when the course has old"
        " exams), the style of the model given (an old exam, else a série of exercises), with numbers and units in a"
        " calculation, code to write or read, the choices of a QCM. Never one of the model's exercises again; other"
        " values in a calculation.",
        "- parts: the numbers of the lecture's sections (in the list given) each exercise needs.",
        f"- statement_fr: the exercise as the exam would write it, in {material}, in Markdown, with everything needed"
        " to solve it.",
        *_solution_rules(material, translation, studies.french),
        "Answer only with the structured output.",
    ])


def serie_instructions(translation: str, studies: Studies = Studies()) -> str:
    """The rules of a série's hint and solution (a série without a corrigé, to practise)."""
    material = studies.material
    return "\n".join([
        f"You help one student whose first language is {studies.student} practise a série of exercises of a"
        f" {material} course{studies.where()} that has no correction. The exams are in {material}.",
        "Rules:",
        "- exercises: every exercise of the série, in its order (a part a), b)... of an exercise is in its solution)."
        " number: its number as the série writes it. statement_fr: what it asks, in one or two short sentences, so"
        " the student finds it again in the série.",
        "- Use the série's text and its lecture (when given); never invent values the série does not give.",
        "- parts: the numbers of the lecture's sections (in the list given) each exercise needs; [] when no lecture"
        " is given.",
        *_solution_rules(material, translation, studies.french),
        "Answer only with the structured output.",
    ])


def exercises_text(subject: str, lecture: str, sections: list, text: str, forms: list[str],
                   model: tuple[str, str, str] | None, known: list[str], max_chars: int) -> str:
    """What the AI reads for a lecture's exercises: its sections (numbered), the course's old exams' form, a model
    ((what it is: "old exam" or "série", its name, its text)), the exercises made before ("More exercises"), then the
    lecture's text (at most EXERCISES_LECTURE_CHARS)."""
    lines = [f"Course: {subject}", f"Lecture: {lecture}", "", "Sections of the lecture:"]
    lines += [f"{number}. {title}" for number, title in sections] or ["1. (the whole lecture)"]
    if forms:
        lines += ["", "=== The course's old exams (as analyzed) ===", *forms]
    if model is not None:
        what, name, model_text = model
        lines += ["", f"=== A model: the {what} {name} ===", model_text.strip()[:MODEL_CHARS]]
    if known:
        lines += ["", "=== Exercises the student has already: write NEW ones, different from these ===",
                  *[f"- {statement}" for statement in known[:MAX_KNOWN_EXERCISES]]]
    room = max(1_000, min(EXERCISES_LECTURE_CHARS, max_chars - len("\n".join(lines)) - 100))
    lines += ["", "=== The lecture ===", text.strip()[:room]]
    return "\n".join(lines)


def serie_text(subject: str, name: str, text: str, lecture: tuple[str, list, str] | None, max_chars: int) -> str:
    """What the AI reads for a série's hint and solution: the série, then its lecture ((its name, its sections
    (number, title), its text), cut first)."""
    lines = [f"Course: {subject}", f"Série: {name}", "", "=== The série ===", text.strip()[:max(1_000, max_chars // 2)]]
    if lecture is not None:
        lecture_name, sections, lecture_text = lecture
        lines += ["", f"=== Its lecture: {lecture_name} ===", "Sections of the lecture:"]
        lines += [f"{number}. {title}" for number, title in sections] or ["1. (the whole lecture)"]
        room = max(0, min(EXERCISES_LECTURE_CHARS, max_chars - len("\n".join(lines)) - 100))
        lines += ["", lecture_text.strip()[:room]]
    return "\n".join(lines)


def check_exercises(data, numbers: dict[int, int]) -> list[PracticeExercise]:
    """The AI's JSON checked and tidied: an exercise without a statement, a hint or a solution is dropped, its parts
    become section ids (`numbers`: a section's number in the list sent -> its id). Raises BadAnswer."""
    try:
        found = ExerciseSet.model_validate(data)
    except ValidationError as error:
        raise BadAnswer(validation_problem("exercises", error)) from error
    exercises = []
    for exercise in found.exercises:
        for name in ("number", "statement_fr", "statement_translated", "hint_fr", "hint_translated", "solution_fr",
                     "answer_fr", "check_fr"):
            setattr(exercise, name, getattr(exercise, name).strip())
        if not (exercise.statement_fr and exercise.hint_fr and exercise.solution_fr):
            continue
        exercise.parts = _ids(exercise.parts, numbers)
        exercises.append(exercise)
    if not exercises:
        raise BadAnswer("no exercise in the answer")
    for position, exercise in enumerate(exercises, start=1):
        exercise.number = exercise.number[:12] or str(position)
    return exercises
