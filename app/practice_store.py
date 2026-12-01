"""
Remembers your practice in the database (Stage 9b):
  - the practice questions of the study packs, as "cards" (table cards), each with its next review
  - every answer you gave (table reviews)
It also finds what the Practice page shows: the questions to review today, the numbers of each
lecture, and the lectures that have no questions yet. The rules themselves are in practice.py.
Only the window's thread uses this file.
"""
import json
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from pydantic import ValidationError

from app import db, practice, study_store
from app.analysis import plain
from app.study import StudyPack


@dataclass
class PracticeCard:
    """One practice question, with where it comes from and where it is in its reviews."""

    id: int
    file_id: int
    section_id: int | None
    kind: str                 # flashcard, choice
    question: str             # in French
    question_translated: str
    answer: str
    answer_translated: str
    choices: list[str]        # choice only
    correct: int              # choice only: the position of the right one
    state: str                # ok, removed
    step: int                 # steps climbed on 1, 3, 7, 14... days
    due_date: str             # YYYY-MM-DD, or "" (never answered)
    subject_id: int
    subject: str
    subject_color: int
    lecture: str              # the lecture's name
    lecture_translated: str
    section_title: str        # "" = it has no section
    section_studied: bool
    section_studied_at: str   # the order of the new questions: sections studied first come first
    why: str = ""             # Q4: why the answer is right, shown after you answer ("" for older questions)
    why_translated: str = ""

    @property
    def is_new(self) -> bool:
        """Never answered."""
        return not self.due_date

    @property
    def waiting(self) -> bool:
        """New, and its section is not marked as studied yet: it is not in the daily reviews."""
        return self.is_new and bool(self.section_title) and not self.section_studied

    @property
    def known(self) -> bool:
        """Known well: its next review is 7 days away or more."""
        return self.step >= practice.KNOWN_STEP

    def is_due(self, today: date) -> bool:
        return bool(self.due_date) and self.due_date <= today.isoformat()

    def ready(self, today: date) -> bool:
        """To review today: due (or late), or new with its section studied."""
        return self.is_due(today) or (self.is_new and not self.waiting)


@dataclass
class Numbers:
    """The numbers of the Practice page (all subjects, or one)."""

    limit: int = practice.REVIEWS_PER_DAY
    answered: int = 0   # answered today in the daily reviews, all subjects
    total: int = 0      # questions (not removed)
    due: int = 0        # reviews due today, or late
    new: int = 0        # new questions whose section is studied
    waiting: int = 0    # new questions waiting for their section
    known: int = 0      # known well
    tomorrow: int = 0   # reviews that come tomorrow
    week: int = 0       # ... and in the next 7 days (tomorrow too)

    @property
    def ready(self) -> int:
        return self.due + self.new

    @property
    def today(self) -> int:
        """What the daily reviews still ask today (at most `limit` a day)."""
        return min(self.ready, max(0, self.limit - self.answered))

    @property
    def more(self) -> int:
        """Ready, but over today's limit: "Review more"."""
        return self.ready - self.today


@dataclass
class LectureNumbers:
    """One lecture that has questions, on the Practice page."""

    file_id: int
    name: str
    translated: str
    subject: str
    subject_color: int
    total: int = 0
    ready: int = 0      # to review today
    known: int = 0
    waiting: int = 0


# O4: a question on a part that is not for studying (the teacher, contact, the course's organisation) is hidden; it
# comes back when that part is marked "For studying" again.
FOR_STUDY = "(cards.section_id IS NULL OR cards.section_id NOT IN (SELECT id FROM sections WHERE for_study = 0))"

# A card with its lecture, subject and section. Hidden: cards of missing files, the pretend
# AI's cards when a real AI is used (like its study packs), and the cards of parts not for studying.
_QUERY = f"""
    SELECT cards.*, files.rel_path,
           {db.FILE_NAME} AS display_name,
           {db.FILE_NAME_TRANSLATED} AS name_translated,
           subjects.id AS subject_id, subjects.name AS subject, COALESCE(subjects.color, 0) AS subject_color,
           sections.title_fr AS section_title, sections.position AS section_position,
           sections.status AS section_status, sections.studied_at AS section_studied_at
    FROM cards
    JOIN files ON files.id = cards.file_id
    JOIN subjects ON subjects.id = files.subject_id
    LEFT JOIN sections ON sections.id = cards.section_id
    WHERE files.event != 'missing' AND subjects.active = 1
      AND (cards.provider IS NOT 'fake' OR ? = 'fake') AND """ + FOR_STUDY


def cards(conn: sqlite3.Connection, provider_name: str, file_id: int | None = None, subject_id: int | None = None,
          section_id: int | None = None, state: str = "ok") -> list[PracticeCard]:
    """The practice questions (of one lecture, one subject or one section if you ask), in course
    order: by subject, lecture, section, then their order in the pack."""
    query, values = _QUERY + " AND cards.state = ?", [provider_name, state]
    for column, value in (("cards.file_id", file_id), ("subjects.id", subject_id), ("cards.section_id", section_id)):
        if value:
            query += f" AND {column} = ?"
            values.append(value)
    rows = conn.execute(query, values).fetchall()
    rows.sort(key=lambda row: (row["subject"].casefold(), study_store.natural_key(row["rel_path"]),
                               row["section_position"] or 0, row["position"], row["id"]))
    return [_card(row) for row in rows]


def files_with_cards(conn: sqlite3.Connection, provider_name: str, subject_id: int) -> set[int]:
    """The files of a subject that have practice questions to ask (its rows offer "Practise")."""
    rows = conn.execute(
        """
        SELECT DISTINCT cards.file_id FROM cards JOIN files ON files.id = cards.file_id
        WHERE files.subject_id = ? AND files.event != 'missing' AND cards.state = 'ok'
          AND (cards.provider IS NOT 'fake' OR ? = 'fake') AND """ + FOR_STUDY,
        (subject_id, provider_name),
    ).fetchall()
    return {row["file_id"] for row in rows}


def _card(row) -> PracticeCard:
    name = study_store.name_of(row)
    # A section that left the lecture (a new analysis) no longer counts.
    has_section = row["section_title"] is not None and row["section_status"] == "ok"
    try:
        choices = [str(choice) for choice in json.loads(row["choices"] or "[]")]
    except ValueError:
        choices = []
    return PracticeCard(
        id=row["id"], file_id=row["file_id"], section_id=row["section_id"], kind=row["kind"],
        question=row["question"], question_translated=row["question_translated"] or "",
        answer=row["answer"], answer_translated=row["answer_translated"] or "",
        choices=choices, correct=row["correct"] if row["correct"] is not None else -1,
        state=row["state"], step=row["step"], due_date=row["due_date"] or "",
        subject_id=row["subject_id"], subject=row["subject"], subject_color=row["subject_color"],
        lecture=name, lecture_translated=study_store.useful_translation(name, row["name_translated"]),
        section_title=row["section_title"] if has_section else "",
        section_studied=row["section_studied_at"] is not None,
        section_studied_at=row["section_studied_at"] or "",
        why=row["why"] or "", why_translated=row["why_translated"] or "",
    )


# ----- what the Practice page shows -----

def daily_cards(conn: sqlite3.Connection, today: date, provider_name: str, limit: int,
                subject_id: int | None = None, rng=None) -> list[PracticeCard]:
    """The questions of a daily session, at most `limit`: first the reviews that are due, the most
    overdue first, then the new questions (the sections you studied first come first).
    `rng` (a random.Random) mixes the questions that are due on the same day, so the subjects are
    mixed; without it the order is always the same (the tests)."""
    pool = cards(conn, provider_name, subject_id=subject_id)
    due = sorted((card for card in pool if card.is_due(today)), key=lambda card: card.due_date)[:max(0, limit)]
    new = sorted((card for card in pool if card.is_new and not card.waiting), key=lambda card: card.section_studied_at)
    new = new[:max(0, limit - len(due))]
    if rng is not None:
        mixed: list[PracticeCard] = []
        for day in sorted({card.due_date for card in due}):
            same_day = [card for card in due if card.due_date == day]
            rng.shuffle(same_day)
            mixed += same_day
        due = mixed
        rng.shuffle(new)
    return due + new


def numbers(conn: sqlite3.Connection, today: date, provider_name: str, limit: int,
            subject_id: int | None = None) -> Numbers:
    """The numbers of the Practice page. The daily limit counts all subjects together."""
    result = Numbers(limit=limit, answered=answered_today(conn, today, provider_name))
    tomorrow = (today + timedelta(days=1)).isoformat()
    week = (today + timedelta(days=7)).isoformat()
    for card in cards(conn, provider_name, subject_id=subject_id):
        result.total += 1
        result.known += card.known
        if card.is_due(today):
            result.due += 1
        elif card.is_new:
            if card.waiting:
                result.waiting += 1
            else:
                result.new += 1
        else:
            result.tomorrow += card.due_date == tomorrow
            result.week += card.due_date <= week
    return result


def due_days(conn: sqlite3.Connection, provider_name: str, first: date, last: date, limit: int) -> dict[date, int]:
    """O20: the reviews that come on each of these days (at most `limit` a day), by their next review's day: a guess
    for the days to come, since your answers move them."""
    days: dict[str, int] = {}
    for card in cards(conn, provider_name):
        if card.due_date and first.isoformat() <= card.due_date <= last.isoformat():
            days[card.due_date] = days.get(card.due_date, 0) + 1
    return {date.fromisoformat(day): min(max(0, limit), count) for day, count in days.items()}


def answered_today(conn: sqlite3.Connection, today: date, provider_name: str) -> int:
    """How many questions the daily reviews asked today (the other answers do not count in the 20)."""
    return conn.execute(
        """
        SELECT COUNT(*) FROM reviews JOIN cards ON cards.id = reviews.card_id
        WHERE reviews.day = ? AND reviews.mode = ? AND (cards.provider IS NOT 'fake' OR ? = 'fake')
        """,
        (today.isoformat(), practice.DAILY, provider_name),
    ).fetchone()[0]


def lectures(conn: sqlite3.Connection, today: date, provider_name: str,
             subject_id: int | None = None) -> list[LectureNumbers]:
    """The lectures that have questions, with their numbers, in course order."""
    found: dict[int, LectureNumbers] = {}
    for card in cards(conn, provider_name, subject_id=subject_id):
        lecture = found.setdefault(card.file_id, LectureNumbers(
            card.file_id, card.lecture, card.lecture_translated, card.subject, card.subject_color))
        lecture.total += 1
        lecture.ready += card.ready(today)
        lecture.known += card.known
        lecture.waiting += card.waiting
    return list(found.values())


def lectures_without(conn: sqlite3.Connection, provider_name: str, subject_id: int | None = None) -> list[sqlite3.Row]:
    """The lectures that have no questions yet: no study pack was made for them. The rows are
    those of study_store.documents(), so a pack can be prepared from them."""
    with_cards = {row[0] for row in conn.execute(
        "SELECT DISTINCT file_id FROM cards WHERE state = 'ok' AND (provider IS NOT 'fake' OR ? = 'fake') AND "
        + FOR_STUDY, (provider_name,))}
    found = []
    for subject in db.list_subjects(conn):
        if subject_id and subject["id"] != subject_id:
            continue
        for row in study_store.documents(conn, subject["name"]):
            if row["document_type"] != "cours" or row["id"] in with_cards:
                continue
            if study_store.pack_status(conn, row["sha256"], provider_name) != "ready":
                found.append(row)
    return found


# ----- from the study packs to the cards -----

def sync(conn: sqlite3.Connection) -> int:
    """Make the cards of every study pack that has none yet (a new pack, or the packs made before
    Stage 9b). Returns how many new cards were made. Cheap when there is nothing to do: it runs often."""
    # The ready packs of the lectures that exist, when none of the pack's questions is a card yet.
    packs = conn.execute(
        """
        SELECT files.id AS file_id, study_packs.sha256, study_packs.pack, study_packs.provider, study_packs.made_at
        FROM study_packs
        JOIN files ON files.sha256 = study_packs.sha256 AND files.event != 'missing'
        WHERE study_packs.status = 'ready'
          AND NOT EXISTS (SELECT 1 FROM cards
                          WHERE cards.pack_sha256 = study_packs.sha256
                            AND cards.pack_made_at = study_packs.made_at AND cards.state != 'old')
        ORDER BY files.id
        """
    ).fetchall()
    made, seen = 0, set()
    for row in packs:
        if row["sha256"] in seen:
            continue  # the same file is there twice: its questions are asked once
        seen.add(row["sha256"])
        try:
            pack = StudyPack.model_validate_json(row["pack"])
        except ValidationError:
            continue
        made += _merge(conn, row["file_id"], row, pack)
    return made


def _merge(conn: sqlite3.Connection, file_id: int, pack_row, pack: StudyPack) -> int:
    """Put the questions of a pack into the lecture's cards. A question with the same text keeps
    its row: its review dates stay, and a question you removed stays removed. Cards that are not
    in this pack become "old": they are never shown again."""
    sections = [section["id"] for section in study_store.sections_of(conn, file_id)]
    old: dict[tuple, list[int]] = {}
    for row in conn.execute("SELECT id, kind, question FROM cards WHERE file_id = ? ORDER BY id", (file_id,)):
        old.setdefault((row["kind"], plain(row["question"])), []).append(row["id"])
    made = 0
    with conn:
        for position, question in enumerate(pack.questions):
            # "section" is the number of the section in the lecture's list (1 = the first one).
            section_id = sections[question.section - 1] if 1 <= question.section <= len(sections) else None
            is_choice = question.kind == "choice"
            values = (
                section_id, pack_row["sha256"], pack_row["made_at"], pack_row["provider"], position, question.kind,
                question.question_fr.strip(), question.question_translated.strip() or None,
                question.answer_fr.strip(), question.answer_translated.strip() or None,
                json.dumps(question.choices_fr, ensure_ascii=False) if is_choice else None,
                question.correct if is_choice else None,
                question.why_fr.strip() or None, question.why_translated.strip() or None,
            )
            same = old.get((question.kind, plain(question.question_fr)))
            if same:
                conn.execute(
                    """
                    UPDATE cards SET section_id = ?, pack_sha256 = ?, pack_made_at = ?, provider = ?, position = ?,
                           kind = ?, question = ?, question_translated = ?, answer = ?, answer_translated = ?,
                           choices = ?, correct = ?, why = ?, why_translated = ?,
                           state = CASE WHEN state = 'old' THEN 'ok' ELSE state END
                    WHERE id = ?
                    """,
                    (*values, same.pop(0)),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO cards (section_id, pack_sha256, pack_made_at, provider, position, kind, question,
                                       question_translated, answer, answer_translated, choices, correct, why,
                                       why_translated, file_id, made_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (*values, file_id, db.now_stamp()),
                )
                made += 1
        for ids in old.values():
            for card_id in ids:
                conn.execute("UPDATE cards SET state = 'old' WHERE id = ?", (card_id,))
    return made


def answered(conn: sqlite3.Connection, pack_sha256: str) -> set[tuple[str, str]]:
    """R8: the questions of this content's pack that you answered (not the ones you removed): (kind, plain text)."""
    return {(row["kind"], plain(row["question"])) for row in conn.execute(
        "SELECT kind, question FROM cards WHERE pack_sha256 = ? AND answered_at IS NOT NULL AND state = 'ok'",
        (pack_sha256,))}


# ----- your answers -----

def record(conn: sqlite3.Connection, card_id: int, knew: bool, mode: str, today: date) -> int:
    """Save one answer (a first try) and move the question's next review (see practice.after_answer).
    Returns the answer's number, for "I guessed"."""
    row = conn.execute("SELECT step, due_date FROM cards WHERE id = ?", (card_id,)).fetchone()
    due = date.fromisoformat(row["due_date"]) if row["due_date"] else None
    step, next_due, moved = practice.after_answer(row["step"], due, knew, today)
    with conn:
        conn.execute("UPDATE cards SET step = ?, due_date = ?, answered_at = ? WHERE id = ?",
                     (step, next_due.isoformat(), db.now_stamp(), card_id))
        cursor = conn.execute(
            "INSERT INTO reviews (card_id, day, answered_at, result, mode, moved) VALUES (?, ?, ?, ?, ?, ?)",
            (card_id, today.isoformat(), db.now_stamp(), practice.KNEW if knew else practice.NOT_YET, mode,
             int(moved)),
        )
    return cursor.lastrowid


def mark_guessed(conn: sqlite3.Connection, review_id: int, today: date) -> None:
    """"I guessed", after a right choice: the answer counts as missed, and the question comes back
    tomorrow."""
    row = conn.execute("SELECT card_id FROM reviews WHERE id = ?", (review_id,)).fetchone()
    if row is None:
        return
    step, next_due, _moved = practice.after_answer(0, None, False, today)
    with conn:
        conn.execute("UPDATE reviews SET result = ?, moved = 1 WHERE id = ?", (practice.GUESSED, review_id))
        conn.execute("UPDATE cards SET step = ?, due_date = ? WHERE id = ?", (step, next_due.isoformat(), row["card_id"]))


def set_removed(conn: sqlite3.Connection, card_id: int, removed: bool) -> None:
    """"Remove this question" (it is never asked again), or put it back with its review dates."""
    with conn:
        conn.execute("UPDATE cards SET state = ? WHERE id = ? AND state != 'old'",
                     ("removed" if removed else "ok", card_id))
