"""
O14 (stage 8, the user's conditions of 2026-11-26): a lecture's exercises like the exam, and a série's hint and
solution, kept with what they were modelled on ("More exercises" adds new ones, different from those made before).
Also what decides for them: a lecture's model (its subject's analyzed old exams, else a série of its own), a série's
own corrigé (then no AI: it is opened), and a hand-in of the série still to come (never for work handed in for a
mark: its hint and solution wait for that day). No window here. Only the window's thread uses this file.
"""
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import PurePosixPath

from app import dates_store, old_exams, planner, study_store
from app.exam_help import PracticeExercise

LECTURE = "lecture"   # a lecture's exercises like the exam
SERIE = "serie"       # a série's hint and solution


@dataclass
class Saved:
    """One exercise kept, with the moment of its request and what it was modelled on ("old_exam", "serie", "")."""

    id: int
    exercise: PracticeExercise
    made_at: str
    made_from: str = ""


def save(conn: sqlite3.Connection, file_id: int, kind: str, made_from: str, exercises: list[PracticeExercise],
         provider: str, model: str) -> None:
    """A request's exercises join the ones made before (a série's new ones replace its old ones)."""
    stamp = datetime.now().isoformat(timespec="seconds")
    with conn:
        if kind == SERIE:
            conn.execute("DELETE FROM practice_exercises WHERE file_id = ? AND kind = ?", (file_id, kind))
        start = conn.execute("SELECT COALESCE(MAX(position), 0) FROM practice_exercises WHERE file_id = ? AND kind = ?",
                             (file_id, kind)).fetchone()[0]
        conn.executemany(
            "INSERT INTO practice_exercises (file_id, kind, made_from, provider, model, made_at, position, exercise)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(file_id, kind, made_from, provider, model or None, stamp, start + number, exercise.model_dump_json())
             for number, exercise in enumerate(exercises, start=1)])


def exercises_of(conn: sqlite3.Connection, file_id: int, kind: str, provider: str = "") -> list[Saved]:
    """A file's exercises, in the order they were made (the pretend AI's left out with a real one)."""
    found = []
    for row in conn.execute("SELECT * FROM practice_exercises WHERE file_id = ? AND kind = ?"
                            " AND (? = '' OR provider IS NOT 'fake' OR ? = 'fake') ORDER BY position, id",
                            (file_id, kind, provider, provider)):
        try:
            exercise = PracticeExercise.model_validate_json(row["exercise"])
        except ValueError:
            continue
        found.append(Saved(row["id"], exercise, row["made_at"], row["made_from"] or ""))
    return found


def counts(conn: sqlite3.Connection, file_ids: list[int], provider: str = "") -> dict[int, int]:
    """How many exercises like the exam each lecture has (the exam page lists them)."""
    if not file_ids:
        return {}
    marks = ",".join("?" * len(file_ids))
    return {row[0]: row[1] for row in conn.execute(
        f"SELECT file_id, COUNT(*) FROM practice_exercises WHERE kind = '{LECTURE}' AND file_id IN ({marks})"
        " AND (? = '' OR provider IS NOT 'fake' OR ? = 'fake') GROUP BY file_id", (*file_ids, provider, provider))}


def model_of(conn: sqlite3.Connection, row, provider: str = "") -> tuple[str, sqlite3.Row, list] | None:
    """What a lecture's exercises are modelled on (the user's plan: its subject's old exams, else its séries):
    ("old_exam", the newest analyzed old exam's file, every analyzed old exam), else ("serie", a série of its own
    lecture card, else of its week, []), else None."""
    analyzed = [exam for exam in old_exams.old_exams_of(conn, row["subject"], provider)[0] if exam.analysis is not None]
    if analyzed:
        return "old_exam", analyzed[0].row, analyzed
    rows = study_store.documents(conn, row["subject"])
    unit = study_store.unit_folder(row["rel_path"])
    week = [other for other in rows if unit and study_store.unit_folder(other["rel_path"]) == unit]
    cards, _others = study_store.lecture_cards(week, study_store.unit_label(unit)) if week else ([], [])
    own = next((card.exercises for card in cards if card.lecture is not None and card.lecture["id"] == row["id"]), [])
    serie = next((other for other in own + week if other["document_type"] == "serie"), None)
    return ("serie", serie, []) if serie is not None else None


def lecture_of(conn: sqlite3.Connection, row) -> sqlite3.Row | None:
    """A série's lecture: the one whose card on the subject page holds it (N1: by its number, or the week's only
    lecture), else None."""
    unit = study_store.unit_folder(row["rel_path"])
    if not unit:
        return None
    week = [other for other in study_store.documents(conn, row["subject"])
            if study_store.unit_folder(other["rel_path"]) == unit]
    cards, _others = study_store.lecture_cards(week, study_store.unit_label(unit))
    return next((card.lecture for card in cards if card.lecture is not None
                 and any(exercise["id"] == row["id"] for exercise in card.exercises)), None)


def correction_of(conn: sqlite3.Connection, row) -> sqlite3.Row | None:
    """A série's own corrigé: in its folder, the one with its name and a correction's word ("TCH_E1_SOL" of
    "TCH_E1"); else in its week, the one with its number ("Corrigé série 2" of "Série 2"), else one whose name holds
    every word of the série's, or the other way round (in another folder, the batch of stage 8: "Semaine A1 - Corrigé
    : … codage binaire" of "A1 - Codage binaire", "Corrigé des exercices Flowgorithm" of "Décomposition et
    schématisation (Flowgorithm)")."""
    rows = [other for other in study_store.documents(conn, row["subject"]) if other["document_type"] == "corrige"
            and not study_store.in_old_exams(other["rel_path"])]
    folder = PurePosixPath(row["rel_path"]).parent
    same = [other for other in rows if PurePosixPath(other["rel_path"]).parent == folder
            and old_exams.name_base(other["rel_path"]) == old_exams.name_base(row["rel_path"])]
    if same:
        return same[0]
    unit = study_store.unit_folder(row["rel_path"])
    if not unit:
        return None
    label = study_store.unit_label(unit)
    week = [other for other in rows if study_store.unit_folder(other["rel_path"]) == unit]
    number = study_store.chapter_number(study_store.name_of(row), label)
    if number:
        found = next((other for other in week
                      if study_store.chapter_number(study_store.name_of(other), label) == number), None)
        if found is not None:
            return found
    own = name_words(study_store.name_of(row), label)
    for other in week:
        theirs = name_words(study_store.name_of(other), label)
        if own and theirs and (own <= theirs or theirs <= own):
            return other
    return None


# Words that do not say which série it is (compared without accents, in small letters).
COMMON_WORDS = {"serie", "series", "exercice", "exercices", "corrige", "corriges", "correction", "solution",
                "solutions", "semaine", "week", "avec", "pour", "dans", "les", "des", "une"}


def name_words(name: str, unit: str = "") -> set[str]:
    """A name's own words: no accents, small letters, of 3 letters or more, without the week's code or the words
    every série or corrigé has."""
    plain = old_exams.name_base(name.replace("/", " ") + ".x")
    skip = COMMON_WORDS | {unit.casefold()}
    return {word for word in plain.split() if len(word) >= 3 and word not in skip and not word.isdigit()}


def hand_in(conn: sqlite3.Connection, row, today: date) -> dates_store.Item | None:
    """The série's next hand-in still to come (a date of the Deadlines page or an activity found in it), when it has
    one: work handed in for a mark gets no hint and no solution before that day (the user's condition)."""
    coming = [item for item in planner.hand_in_items(conn, row["subject_id"])
              if item.due_date and item.due_date >= today.isoformat() and not item.done
              and any(source.file_id == row["id"] for source in item.sources)]
    return min(coming, key=lambda item: item.due_date) if coming else None


def known_statements(saved: list[Saved]) -> list[str]:
    """"More exercises": the exercises made before, their statements' start (the AI writes other ones)."""
    return [" ".join(item.exercise.statement_fr.split())[:200] for item in saved]
