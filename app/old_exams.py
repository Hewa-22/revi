"""
O13 (stage 8): a subject's old exams: the ones you add ("Add old exams…" copies them into the subject's folder
"Anciens examens\\<year>", where no download writes) and the ones the analysis calls "ancien examen", each with its
year and its correction. Their analysis by the AI (app/exam_help.py), what they ask over the years and against this
year's course (counted here: free, no AI), and the similar exams with your points.
No window here (the exam page shows it all). Only the window's thread uses this file.
"""
import json
import re
import shutil
import sqlite3
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from app import db, study_store
from app.exam_help import MockExam, OldExamAnalysis, Part
from app.study_store import OLD_EXAMS_FOLDER, in_old_exams

# A correction's name: "Examen 2024 - corrigé.pdf", "TCH_E1_SOL.pdf", "Solutions 2023.pdf" (a word of its own).
CORRECTION = re.compile(r"(?<![^\W_])(corrig[ée]s?|corrections?|solutions?|sol|l[öo]sungs?|loesungs?)(?![^\W_])",
                        re.IGNORECASE)
YEAR = re.compile(r"(?<!\d)(?:19|20)\d\d(?!\d)")
CORRECTION_NAME = " - corrigé"   # what "Add old exams…" adds to the exam's own name for its correction
NOT_IN_NAMES = re.compile(r'[<>:"/\\|?*\x00-\x1f]')   # what Windows refuses in a folder's name


# ----- the files -----

def is_correction(rel_path: str) -> bool:
    """A file whose name says it is a correction (a word of its own: "corrigé", "solution", "SOL"...)."""
    return bool(CORRECTION.search(unicodedata.normalize("NFC", PurePosixPath(rel_path).stem)))


def folder_type(rel_path: str) -> str | None:
    """A file in "Anciens examens" is an old exam, or its correction when its name says so; None elsewhere (the
    analysis decides)."""
    if not in_old_exams(rel_path):
        return None
    return "corrige" if is_correction(rel_path) else "ancien_examen"


def is_old_exam(row) -> bool:
    """An old exam (not its correction): one of "Anciens examens", or one the analysis calls "ancien examen"."""
    kind = folder_type(row["rel_path"])
    return kind == "ancien_examen" if kind else row["document_type"] == "ancien_examen"


def is_exam_correction(row) -> bool:
    """A correction: one of "Anciens examens" named so, or one the analysis calls "corrigé" (a série's too)."""
    kind = folder_type(row["rel_path"])
    return kind == "corrige" if kind else row["document_type"] == "corrige"


def year_of(rel_path: str) -> str:
    """An old exam's year: its folder in "Anciens examens" ("2024", "2023-24", "Janvier 2024"), else a year in its
    name, else ""."""
    path = PurePosixPath(rel_path)
    if in_old_exams(rel_path) and len(path.parts) > 3 and YEAR.search(path.parts[2]):
        return path.parts[2]
    found = YEAR.findall(path.stem)
    return found[-1] if found else ""


def _year_number(year: str) -> int:
    found = YEAR.findall(year or "")
    return int(found[-1]) if found else 0


def name_base(rel_path: str) -> str:
    """A file's name to compare an exam with its correction: no extension, no correction word, no accents, the
    separators as spaces, small letters."""
    stem = CORRECTION.sub(" ", unicodedata.normalize("NFC", PurePosixPath(rel_path).stem))
    stem = "".join(char for char in unicodedata.normalize("NFKD", stem) if not unicodedata.combining(char))
    return " ".join(re.sub(r"[\W_]+", " ", stem).casefold().split())


def pair(exams: list, corrections: list) -> dict[int, sqlite3.Row]:
    """Which correction belongs to which old exam: in the same folder, the one with the exam's name and a correction's
    word ("Examen 2024 - corrigé"); else, in a folder with one old exam and one correction left, those two."""
    def folder(row) -> str:
        return str(PurePosixPath(row["rel_path"]).parent).casefold()

    paired, taken = {}, set()
    for exam in exams:
        same = [row for row in corrections if row["id"] not in taken and folder(row) == folder(exam)
                and name_base(row["rel_path"]) == name_base(exam["rel_path"])]
        if same:
            paired[exam["id"]] = same[0]
            taken.add(same[0]["id"])
    for place in {folder(exam) for exam in exams}:
        left = [exam for exam in exams if folder(exam) == place and exam["id"] not in paired]
        others = [row for row in corrections if folder(row) == place and row["id"] not in taken]
        if len(left) == 1 and len(others) == 1 and sum(folder(exam) == place for exam in exams) == 1:
            paired[left[0]["id"]] = others[0]
            taken.add(others[0]["id"])
    return paired


@dataclass
class NewOldExam:
    """One old exam the "Add old exams…" window copies in: its file, its year ("" for none), its correction."""

    path: Path
    year: str = ""
    correction: Path | None = None


def year_folder(year: str) -> str:
    """The folder a year goes into (what Windows refuses in a name is left out; "" for none)."""
    return " ".join(NOT_IN_NAMES.sub(" ", year or "").split())[:40].strip(" .")


def add_files(etudes: Path, subject: str, items: list[NewOldExam]) -> list[str]:
    """"Add old exams…": each exam (and its correction) copied into <subject>/Anciens examens/<year>; the original
    stays where it was. A name taken already gets a number; an exam whose name says "corrigé" or "solution" loses that
    word (in that folder such a name is a correction). Returns the paths made, below Etudes."""
    made = []
    for item in items:
        folder = etudes / subject / OLD_EXAMS_FOLDER
        year = year_folder(item.year)
        if year:
            folder = folder / year
        folder.mkdir(parents=True, exist_ok=True)
        stem = " ".join(CORRECTION.sub(" ", item.path.stem).split()).strip(" -_") or "Examen " + (year or "")
        exam = _copy(item.path, folder, stem.strip() + item.path.suffix.lower())
        made.append(exam.relative_to(etudes).as_posix())
        if item.correction is not None:
            name = exam.stem + CORRECTION_NAME + item.correction.suffix.lower()
            made.append(_copy(item.correction, folder, name).relative_to(etudes).as_posix())
    return made


def _copy(source: Path, folder: Path, name: str) -> Path:
    taken = {path.name.casefold() for path in folder.iterdir()}
    target = PurePosixPath(name)
    number = 2
    while target.name.casefold() in taken:
        target = PurePosixPath(f"{PurePosixPath(name).stem} ({number}){PurePosixPath(name).suffix}")
        number += 1
    path = folder / target.name
    shutil.copy2(source, path)
    return path


# ----- a subject's old exams -----

@dataclass
class OldExam:
    """One old exam of a subject: its file, its year, its correction, and its analysis by the AI."""

    row: sqlite3.Row
    year: str = ""
    correction: sqlite3.Row | None = None
    analysis: OldExamAnalysis | None = None
    analyzed_at: str = ""
    changed: bool = False   # the exam or its correction is not the one analyzed (a new version, a correction added)

    @property
    def id(self) -> int:
        return self.row["id"]


def old_exams_of(conn: sqlite3.Connection, subject: str, provider: str = "",
                 rows: list | None = None) -> tuple[list[OldExam], list]:
    """The subject's old exams, the newest year first, and the corrections that belong to none of them (a série's).
    `provider`: the AI used now (the pretend AI's analyses are left out with a real one)."""
    rows = study_store.documents(conn, subject) if rows is None else rows
    exams = [row for row in rows if is_old_exam(row)]
    corrections = [row for row in rows if not is_old_exam(row) and is_exam_correction(row)]
    paired = pair(exams, corrections)
    saved = _analyses(conn, [row["id"] for row in exams], provider)
    found = []
    for row in exams:
        correction = paired.get(row["id"])
        analysis, sha, correction_sha, made_at = saved.get(row["id"], (None, "", "", ""))
        changed = analysis is not None and (sha != row["sha256"] or (correction_sha or "")
                                            != (correction["sha256"] if correction is not None else ""))
        year = year_of(row["rel_path"]) or (analysis.exam_year if analysis is not None else "")
        found.append(OldExam(row, year, correction, analysis, made_at, changed))
    found.sort(key=lambda exam: study_store.natural_key(study_store.name_of(exam.row)))
    found.sort(key=lambda exam: _year_number(exam.year), reverse=True)
    taken = {row["id"] for row in paired.values()}
    return found, [row for row in corrections if row["id"] not in taken]


def _analyses(conn: sqlite3.Connection, file_ids: list[int], provider: str) -> dict[int, tuple]:
    if not file_ids:
        return {}
    marks = ",".join("?" * len(file_ids))
    found = {}
    for row in conn.execute(
            f"SELECT * FROM old_exam_analyses WHERE file_id IN ({marks})"
            " AND (? = '' OR provider IS NOT 'fake' OR ? = 'fake')", (*file_ids, provider, provider)):
        try:
            analysis = OldExamAnalysis.model_validate_json(row["answer"])
        except ValueError:
            continue
        found[row["file_id"]] = (analysis, row["sha256"], row["correction_sha"], row["made_at"])
    return found


def save_analysis(conn: sqlite3.Connection, file_id: int, sha256: str, correction_sha: str, provider: str, model: str,
                  analysis: OldExamAnalysis) -> None:
    """An old exam's analysis (its parts as section ids); a new one replaces the one before."""
    with conn:
        conn.execute("INSERT OR REPLACE INTO old_exam_analyses (file_id, sha256, correction_sha, provider, model,"
                     " answer, made_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (file_id, sha256, correction_sha or None, provider, model or None, analysis.model_dump_json(),
                      db.now_stamp()))


def parts_of(conn: sqlite3.Connection, subject: str, rows: list | None = None) -> list[Part]:
    """This year's parts of the subject's lectures (the parts to study, in course order), numbered from 1. `rows`: only
    these documents."""
    rows = study_store.documents(conn, subject) if rows is None else rows
    parts = []
    for row in rows:
        if row["document_type"] != "cours":
            continue
        name = study_store.name_of(row)
        for section in study_store.to_study(study_store.sections_of(conn, row["id"])):
            parts.append(Part(len(parts) + 1, section["id"], row["id"], name, section["title_fr"]))
    return parts


# ----- what they ask (free: counted here) -----

@dataclass
class Form:
    """An analyzed old exam's form: its exercises, points and length, and each kind's share of it (the most first)."""

    exam: OldExam
    exercises: int
    points: float | None
    minutes: int
    kinds: dict[str, float]


@dataclass
class Asked:
    """A lecture an exam covers, by how much the old exams ask it: its share of their weight (0 to 1), in how many."""

    row: sqlite3.Row
    share: float
    exams: int


@dataclass
class Comparison:
    """What the old exams ask, over the years and against this year's lectures that an exam covers."""

    forms: list[Form] = field(default_factory=list)
    asked: list[Asked] = field(default_factory=list)       # the covered lectures they ask, the most first
    every_time: list[Asked] = field(default_factory=list)  # ... asked in every old exam (two of them or more)
    never: list = field(default_factory=list)              # the covered lectures no old exam asks (new this year?)
    outside: int = 0          # exercises that need no part of this year's course (or none the app knows yet)
    older: bool = False       # a covered lecture was found after an analysis: "Analyze again" counts it too


def lecture_weights(conn: sqlite3.Connection, exams: list[OldExam]) -> tuple[dict[int, float], dict[int, int], int]:
    """How much the analyzed old exams ask each lecture (each exam weighs 1 in all, shared out by its exercises'
    points, an exercise's share split among its lectures); in how many exams each lecture is asked; the exercises
    that need no part of this year's course."""
    analyzed = [exam for exam in exams if exam.analysis is not None]
    sections = sorted({section for exam in analyzed for exercise in exam.analysis.exercises
                       for section in exercise.parts})
    lecture_of = {}
    if sections:
        marks = ",".join("?" * len(sections))
        lecture_of = {row["id"]: row["file_id"] for row in conn.execute(
            f"SELECT id, file_id FROM sections WHERE status = 'ok' AND id IN ({marks})", sections)}
    weights: dict[int, float] = {}
    counts: dict[int, int] = {}
    outside = 0
    for exam in analyzed:
        shares = exam.analysis.weights()
        total = sum(shares) or 1.0
        seen = set()
        for exercise, share in zip(exam.analysis.exercises, shares):
            lectures = list(dict.fromkeys(lecture_of[section] for section in exercise.parts if section in lecture_of))
            if not lectures:
                outside += 1
            for lecture in lectures:
                weights[lecture] = weights.get(lecture, 0.0) + share / total / len(lectures)
            seen.update(lectures)
        for lecture in seen:
            counts[lecture] = counts.get(lecture, 0) + 1
    return weights, counts, outside


def form_of(exam: OldExam) -> Form:
    analysis = exam.analysis
    shares = analysis.weights()
    total = sum(shares) or 1.0
    kinds: dict[str, float] = {}
    for exercise, share in zip(analysis.exercises, shares):
        kinds[exercise.kind] = kinds.get(exercise.kind, 0.0) + share / total
    return Form(exam, len(analysis.exercises), analysis.points, analysis.minutes,
                dict(sorted(kinds.items(), key=lambda item: -item[1])))


def compare(conn: sqlite3.Connection, exams: list[OldExam], covered: list) -> Comparison:
    """What the analyzed old exams ask, against the lectures an exam covers (`covered`: their rows)."""
    analyzed = [exam for exam in exams if exam.analysis is not None]
    if not analyzed:
        return Comparison()
    weights, counts, outside = lecture_weights(conn, analyzed)
    total = sum(weights.get(row["id"], 0.0) for row in covered)
    asked = sorted((Asked(row, weights[row["id"]] / total, counts.get(row["id"], 0))
                    for row in covered if weights.get(row["id"])), key=lambda item: -item.share)
    every = [item for item in asked if len(analyzed) >= 2 and item.exams == len(analyzed)]
    oldest = min(exam.analyzed_at for exam in analyzed)
    return Comparison([form_of(exam) for exam in analyzed], asked, every,
                      [row for row in covered if not weights.get(row["id"])], outside,
                      any(row["first_seen"] > oldest for row in covered))


# ----- the similar exams -----

@dataclass
class Mock:
    """A similar exam made for an exam, with your points per exercise ({its number: points})."""

    id: int
    exam: MockExam
    points: dict[str, float]
    made_at: str
    provider: str = ""

    @property
    def scored(self) -> float | None:
        """Your points in all (None before you typed any)."""
        return sum(self.points.values()) if self.points else None


def save_mock(conn: sqlite3.Connection, key: tuple, exam: MockExam, provider: str, model: str) -> int:
    """A new similar exam for this exam (`key`: planner.exam_key, (subject id, day, kind))."""
    subject_id, due_date, kind = key
    with conn:
        return conn.execute(
            "INSERT INTO mock_exams (subject_id, due_date, kind, provider, model, exam, made_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (subject_id, due_date, kind, provider, model or None, exam.model_dump_json(), db.now_stamp())).lastrowid


def _mock(row) -> Mock | None:
    try:
        exam = MockExam.model_validate_json(row["exam"])
        points = {str(number): float(value) for number, value in json.loads(row["points"] or "{}").items()}
    except (ValueError, TypeError, AttributeError):
        return None
    return Mock(row["id"], exam, points, row["made_at"], row["provider"])


def mocks_of(conn: sqlite3.Connection, key: tuple, provider: str = "") -> list[Mock]:
    """The similar exams made for this exam, the newest first (the pretend AI's left out with a real one)."""
    rows = conn.execute("SELECT * FROM mock_exams WHERE subject_id = ? AND due_date = ? AND kind = ?"
                        " AND (? = '' OR provider IS NOT 'fake' OR ? = 'fake') ORDER BY made_at DESC, id DESC",
                        (*key, provider, provider)).fetchall()
    return [mock for mock in map(_mock, rows) if mock is not None]


def mock_exam(conn: sqlite3.Connection, mock_id: int) -> Mock | None:
    row = conn.execute("SELECT * FROM mock_exams WHERE id = ?", (mock_id,)).fetchone()
    return _mock(row) if row is not None else None


def save_points(conn: sqlite3.Connection, mock_id: int, points: dict[str, float]) -> None:
    """Your points per exercise of a similar exam (an exercise you emptied is left out)."""
    with conn:
        conn.execute("UPDATE mock_exams SET points = ?, tried_at = ? WHERE id = ?",
                     (json.dumps({str(number): value for number, value in points.items()}), db.now_stamp(), mock_id))


def weak_parts(mock: Mock) -> list[int]:
    """The parts (section ids) of the exercises where you got less than half their points: the user's answer, they
    become "Hard"."""
    found = []
    for exercise in mock.exam.exercises:
        mine = mock.points.get(exercise.number)
        if mine is not None and exercise.points and mine < exercise.points / 2:
            found += [section for section in exercise.parts if section not in found]
    return found
