"""
Remembers the study view's data in the database (Stage 8): study packs, explanations and the page
you reached in the reader. Also finds the documents of a subject, with their sections.
Only the window's thread uses this file.
"""
import functools
import json
import logging
import re
import sqlite3
import unicodedata
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from app import db, display_name
from app.analysis import plain
from app.study import PARTS, StudyPack, has, products_of
from app.web.crawler import OTHER_FOLDERS, OTHER_SITES, SITE_FOLDER
from app.web.moodle import FOLDER as CYBERLEARN_FOLDER

logger = logging.getLogger(__name__)

# The kind of each document type (from the analysis): what it is for when you study.
GROUP_OF_TYPE = {
    "cours": "lectures",
    "serie": "exercises", "tp": "exercises", "enonce": "exercises", "corrige": "exercises",
    "ancien_examen": "exams",
    "planning": "info", "reglement": "info", "autre": "info",
}
# The groups of a subject page after its weeks, in this order. "info" (pages with nothing to
# study: plannings, rules...) is closed until you open it.
GROUPS = ("lectures", "exercises", "exams", "info", "waiting")
STUDY_GROUPS = ("lectures", "exercises", "exams")
# O13: the folder "Add old exams…" copies into (<subject>/Anciens examens/<year>); no download writes there.
OLD_EXAMS_FOLDER = "Anciens examens"


@functools.lru_cache(maxsize=4096)   # C2a: the plan asks it thousands of times
def in_old_exams(rel_path: str) -> bool:
    """O13: a file of a subject's "Anciens examens" folder (an old exam or its correction)."""
    parts = PurePosixPath(rel_path).parts
    return len(parts) >= 3 and parts[1].casefold() == OLD_EXAMS_FOLDER.casefold()


@dataclass
class PageGroup:
    """One group of a subject page."""

    kind: str                              # "unit" (a week: A01...), or one of GROUPS
    rows: list = field(default_factory=list)
    label: str = ""                        # a unit's name: "A01"
    overview: object = None                # a unit's own page (its week page)

    @property
    def key(self) -> str:
        """A name for the group that stays the same when the page is rebuilt: "unit:A01", or its kind."""
        return f"unit:{self.label}" if self.kind == "unit" else self.kind


def page_groups(rows: list) -> list[PageGroup]:
    """How a subject page shows its documents. First the units of the course: a folder (of the
    website, or of the subject) with something to study and at least 2 documents, for example
    a01 = "A01" with its lectures and TPs. The unit's own page (its week page) is not a card: it
    is a button of the unit. Then the other documents by kind; the pages with nothing to study
    come last, in "Course information"."""
    folders: dict[str, list] = {}
    for row in rows:
        folder = unit_folder(row["rel_path"])
        if folder:
            folders.setdefault(folder, []).append(row)
    groups, used = [], set()
    for folder in sorted(folders, key=natural_key):
        items = folders[folder]
        if len(items) < 2 or not any(group_of(row) in STUDY_GROUPS for row in items):
            continue  # not a unit: its pages go to the other groups
        overview = next((row for row in items if _is_overview(row)), None)
        cards = sorted((row for row in items if row is not overview),
                       key=lambda row: (GROUPS.index(group_of(row)), natural_key(row["rel_path"])))
        groups.append(PageGroup("unit", cards, unit_label(folder), overview))
        used.update(row["id"] for row in items)
    rest = [row for row in rows if row["id"] not in used]
    for kind in GROUPS:
        items = [row for row in rest if group_of(row) == kind]
        if items:
            groups.append(PageGroup(kind, items))
    return groups


@dataclass
class LectureCard:
    """N1: a card of an opened week: a lecture with the exercises that belong to it, or (no lecture) the week's other
    exercises."""

    lecture: object = None
    exercises: list = field(default_factory=list)


# N1: a lecture's or an exercise's own number comes after one of these words ("Série 2", "Chapitre 9", "Cours A5.1").
CHAPTER_NUMBER = re.compile(r"\b(?:cours|chapitre|chap|chapter|lecture|le[cç]on|s[ée]rie|exercices?|corrig[ée]s?)\.?"
                            r"\s*[a-z]?(\d+(?:\.\d+)?)\b", re.IGNORECASE)


def chapter_number(name: str, unit: str = "") -> str:
    """N1: the number a name gives after "Cours", "Chapitre", "Série"... ("Série 02 - Corrigé" -> "2"), or "". The
    week's own number is no one's: in week A01, "Cours A01 - DNS" has none."""
    match = CHAPTER_NUMBER.search(name or "")
    if not match:
        return ""
    number = ".".join(str(int(part)) for part in match.group(1).split("."))
    own = re.search(r"\d+", unit or "")
    return "" if own and number == str(int(own.group())) else number


def lecture_cards(rows: list, unit: str = "") -> tuple[list[LectureCard], list]:
    """N1 (the user's answer of 2026-11-26): a week's lectures, each with its exercises. An exercise whose number is a
    lecture's goes into the first lecture with that number; a week with one lecture holds all its exercises; the
    others go into one more card (no lecture). Returns the cards and the week's other files (pages, old exams, files
    not analyzed), each a card of its own; a week without a lecture has no such cards: its exercises are other files."""
    lectures = [row for row in rows if group_of(row) == "lectures"]
    exercises = [row for row in rows if group_of(row) == "exercises"]
    others = [row for row in rows if group_of(row) not in ("lectures", "exercises")]
    if not lectures:
        return [], exercises + others
    cards = [LectureCard(row) for row in lectures]
    if len(cards) == 1:
        cards[0].exercises = exercises
        return cards, others
    numbers = [chapter_number(name_of(row), unit) for row in lectures]
    rest = LectureCard(None)
    for row in exercises:
        number = chapter_number(name_of(row), unit)
        (cards[numbers.index(number)] if number and number in numbers else rest).exercises.append(row)
    return cards + ([rest] if rest.exercises else []), others


def _inside(rel_path: str) -> tuple:
    """The parts of a path below the subject, and below "Site web" (a downloaded website) or
    "Cyberlearn" (a downloaded course: its own sections become the groups, G1)."""
    parts = PurePosixPath(rel_path).parts[1:]
    return parts[1:] if parts and parts[0] in (SITE_FOLDER, CYBERLEARN_FOLDER) else parts


def unit_folder(rel_path: str) -> str:
    """The folder that may be a unit of the course ("a01"), or "" for a file at the top.
    Files downloaded from elsewhere ("Autres sites", "Autres dossiers") and the old exams (O13) are never in a unit."""
    parts = _inside(rel_path)
    if len(parts) < 2 or parts[0] in (OTHER_SITES, OTHER_FOLDERS) or in_old_exams(rel_path):
        return ""
    return parts[0]


def _is_overview(row) -> bool:
    """A unit's own page: right inside its folder, a planning page or its index.html."""
    parts = _inside(row["rel_path"])
    return len(parts) == 2 and (row["document_type"] == "planning" or parts[1].lower() in ("index.html", "index.htm"))


def unit_label(folder: str) -> str:
    """'a01' -> 'A01', 'semaine-3' -> 'Semaine 3'."""
    match = re.fullmatch(r"([A-Za-z]{1,3})[-_ ]?(\d+)", folder)
    if match:
        return match.group(1).upper() + match.group(2)
    return folder.replace("-", " ").replace("_", " ").strip().capitalize()


# N1: "Semaine a1" (Programming's folders) is a week too, named "A1" on its card.
WEEK_NAME = re.compile(r"(?:(?:semaine|week|sem)\s*[a-z]?|[aswk])\s*\d+", re.IGNORECASE)
WEEK_CODE = re.compile(r"(?:semaine|week|sem)\s*([a-z])\s*(\d+)", re.IGNORECASE)


def units_are_weeks(labels: list[str]) -> bool:
    """J5: weeks when every unit's name is a week's ("A01", "S3", "W2", "Semaine 3", "Semaine a1"); else the page says
    "Parts" ("C1 base, appareils et composants", "Chapitre 2")."""
    return all(WEEK_NAME.fullmatch(label) for label in labels)


def short_unit_label(label: str) -> str:
    """J4: the name on a week's card: the code a long name starts with ("C1 base, appareils…" -> "C1"), a week's own
    code ("Semaine a1" -> "A1"), else the name itself (the card shortens it with "…")."""
    week = WEEK_CODE.fullmatch(label)
    if week:
        return week.group(1).upper() + week.group(2)
    match = re.match(r"([A-Za-z]{1,3})[-_ ]?(\d+)\b", label)
    return match.group(1).upper() + match.group(2) if match and len(label) > match.end() else label


def documents(conn: sqlite3.Connection, subject: str, file_ids: list[int] | None = None) -> list[sqlite3.Row]:
    """The files of one subject, with what the subject and lecture pages show. Missing files are
    left out. Sorted by their place in the folder (the course's own order: a01, a03, a04...),
    with numbers in their natural order (A2 before A10). The AI's names do not always follow it.
    `file_ids` (C2e): only these files (document() reads one row, not its whole subject)."""
    if file_ids is not None and not file_ids:
        return []
    only = f" AND files.id IN ({', '.join('?' for _ in file_ids)})" if file_ids else ""
    rows = conn.execute(
        f"""
        SELECT files.id, files.rel_path, files.sha256, files.event, files.first_seen, files.document_type,
               files.mtime_ns, files.studied_before,
               files.analysis, files.analysis_hash, files.analysis_provider, files.analysis_note,
               files.text_chars, files.text_scanned, files.text_hash,
               {db.FILE_NAME} AS display_name,
               {db.FILE_NAME_TRANSLATED} AS name_translated,
               subjects.id AS subject_id, subjects.name AS subject, COALESCE(subjects.color, 0) AS subject_color,
               (SELECT COUNT(*) FROM sections WHERE sections.file_id = files.id AND sections.status = 'ok'
                  AND sections.for_study = 1) AS section_count,
               (SELECT SUM(est_minutes) FROM sections WHERE sections.file_id = files.id AND sections.status = 'ok'
                  AND sections.for_study = 1) AS minutes,
               (SELECT ROUND(AVG(difficulty)) FROM sections WHERE sections.file_id = files.id AND sections.status = 'ok'
                  AND sections.for_study = 1) AS difficulty,
               {db.FILE_URL} AS url
        FROM files JOIN subjects ON subjects.id = files.subject_id
        WHERE subjects.name = ? AND files.event != 'missing'
        """ + only,
        (subject, *(file_ids or ())),
    ).fetchall()
    return sorted(rows, key=lambda row: natural_key(row["rel_path"]))


def document(conn: sqlite3.Connection, file_id: int) -> sqlite3.Row | None:
    """One file, with the same facts as documents()."""
    row = conn.execute(
        "SELECT subjects.name FROM files JOIN subjects ON subjects.id = files.subject_id WHERE files.id = ?", (file_id,)
    ).fetchone()
    if row is None:
        return None
    return next(iter(documents(conn, row[0], [file_id])), None)


def group_of(row) -> str:
    """The group of a document on its subject page. Files never analyzed have no type yet; O13: the old exams' folder
    is "exams", analyzed or not (its corrections too)."""
    if in_old_exams(row["rel_path"]):
        return "exams"
    if not row["document_type"]:
        return "waiting"
    return GROUP_OF_TYPE.get(row["document_type"], "info")


def sections_of(conn: sqlite3.Connection, file_id: int) -> list[sqlite3.Row]:
    """The sections of one file, in reading order (also the ones not for studying, J6: see to_study())."""
    return conn.execute(
        "SELECT * FROM sections WHERE file_id = ? AND status = 'ok' ORDER BY position, id", (file_id,)
    ).fetchall()


def sections_by_file(conn: sqlite3.Connection, file_ids: list[int]) -> dict[int, list[sqlite3.Row]]:
    """sections_of() of many files in one query (C2a: a whole subject for the plan): {file id: its sections}."""
    found: dict[int, list[sqlite3.Row]] = {file_id: [] for file_id in file_ids}
    if found:
        marks = ", ".join("?" for _ in found)
        for row in conn.execute(f"SELECT * FROM sections WHERE file_id IN ({marks}) AND status = 'ok'"
                                " ORDER BY file_id, position, id", list(found)):
            found[row["file_id"]].append(row)
    return found


def to_study(sections: list) -> list:
    """J6: the sections for studying (the plan, the progress, "Continue")."""
    return [section for section in sections if section["for_study"]]


# J6, the free word rule for sections no one marked (analyzed before J6): the course's organisation, the teacher,
# contact, help. Checked on 2026-11-19 against the 407 real sections: only "Informations pratiques et organisation
# du cours" matched (real lessons like "Introduction à…" or "Objectifs et mise en service d'ARPANET" did not).
NOT_FOR_STUDY = re.compile(
    r"\b(organisation du cours|informations pratiques|enseignants?|professeurs?|contacts?|coordonnees|qui suis-je"
    r"|a propos de moi|remerciements|besoin d'aide|obtenir de l'aide|aide et support|modalites)\b")


def _plain(text: str) -> str:
    """Small letters without accents ("Coordonnées" -> "coordonnees")."""
    return "".join(letter for letter in unicodedata.normalize("NFD", text.casefold())
                   if unicodedata.category(letter) != "Mn")


def mark_not_for_study(conn: sqlite3.Connection) -> int:
    """J6: the free word rule, for the sections no one marked yet (not the AI, not you). Returns how many."""
    found = [(row["id"],) for row in conn.execute(
        "SELECT id, title_fr FROM sections WHERE for_study_by IS NULL AND status = 'ok'")
             if NOT_FOR_STUDY.search(_plain(row["title_fr"] or ""))]
    with conn:
        conn.executemany("UPDATE sections SET for_study = 0, for_study_by = 'rule' WHERE id = ?", found)
    return len(found)


def set_for_study(conn: sqlite3.Connection, section_id: int, for_study: bool) -> None:
    """J6, your button: "Not for studying" / "For studying" (the AI and the rule never change it again)."""
    with conn:
        conn.execute("UPDATE sections SET for_study = ?, for_study_by = 'you' WHERE id = ?", (int(for_study), section_id))


def name_of(row) -> str:
    """The name shown for a document: yours, the AI's, the free guess, else the cleaned file name."""
    path = PurePosixPath(row["rel_path"])
    return row["display_name"] or display_name.clean_file_name(path.stem, path.parts[0])


def words(value) -> list[str]:
    """The search words of a section (stored as a JSON list)."""
    try:
        found = json.loads(value or "[]")
    except ValueError:
        return []
    return [str(word) for word in found if str(word).strip()]


def useful_translation(original: str, translated: str | None) -> str:
    """The translation, or "" when it only repeats the original ("A03 - Linux" twice)."""
    if not translated or " ".join(translated.split()).lower() == " ".join((original or "").split()).lower():
        return ""
    return translated


def natural_key(text: str) -> list:
    """'A10' -> ['a', 10, ''] so that A2 comes before A10."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", text)]


# ----- study packs -----

def pack_status(conn: sqlite3.Connection, sha256: str, provider_name: str) -> str:
    """"ready", "later" (you answered Later), or "" (never asked).
    The pretend AI's packs do not count when a real AI is used (like its analyses)."""
    row = conn.execute("SELECT status, provider FROM study_packs WHERE sha256 = ?", (sha256,)).fetchone()
    return _status_of(row, provider_name)


def pack_statuses(conn: sqlite3.Connection, sha256s: list[str], provider_name: str) -> dict[str, str]:
    """pack_status() of many contents in one query (C2e: a subject page's lectures): {sha256: status}."""
    found = {sha256: "" for sha256 in sha256s}
    if found:
        marks = ", ".join("?" for _ in found)
        for row in conn.execute(f"SELECT sha256, status, provider FROM study_packs WHERE sha256 IN ({marks})",
                                list(found)):
            found[row["sha256"]] = _status_of(row, provider_name)
    return found


def _status_of(row, provider_name: str) -> str:
    if row is None or (row["status"] == "ready" and row["provider"] == "fake" and provider_name != "fake"):
        return ""
    return row["status"]


def pack_for(conn: sqlite3.Connection, sha256: str, provider_name: str) -> StudyPack | None:
    """The ready study pack of this content, or None."""
    if pack_status(conn, sha256, provider_name) != "ready":
        return None
    row = conn.execute("SELECT pack FROM study_packs WHERE sha256 = ?", (sha256,)).fetchone()
    return StudyPack.model_validate_json(row["pack"])


def save_pack(conn: sqlite3.Connection, sha256: str, pack: StudyPack, provider_name: str, model: str,
              parts: list[str] | None = None) -> None:
    """R4e: `parts` are the products made now (None: all of them): each keeps the AI that made it."""
    makers = pack_makers(conn, sha256)
    for part in parts if parts is not None else PARTS:
        makers[part] = (provider_name, model or "")
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO study_packs (sha256, status, pack, provider, model, made_at, makers)"
            " VALUES (?, 'ready', ?, ?, ?, ?, ?)",
            (sha256, pack.model_dump_json(), provider_name, model or None, _now(),
             json.dumps({part: list(maker) for part, maker in makers.items()})),
        )


def pack_makers(conn: sqlite3.Connection, sha256: str) -> dict[str, tuple[str, str]]:
    """R4e: which AI made each product of a study pack ({product: (AI, model)}); a pack made before R4: its own AI
    for every product it has."""
    row = conn.execute("SELECT pack, provider, model, makers FROM study_packs WHERE sha256 = ? AND status = 'ready'",
                       (sha256,)).fetchone()
    if row is None:
        return {}
    try:
        saved = json.loads(row["makers"] or "{}")
    except ValueError:
        saved = {}
    if isinstance(saved, dict) and saved:
        return {part: (str(maker[0]), str(maker[1] or "")) for part, maker in saved.items()
                if isinstance(maker, list) and len(maker) == 2}
    pack = StudyPack.model_validate_json(row["pack"]) if row["pack"] else None
    return {part: (row["provider"] or "", row["model"] or "") for part in PARTS if has(pack, part)}


def makers_of(conn: sqlite3.Connection, table: str, section_ids: list[int]) -> dict[int, dict[str, tuple[str, str]]]:
    """R4e: which AI made each explanation (`table` "explanations") or part summary ("section_summaries"):
    {section id: {language: (AI, model)}}."""
    assert table in ("explanations", "section_summaries")
    found: dict[int, dict[str, tuple[str, str]]] = {}
    if not section_ids:
        return found
    marks = ", ".join("?" for _ in section_ids)
    for row in conn.execute(f"SELECT section_id, language, provider, model FROM {table} WHERE section_id IN ({marks})",
                            list(section_ids)):
        found.setdefault(row["section_id"], {})[row["language"]] = (row["provider"] or "", row["model"] or "")
    return found


def ask_later(conn: sqlite3.Connection, sha256: str) -> None:
    """You answered "Later": the app does not ask again by itself for this content."""
    with conn:
        conn.execute("INSERT OR IGNORE INTO study_packs (sha256, status, made_at) VALUES (?, 'later', ?)", (sha256, _now()))


# ----- explanations -----

def explanation_for(conn: sqlite3.Connection, section_id: int, language: str, provider_name: str) -> str | None:
    """The saved explanation of a section in this language, or None."""
    row = conn.execute(
        "SELECT text, provider FROM explanations WHERE section_id = ? AND language = ?", (section_id, language)
    ).fetchone()
    if row is None or (row["provider"] == "fake" and provider_name != "fake"):
        return None
    return row["text"]


def explanations_of(conn: sqlite3.Connection, section_ids: list[int], provider_name: str) -> dict[int, dict[str, str]]:
    """The saved explanations of these sections (one lecture): {section id: {language: text}}."""
    found: dict[int, dict[str, str]] = {}
    if not section_ids:
        return found
    marks = ", ".join("?" for _ in section_ids)
    rows = conn.execute(f"SELECT section_id, language, text, provider FROM explanations WHERE section_id IN ({marks})",
                        list(section_ids)).fetchall()
    for row in rows:
        if row["provider"] == "fake" and provider_name != "fake":
            continue  # pretend explanations of the tests
        found.setdefault(row["section_id"], {})[row["language"]] = row["text"]
    return found


def save_explanation(conn: sqlite3.Connection, section_id: int, language: str, text: str,
                     provider_name: str, model: str) -> None:
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO explanations (section_id, language, text, provider, model, made_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (section_id, language, text, provider_name, model or None, _now()),
        )


def part_summaries_of(conn: sqlite3.Connection, section_ids: list[int], provider_name: str) -> dict[int, dict[str, str]]:
    """J8: the saved summaries of these sections: {section id: {language: text}} (like explanations_of)."""
    found: dict[int, dict[str, str]] = {}
    if not section_ids:
        return found
    marks = ", ".join("?" for _ in section_ids)
    for row in conn.execute(f"SELECT section_id, language, text, provider FROM section_summaries"
                            f" WHERE section_id IN ({marks})", list(section_ids)):
        if row["provider"] == "fake" and provider_name != "fake":
            continue  # pretend summaries of the tests
        found.setdefault(row["section_id"], {})[row["language"]] = row["text"]
    return found


def save_part_summary(conn: sqlite3.Connection, section_id: int, language: str, text: str, provider_name: str,
                      model: str) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO section_summaries (section_id, language, text, provider, model, made_at)"
                     " VALUES (?, ?, ?, ?, ?, ?)", (section_id, language, text, provider_name, model or None, _now()))


# ----- O11: the goals' checklist -----

def goal_answers(conn: sqlite3.Connection, file_id: int) -> dict[str, str]:
    """Your answers to a lecture's goals: {the goal's plain text: "can" or "not_yet"}. A goal made again with the same
    words keeps its answer."""
    return {row["goal"]: row["answer"]
            for row in conn.execute("SELECT goal, answer FROM goal_checks WHERE file_id = ?", (file_id,))}


def answer_goal(conn: sqlite3.Connection, file_id: int, goal: str, section_id: int | None, answer: str,
                hard_now: bool) -> bool | None:
    """Your answer to a goal: "can", "not_yet", or "" (none any more). Returns what its section's "Hard" becomes:
    True ("Not yet" marks it, like the section's "Hard" button), False ("I can" takes back the mark a "Not yet" made,
    when no other goal of that section is "Not yet"), None (it stays)."""
    key = plain(goal)
    old = conn.execute("SELECT answer, section_id, marked_hard FROM goal_checks WHERE file_id = ? AND goal = ?",
                       (file_id, key)).fetchone()
    marked = bool(old and old["marked_hard"])
    result = None
    if answer == "not_yet" and section_id and not hard_now:
        result, marked = True, True
    elif answer != "not_yet" and marked:
        others = conn.execute("SELECT 1 FROM goal_checks WHERE file_id = ? AND goal != ? AND section_id = ?"
                              " AND answer = 'not_yet'", (file_id, key, old["section_id"])).fetchone()
        if others is None:
            result = False
        marked = False
    with conn:
        if answer:
            conn.execute("INSERT INTO goal_checks (file_id, goal, answer, section_id, marked_hard, answered_at)"
                         " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (file_id, goal) DO UPDATE SET answer = excluded.answer,"
                         " section_id = excluded.section_id, marked_hard = excluded.marked_hard,"
                         " answered_at = excluded.answered_at",
                         (file_id, key, answer, section_id, int(marked), _now()))
        else:
            conn.execute("DELETE FROM goal_checks WHERE file_id = ? AND goal = ?", (file_id, key))
    return result


# ----- the reader -----

def reading_page(conn: sqlite3.Connection, file_id: int) -> int | None:
    """The page you reached in this file ("where did I stop?"), or None."""
    row = conn.execute("SELECT page FROM reading WHERE file_id = ?", (file_id,)).fetchone()
    return row["page"] if row else None


def reading_pages(conn: sqlite3.Connection, file_ids: list[int]) -> dict[int, int | None]:
    """reading_page() of many files in one query (C2e: a subject page's PDFs): {file id: page or None}."""
    found: dict[int, int | None] = {file_id: None for file_id in file_ids}
    if found:
        marks = ", ".join("?" for _ in found)
        for row in conn.execute(f"SELECT file_id, page FROM reading WHERE file_id IN ({marks})", list(found)):
            found[row["file_id"]] = row["page"]
    return found


def save_reading_page(conn: sqlite3.Connection, file_id: int, page: int) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO reading (file_id, page, read_at) VALUES (?, ?, ?)", (file_id, page, _now()))


_now = db.now_stamp   # C3f: the tests replace it


# ----- study products asked before the lecture's analysis (the third round, H2) -----

def add_pending(conn: sqlite3.Connection, file_id: int, parts: list[str], languages: list[str]) -> None:
    """Products to make later, kept over a restart: asked for a file not analyzed yet (made right after its analysis,
    H2), or waiting for the next days' calls (P9). A file asked again keeps its earlier parts too."""
    old = conn.execute("SELECT parts, languages FROM pending_products WHERE file_id = ?", (file_id,)).fetchone()
    parts = products_of(parts)
    if old is not None:
        parts = products_of([*parts, *json.loads(old["parts"])])
        languages = list(dict.fromkeys([*json.loads(old["languages"]), *languages]))
    with conn:
        conn.execute("INSERT OR REPLACE INTO pending_products (file_id, parts, languages, asked_at) VALUES (?, ?, ?, ?)",
                     (file_id, json.dumps(list(parts)), json.dumps(list(languages)), _now()))


def pending_ready(conn: sqlite3.Connection, limit: int | None = None, only: set[int] | None = None) -> list[tuple]:
    """The pending products whose file now has sections, the oldest first: (document row, parts, languages); at most
    `limit` of them (P9: the calls left today; None: all), or only the files in `only`. They leave the list. P10:
    only a lecture gets study products: a file the analysis found to be something else leaves the list too."""
    found = []
    for pending in conn.execute("SELECT * FROM pending_products ORDER BY asked_at, file_id").fetchall():
        if only is not None and pending["file_id"] not in only:
            continue
        subject = conn.execute("SELECT subjects.name FROM files JOIN subjects ON subjects.id = files.subject_id"
                               " WHERE files.id = ?", (pending["file_id"],)).fetchone()
        row = next((row for row in documents(conn, subject["name"]) if row["id"] == pending["file_id"]), None) \
            if subject is not None else None
        if row is None or row["analysis"] in ("failed", "no_text"):
            drop_pending(conn, pending["file_id"])
            continue
        if row["analysis"] == "queued" and row["analysis_hash"] == row["sha256"]:
            continue   # R8: in the queue to be analyzed again: its products come after its new analysis
        if not row["section_count"]:
            if row["analysis"] == "done" and row["analysis_hash"] == row["sha256"]:
                drop_pending(conn, pending["file_id"])   # analyzed, with no part to study: nothing to make
            continue   # not analyzed yet
        if row["document_type"] != "cours":
            logger.info("No study products for %s: it is not a lecture", row["rel_path"])
            drop_pending(conn, pending["file_id"])
            continue
        if limit is not None and len(found) >= limit:
            break
        found.append((row, products_of(json.loads(pending["parts"])), json.loads(pending["languages"])))
        drop_pending(conn, pending["file_id"])
    return found


def pending_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM pending_products").fetchone()[0]


def kept_count(conn: sqlite3.Connection) -> int:
    """P9: the pending products of files analyzed already: they wait for the next days' calls."""
    return sum(1 for *_rest, analyzed in pending_list(conn) if analyzed)


def pending_list(conn: sqlite3.Connection) -> list[tuple]:
    """(file id, its name, parts, analyzed already?) of the pending products (H3: shown on the AI page): waiting for
    their file's analysis, or (P9) for the next days' calls."""
    found = []
    for pending in conn.execute(
            f"""SELECT pending_products.file_id, pending_products.parts, files.rel_path,
                      {db.FILE_NAME} AS display_name,
                      files.analysis = 'queued' AND files.analysis_hash = files.sha256 AS queued,
                      (SELECT COUNT(*) FROM sections WHERE sections.file_id = files.id AND sections.status = 'ok'
                         AND sections.for_study = 1) AS section_count
               FROM pending_products JOIN files ON files.id = pending_products.file_id ORDER BY files.rel_path"""):
        # R8: a lecture in the queue to be analyzed again waits for its analysis too.
        found.append((pending["file_id"], name_of(pending), products_of(json.loads(pending["parts"])),
                      bool(pending["section_count"]) and not pending["queued"]))
    return found


def drop_pending_parts(conn: sqlite3.Connection, file_id: int, parts) -> None:
    """P33: these parts of a lecture were made now: its pending product keeps only its other parts (none: it goes)."""
    row = conn.execute("SELECT parts FROM pending_products WHERE file_id = ?", (file_id,)).fetchone()
    if row is None:
        return
    left = [part for part in products_of(json.loads(row["parts"])) if part not in set(products_of(parts))]
    with conn:
        if left:
            conn.execute("UPDATE pending_products SET parts = ? WHERE file_id = ?", (json.dumps(left), file_id))
        else:
            conn.execute("DELETE FROM pending_products WHERE file_id = ?", (file_id,))


def drop_pending(conn: sqlite3.Connection, file_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM pending_products WHERE file_id = ?", (file_id,))


def drop_all_pending(conn: sqlite3.Connection) -> None:
    """R12, "Stop all": no product waits for the next days or for its file's analysis any more."""
    with conn:
        conn.execute("DELETE FROM pending_products")


# ----- R10: the AI page's queue of study products, kept over a quit or a restart -----

def save_queue(conn: sqlite3.Connection, items: list[tuple]) -> None:
    """The queue as it is now, in its order: (file id, parts, languages, when it was chosen)."""
    with conn:
        conn.execute("DELETE FROM product_queue")
        conn.executemany(
            "INSERT INTO product_queue (position, file_id, parts, languages, asked_at) VALUES (?, ?, ?, ?, ?)",
            [(position, file_id, json.dumps(list(parts)), json.dumps(list(languages)), asked_at or _now())
             for position, (file_id, parts, languages, asked_at) in enumerate(items)])


def queue_saved(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM product_queue").fetchone()[0]


def queued_products(conn: sqlite3.Connection) -> list[tuple]:
    """The queue as it was saved, in its order: (document row, parts, languages, when it was chosen). A file that is no
    longer a lecture with parts to study (gone, deleted, analyzed as something else) is left out."""
    found = []
    for queued in conn.execute("SELECT * FROM product_queue ORDER BY position").fetchall():
        row = document(conn, queued["file_id"])
        if row is None or row["document_type"] != "cours" or not row["section_count"]:
            logger.info("R10: a saved study product left the queue (its file %s is no longer a lecture here)",
                        queued["file_id"])
            continue
        found.append((row, products_of(json.loads(queued["parts"])), json.loads(queued["languages"]),
                      queued["asked_at"]))
    return found
