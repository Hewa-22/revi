"""Checks for Stage 9b, practice: the review steps (1, 3, 7, 14... days), the 20 a day, practising by
hand, "I guessed", removed questions, hard parts, and the Practice page. The days are pretend
days: no test waits until tomorrow. The AI is always the pretend one."""
import time
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
import shiboken6
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from app import analysis, analysis_store, db, i18n, practice, practice_store, progress_store, scanner, study, study_store
from app.ai.fake import FakeProvider, fake_pack
from app.practice import DAILY, HAND, MORE, Session
from app.ui import study_control
from app.ui.main_window import PAGE_PRACTICE, MainWindow
from app.ui.practice_page import ChoiceButton
from app.ui.theme import theme
from app.ui.widgets import Card
from tools import make_samples

DAY = date(2026, 11, 10)  # a pretend "today"
ANSWER = {
    "documents": [{"source": 1, "document_type": "cours", "display_title_fr": "Cours 1 - Les limites",
                   "display_title_translated": "Lecture 1 - Limits"}],
    "sections": [
        {"source": 1, "title_fr": "Les limites", "title_translated": "Limits", "start_page": 1, "end_page": 1,
         "est_minutes": 40, "difficulty": 3, "keywords_en": ["limit"], "keywords_fr": ["limite"]},
        {"source": 1, "title_fr": "La continuité", "title_translated": "Continuity", "start_page": 2,
         "end_page": 2, "est_minutes": 30, "difficulty": 2, "keywords_en": ["continuity"], "keywords_fr": ["continuité"]},
    ],
    "deadlines": [], "grading_rules": [], "activities": [],
}
SECTIONS = "1. Les limites\n2. La continuité"


def later(days: int) -> date:
    return DAY + timedelta(days=days)


def save_pack(conn, file_id: int, text: str = SECTIONS, made_at: str = "") -> None:
    """Save a study pack made by the pretend AI for this lecture (2 questions per section: a
    flashcard, then a multiple choice), then make its cards."""
    sha256 = conn.execute("SELECT sha256 FROM files WHERE id = ?", (file_id,)).fetchone()[0]
    pack = study.check_pack(fake_pack(text, translate=True), section_count=2)
    study_store.save_pack(conn, sha256, pack, "fake", "fake")
    if made_at:  # a pack made again later
        with conn:
            conn.execute("UPDATE study_packs SET made_at = ? WHERE sha256 = ?", (made_at, sha256))
    practice_store.sync(conn)


@pytest.fixture
def lecture(tmp_path, monkeypatch):
    """Analyse with one lecture (C1.pdf: 2 sections) and its study pack: 4 practice questions.
    Returns (conn, the Etudes folder, file id)."""
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    monkeypatch.setattr(study_control, "ask_first", lambda *arguments: False)  # never asks
    (tmp_path / "Analyse").mkdir()
    make_samples.make_pdf(tmp_path / "Analyse" / "C1.pdf")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    row = analysis_store.file_rows(conn)[0]
    analysis_store.save_answer(conn, analysis_store.to_analyze(row), analysis.check_answer(ANSWER),
                               FakeProvider(), "fake")
    save_pack(conn, row["id"])
    return conn, tmp_path, row["id"]


def cards(conn, **filters):
    return practice_store.cards(conn, "fake", **filters)


def due_dates(conn) -> list[str]:
    return [card.due_date for card in cards(conn)]


def study_all(conn, file_id: int) -> None:
    """Mark every section as studied: all the questions join the reviews."""
    for section in study_store.sections_of(conn, file_id):
        progress_store.mark_studied(conn, section["id"], True)


def texts(widget) -> list[str]:
    return [getattr(label, "full_text", label.text()) for label in widget.findChildren(QLabel)]


def settle(page) -> None:
    """Delete the widgets of a page's last rebuild now (only this page's: see test_study.py)."""
    for widget in page.findChildren(QWidget):
        if shiboken6.isValid(widget):
            QApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)


def button(page, name: str) -> QPushButton:
    """The button with this name, among the widgets the page shows now."""
    settle(page)
    found = page.findChild(QPushButton, name)
    assert found is not None, name
    return found


def shown(page, name: str) -> str:
    """The text of the label with this name."""
    settle(page)
    found = page.findChild(QLabel, name)
    assert found is not None, name
    return getattr(found, "full_text", found.text())


def open_practice(conn, etudes, today: date = DAY) -> MainWindow:
    """The window on the Practice page, on a pretend day, with the questions always in the same
    order."""
    window = MainWindow(conn, etudes)
    window.practice.today = lambda: today
    window.practice.rng = None
    window.show_page(PAGE_PRACTICE)
    return window


# ----- the rules (no database) -----

def test_the_steps_are_1_3_7_14_30_60_120_days():
    step, due, days = 0, None, []
    today = DAY
    for _ in range(9):
        step, due, moved = practice.after_answer(step, due, True, today)
        assert moved
        days.append((due - today).days)
        today = due  # answered on its day
    assert days == [1, 3, 7, 14, 30, 60, 120, 120, 120]
    # "Not yet": back to 1 day, and the next "I knew it" gives 3 days.
    step, due, _ = practice.after_answer(step, due, False, today)
    assert (step, due) == (1, today + timedelta(days=1))
    assert practice.after_answer(step, due, True, due) == (2, due + timedelta(days=3), True)


def test_i_knew_it_before_its_day_changes_nothing():
    due = later(5)
    assert practice.after_answer(3, due, True, DAY) == (3, due, False)       # by hand, not due yet
    assert practice.after_answer(3, due, False, DAY) == (1, later(1), True)  # "Not yet" always counts
    assert practice.after_answer(3, DAY, True, DAY) == (4, later(14), True)  # due today
    assert practice.after_answer(0, None, True, DAY) == (1, later(1), True)  # new


def test_the_reviews_per_day_setting():
    assert practice.reviews_per_day(None) == 20
    assert practice.reviews_per_day({"reviews_per_day": 5}) == 5
    assert practice.reviews_per_day({"reviews_per_day": "many"}) == 20  # a wrong value: the default
    assert practice.reviews_per_day({"reviews_per_day": 0}) == 1
    assert [practice.minutes_for(count) for count in (1, 8, 20)] == [1, 4, 10]


def test_a_session_asks_what_you_missed_once_more():
    first, second, third = (SimpleNamespace(id=number) for number in (1, 2, 3))
    session = Session([first, second, third], DAILY)
    assert session.current() is first and session.progress() == (1, 3) and not session.second_try
    session.answer(True)
    session.next()
    session.answer(False)  # missed: it comes back at the end
    session.next()
    session.answer(True)
    session.guessed()      # right, but a guess: it comes back too
    session.guessed()      # only once
    session.next()
    assert (session.known, session.missed) == (1, 2)
    assert session.second_try and session.current() is second and session.progress() == (1, 2)
    session.answer(False)  # a second try counts for nothing
    session.next()
    assert session.current() is third and session.progress() == (2, 2)
    session.answer(True)
    session.next()
    assert session.finished and (session.known, session.missed) == (1, 2)


def test_a_removed_question_leaves_the_session():
    first, second, third = (SimpleNamespace(id=number) for number in (1, 2, 3))
    session = Session([first, second, third], HAND)
    session.remove_current()  # before any answer
    assert session.current() is second and session.progress() == (1, 2)
    session.answer(False)
    session.remove_current()  # after "Not yet": it does not come back
    assert session.current() is third and session.again == []
    session.answer(False)
    session.next()
    assert session.second_try and session.current() is third
    session.remove_current()
    assert session.finished


# ----- the cards (database, pretend days) -----

def test_a_study_pack_becomes_cards_once(lecture):
    conn, _, file_id = lecture
    first, second = study_store.sections_of(conn, file_id)
    found = cards(conn)
    assert [(card.kind, card.section_id) for card in found] == [
        ("flashcard", first["id"]), ("choice", first["id"]), ("flashcard", second["id"]), ("choice", second["id"])]
    assert found[0].question == "[fake] Qu'est-ce que Les limites ?" and found[0].question_translated == "(EN) What is it?"
    assert found[1].choices == ["A", "B", "C", "D"] and found[1].correct == 0
    assert (found[0].subject, found[0].lecture, found[0].section_title) == ("Analyse", "Cours 1 - Les limites", "Les limites")
    assert practice_store.sync(conn) == 0  # nothing new: no second set of cards
    assert len(cards(conn)) == 4
    # The pretend AI's questions are hidden when a real AI is used (like its packs).
    assert practice_store.cards(conn, "claude") == []
    assert practice_store.numbers(conn, DAY, "claude", 20).total == 0


def test_new_questions_join_when_their_section_is_studied(lecture):
    conn, _, file_id = lecture
    first, second = study_store.sections_of(conn, file_id)
    numbers = practice_store.numbers(conn, DAY, "fake", 20)
    assert (numbers.total, numbers.waiting, numbers.new, numbers.today) == (4, 4, 0, 0)
    assert practice_store.daily_cards(conn, DAY, "fake", 20) == []

    progress_store.mark_studied(conn, second["id"], True)
    numbers = practice_store.numbers(conn, DAY, "fake", 20)
    assert (numbers.waiting, numbers.new, numbers.today) == (2, 2, 2)
    assert [card.section_id for card in practice_store.daily_cards(conn, DAY, "fake", 20)] == [second["id"]] * 2
    progress_store.mark_studied(conn, second["id"], False)  # undone: they wait again
    assert practice_store.numbers(conn, DAY, "fake", 20).today == 0


def test_not_yet_comes_back_the_next_day_and_i_knew_it_days_later(lecture):
    # The stage's "Works when".
    conn, _, file_id = lecture
    study_all(conn, file_id)
    known, missed = practice_store.daily_cards(conn, DAY, "fake", 20)[:2]
    practice_store.record(conn, known.id, True, DAILY, DAY)
    practice_store.record(conn, missed.id, False, DAILY, DAY)
    # The first answer of a question always brings it back after 1 day.
    ids = [card.id for card in practice_store.daily_cards(conn, later(1), "fake", 20)]
    assert ids[:2] == [known.id, missed.id]

    practice_store.record(conn, known.id, True, DAILY, later(1))    # "I knew it" again
    practice_store.record(conn, missed.id, False, DAILY, later(1))  # "Not yet" again
    by_id = {card.id: card for card in cards(conn)}
    assert by_id[missed.id].due_date == later(2).isoformat()  # the next day
    assert by_id[known.id].due_date == later(4).isoformat()   # 3 days later
    due_tomorrow = [card.id for card in practice_store.daily_cards(conn, later(2), "fake", 20) if not card.is_new]
    assert due_tomorrow == [missed.id]
    # A question nobody answered on its day stays due (the most overdue first).
    late = [card.id for card in practice_store.daily_cards(conn, later(9), "fake", 20) if not card.is_new]
    assert late == [missed.id, known.id]


def test_at_most_so_many_questions_a_day(lecture):
    conn, _, file_id = lecture
    study_all(conn, file_id)  # 4 questions are ready
    limit = 3
    numbers = practice_store.numbers(conn, DAY, "fake", limit)
    assert (numbers.ready, numbers.today, numbers.more) == (4, 3, 1)
    asked = practice_store.daily_cards(conn, DAY, "fake", numbers.today)
    assert len(asked) == 3
    for card in asked:
        practice_store.record(conn, card.id, True, DAILY, DAY)
    numbers = practice_store.numbers(conn, DAY, "fake", limit)
    assert (numbers.answered, numbers.today, numbers.more, numbers.tomorrow) == (3, 0, 1, 3)
    # "Review more": by your own choice, and it does not count in the day's limit.
    extra = practice_store.daily_cards(conn, DAY, "fake", limit)
    assert len(extra) == 1
    practice_store.record(conn, extra[0].id, True, MORE, DAY)
    assert practice_store.numbers(conn, DAY, "fake", limit).answered == 3
    # The next day the limit starts again.
    numbers = practice_store.numbers(conn, later(1), "fake", limit)
    assert (numbers.answered, numbers.due, numbers.today, numbers.more) == (0, 4, 3, 1)


def test_practising_by_hand_moves_the_dates_only_when_useful(lecture):
    conn, _, file_id = lecture
    one, two, three, _four = cards(conn)  # all new, their sections not studied
    # A new question: your first answer starts its reviews.
    practice_store.record(conn, one.id, True, HAND, DAY)
    practice_store.record(conn, two.id, False, HAND, DAY)
    assert due_dates(conn)[:3] == [later(1).isoformat(), later(1).isoformat(), ""]
    # Not due yet: "I knew it" changes nothing, "Not yet" brings it back tomorrow.
    with conn:
        conn.execute("UPDATE cards SET step = 4, due_date = ? WHERE id IN (?, ?)", (later(20).isoformat(), one.id, three.id))
    practice_store.record(conn, one.id, True, HAND, DAY)
    practice_store.record(conn, three.id, False, HAND, DAY)
    by_id = {card.id: card for card in cards(conn)}
    assert (by_id[one.id].step, by_id[one.id].due_date) == (4, later(20).isoformat())
    assert (by_id[three.id].step, by_id[three.id].due_date) == (1, later(1).isoformat())
    moved = [row["moved"] for row in conn.execute("SELECT moved FROM reviews ORDER BY id")]
    assert moved == [1, 1, 0, 1]
    assert practice_store.answered_today(conn, DAY, "fake") == 0  # by hand: not in the 20 a day


def test_i_guessed_counts_as_not_yet(lecture):
    conn, _, file_id = lecture
    choice = cards(conn)[1]
    with conn:
        conn.execute("UPDATE cards SET step = 3, due_date = ? WHERE id = ?", (DAY.isoformat(), choice.id))
    review = practice_store.record(conn, choice.id, True, DAILY, DAY)
    assert cards(conn)[1].due_date == later(14).isoformat()  # right: 14 days
    practice_store.mark_guessed(conn, review, DAY)
    after = cards(conn)[1]
    assert (after.step, after.due_date) == (1, later(1).isoformat())
    assert conn.execute("SELECT result FROM reviews WHERE id = ?", (review,)).fetchone()[0] == "guessed"


def test_three_misses_in_two_weeks_make_a_hard_part(lecture):
    conn, _, file_id = lecture
    first, second = study_store.sections_of(conn, file_id)
    flashcard, choice = cards(conn, section_id=first["id"])
    practice_store.record(conn, flashcard.id, False, DAILY, DAY)
    practice_store.record(conn, choice.id, False, DAILY, DAY)
    practice_store.record(conn, flashcard.id, True, DAILY, later(1))  # known: not a miss

    def reasons(day: date) -> list[str]:
        progress = progress_store.section_progress(conn, [first["id"], second["id"]], day)
        return progress_store.hard_reasons(first, progress[first["id"]])

    assert reasons(later(1)) == []  # 2 misses
    guess = practice_store.record(conn, choice.id, True, DAILY, later(1))
    practice_store.mark_guessed(conn, guess, later(1))  # a guess is a miss
    assert reasons(later(1)) == ["missed"]
    assert reasons(later(13)) == ["missed"] and reasons(later(15)) == []  # 14 days later: forgotten
    # The misses of a question you removed do not count.
    practice_store.set_removed(conn, choice.id, True)
    assert reasons(later(1)) == []
    # The other section is not touched.
    other = progress_store.section_progress(conn, [second["id"]], later(1))[second["id"]]
    assert other.misses == 0


def test_a_removed_question_is_never_asked_and_can_come_back(lecture):
    conn, _, file_id = lecture
    study_all(conn, file_id)
    first = cards(conn)[0]
    practice_store.record(conn, first.id, True, DAILY, DAY)
    practice_store.set_removed(conn, first.id, True)
    assert first.id not in [card.id for card in cards(conn)]
    assert first.id not in [card.id for card in practice_store.daily_cards(conn, later(1), "fake", 20)]
    assert [card.id for card in cards(conn, state="removed")] == [first.id]
    practice_store.set_removed(conn, first.id, False)  # "Put back": with its review date
    assert cards(conn)[0].due_date == later(1).isoformat()


def test_a_pack_made_again_keeps_the_dates_of_the_same_questions(lecture):
    conn, _, file_id = lecture
    first, second = cards(conn)[:2]
    practice_store.record(conn, first.id, True, DAILY, DAY)
    practice_store.set_removed(conn, second.id, True)
    # The lecture's pack is made again: section 1 has the same questions, section 2 a new title.
    save_pack(conn, file_id, "1. Les limites\n2. Les dérivées", made_at="2026-12-01T10:00:00")
    now = cards(conn)
    assert [card.question for card in now] == [
        "[fake] Qu'est-ce que Les limites ?", "[fake] Qu'est-ce que Les dérivées ?", "[fake] Choisir : Les dérivées"]
    assert now[0].id == first.id and now[0].due_date == later(1).isoformat()   # its review date stays
    assert [card.id for card in cards(conn, state="removed")] == [second.id]   # removed stays removed
    states = [row[0] for row in conn.execute("SELECT state FROM cards ORDER BY id")]
    assert states == ["ok", "removed", "old", "old", "ok", "ok"]  # the old section 2 is never shown again
    assert practice_store.sync(conn) == 0


def test_lectures_with_and_without_questions(lecture):
    conn, etudes, file_id = lecture
    make_samples.make_pdf(etudes / "Analyse" / "C2.pdf")
    scanner.scan(conn, etudes)
    other = next(row for row in analysis_store.file_rows(conn) if row["id"] != file_id)
    with conn:
        conn.execute("UPDATE files SET document_type = 'cours' WHERE id = ?", (other["id"],))
    study_all(conn, file_id)
    practice_store.record(conn, cards(conn)[0].id, True, DAILY, DAY)
    found = practice_store.lectures(conn, later(1), "fake")
    assert [(item.file_id, item.name, item.total, item.ready, item.known) for item in found] == [
        (file_id, "Cours 1 - Les limites", 4, 4, 0)]
    assert [row["id"] for row in practice_store.lectures_without(conn, "fake")] == [other["id"]]
    # With a real AI the pretend pack does not count: both lectures are without questions.
    assert len(practice_store.lectures_without(conn, "claude")) == 2


# ----- the Practice page -----

def test_the_practice_page_says_where_questions_come_from(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    window = MainWindow(db.connect(":memory:"), tmp_path)
    window.show_page(PAGE_PRACTICE)
    page = window.practice_page
    assert "No practice questions yet" in texts(page)
    assert page.findChild(QPushButton, "start") is None
    assert window.sidebar.buttons[PAGE_PRACTICE].isChecked()
    # Nothing to review: the sidebar shows no count.
    assert window.sidebar.buttons[PAGE_PRACTICE].findChild(QLabel, "count").isHidden()
    for name in ("layers", "play"):
        assert (theme.ICON_FOLDER / f"{name}.svg").exists()


def test_a_daily_session_with_a_flashcard_and_a_multiple_choice(qapp, lecture):
    conn, etudes, file_id = lecture
    window = open_practice(conn, etudes)
    page = window.practice_page
    first = study_store.sections_of(conn, file_id)[0]
    assert "4 new question(s) wait for their section: they join the reviews when you mark the section as studied." \
        in texts(page)
    window.progress.mark_studied(first["id"], True)  # its 2 questions join
    assert window.sidebar.buttons[PAGE_PRACTICE].findChild(QLabel, "count").text() == "2"
    assert shown(page, "today_count") == "2"
    assert "2 new · about 1 min" in texts(page)

    button(page, "start").click()
    assert page.views.currentIndex() == 1 and page.session_heading.text() == "Today's reviews"
    assert page.session_progress.text() == "Question 1 of 2"
    # The flashcard: the question with its translation, an answer box, "Show answer".
    assert shown(page, "question") == "[fake] Qu'est-ce que Les limites ?"
    assert shown(page, "question_translated") == "(EN) What is it?"
    assert shown(page, "source") == "Analyse · Cours 1 - Les limites · Les limites"
    assert page.findChild(QLabel, "answer") is None  # hidden until you ask
    page.answer_input.setText("une valeur")
    button(page, "show_answer").click()
    assert shown(page, "answer") == "[fake] Les limites"
    assert shown(page, "typed_answer") == "Your answer: une valeur"
    assert shown(page, "next_hint") == "“I knew it”: next review in 1 day(s) · “Not yet”: tomorrow"
    button(page, "not_yet").click()

    # The multiple choice: the app checks the answer.
    assert page.session_progress.text() == "Question 2 of 2"
    settle(page)
    choices = page.findChildren(ChoiceButton)
    assert sorted(choice.text_label.text() for choice in choices) == ["A", "B", "C", "D"]
    assert [choice.letter_label.text() for choice in choices] == ["A", "B", "C", "D"]
    button(page, "choice:2").click()  # wrong: the right one is choice 0
    assert shown(page, "choice_result") == "Not right" and shown(page, "next_hint") == "It comes back tomorrow."
    assert button(page, "choice:2").property("result") == "wrong"
    assert button(page, "choice:0").property("result") == "right"
    assert page.findChild(QPushButton, "guessed") is None  # only after a right answer
    button(page, "choice:1").click()  # a second click changes nothing
    assert conn.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 2
    button(page, "next").click()

    # Both were missed: they come back once, and this second try saves nothing.
    assert page.session_progress.text() == "Second try · 1 of 2"
    button(page, "show_answer").click()
    assert shown(page, "next_hint") == "Second try: it only helps your memory, nothing is saved."
    button(page, "knew_it").click()
    button(page, "choice:0").click()
    assert shown(page, "choice_result") == "Correct"
    assert page.findChild(QPushButton, "guessed") is None
    button(page, "next").click()
    assert shown(page, "session_result") == "2 question(s): 0 known, 2 not yet"
    assert conn.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 2
    assert due_dates(conn)[:2] == [later(1).isoformat()] * 2

    button(page, "session_back").click()  # "Done": the overview again
    assert page.views.currentIndex() == 0
    found = texts(page)
    assert "Nothing to review today." in found and "Coming: 2 tomorrow · 2 in the next 7 days" in found
    count = window.sidebar.buttons[PAGE_PRACTICE].findChild(QLabel, "count")
    assert count.isHidden()


def test_the_next_day_i_knew_it_and_i_guessed(qapp, lecture):
    conn, etudes, file_id = lecture
    study_all(conn, file_id)
    flashcard, choice = cards(conn)[:2]
    for card in (flashcard, choice):
        practice_store.record(conn, card.id, True, DAILY, DAY)
    window = open_practice(conn, etudes, later(1))
    page = window.practice_page
    assert shown(page, "today_count") == "4" and "2 review(s) · 2 new · about 2 min" in texts(page)
    button(page, "start").click()
    # The reviews that are due come first.
    assert shown(page, "question") == flashcard.question
    button(page, "show_answer").click()
    assert shown(page, "next_hint") == "“I knew it”: next review in 3 day(s) · “Not yet”: tomorrow"
    button(page, "knew_it").click()
    button(page, f"choice:{choice.correct}").click()
    assert shown(page, "choice_result") == "Correct" and shown(page, "next_hint") == "Next review in 3 day(s)."
    button(page, "guessed").click()  # right, but by luck
    assert shown(page, "next_hint") == "It comes back tomorrow."
    assert page.findChild(QPushButton, "guessed") is None
    by_id = {card.id: card for card in cards(conn)}
    assert by_id[flashcard.id].due_date == later(4).isoformat()  # days later
    assert by_id[choice.id].due_date == later(2).isoformat()     # the next day
    # The guessed question comes back at the end of the session.
    assert [card.id for card in page.session.again] == [choice.id]


def test_the_translation_switch_hides_the_translations(qapp, lecture):
    conn, etudes, file_id = lecture
    study_all(conn, file_id)
    window = open_practice(conn, etudes)
    page = window.practice_page
    button(page, "start").click()
    assert shown(page, "question_translated") == "(EN) What is it?"
    page.answer_input.setText("ma réponse")
    button(page, "translation").click()  # hidden: like in the exam
    settle(page)
    assert page.findChild(QLabel, "question_translated") is None
    assert page.answer_input.text() == "ma réponse"  # what you typed stays
    button(page, "show_answer").click()
    assert "(EN) Les limites" not in texts(page.card)
    button(page, "translation").click()
    assert "(EN) Les limites" in texts(page.card)

    # With "translation_language": "none" there is nothing to hide: no switch.
    plain = MainWindow(conn, etudes, translation_language="none")
    assert plain.practice_page.translation_button.isHidden()


def test_the_keys_answer_the_questions(qapp, lecture):
    conn, etudes, file_id = lecture
    study_all(conn, file_id)
    window = open_practice(conn, etudes)
    page = window.practice_page
    window.show()
    window.activateWindow()
    qapp.processEvents()
    button(page, "start").click()
    qapp.processEvents()
    QTest.keyClicks(page.answer_input, "12")  # in the answer box, digits are typed
    assert page.answer_input.text() == "12" and not page.revealed
    QTest.keyClick(page.answer_input, Qt.Key.Key_Return)  # Enter: show the answer
    assert page.revealed
    qapp.processEvents()
    QTest.keyClick(page.card, Qt.Key.Key_2)  # 2 = "I knew it"
    assert page.session.known == 1 and page.session.progress() == (2, 4)
    qapp.processEvents()
    QTest.keyClick(page.card, Qt.Key.Key_A)  # A = the first choice shown
    assert page.chosen == page.order[0]
    QTest.keyClick(page.card, Qt.Key.Key_Return)  # Enter: the next question
    assert page.session.progress() == (3, 4)
    window.close()


def test_practise_a_lecture_by_hand_and_come_back(qapp, lecture):
    conn, etudes, file_id = lecture
    window = MainWindow(conn, etudes)
    window.practice.today = lambda: DAY
    window.show_document(file_id)
    lecture_page = window.lecture_page
    assert "4 practice question(s)" in texts(lecture_page.detail_scroll)
    button(lecture_page, "practise").click()
    page = window.practice_page
    # All 4 questions, in course order, also the ones whose section is not studied yet.
    assert window.pages.currentWidget() is page and page.session.mode == HAND
    assert page.session_heading.text() == "Cours 1 - Les limites" and page.session_progress.text() == "Question 1 of 4"
    assert page.session_back.text() == "← Cours 1 - Les limites"
    button(page, "show_answer").click()
    button(page, "knew_it").click()
    assert practice_store.answered_today(conn, DAY, "fake") == 0  # by hand: not in the 20 a day
    assert cards(conn)[0].due_date == later(1).isoformat()
    page.session_back.click()  # the back link: the lecture again
    assert window.pages.currentWidget() is lecture_page and page.session is None

    # One section's questions only.
    second = study_store.sections_of(conn, file_id)[1]
    lecture_page.list.items[f"section:{second['id']}"].click()
    assert "2 practice question(s) for this section" in texts(lecture_page.detail_scroll)
    button(lecture_page, "practise_section").click()
    assert page.session_progress.text() == "Question 1 of 2"
    assert shown(page, "question") == "[fake] Qu'est-ce que La continuité ?"


def test_remove_a_question_and_put_it_back(qapp, lecture):
    conn, etudes, file_id = lecture
    study_all(conn, file_id)
    window = open_practice(conn, etudes)
    page = window.practice_page
    button(page, "start").click()
    removed = page.session.current()
    page.remove_question()  # the "⋯" menu: "Remove this question"
    assert page.session_progress.text() == "Question 1 of 3" and page.session.current().id != removed.id
    assert [card.id for card in cards(conn, state="removed")] == [removed.id]

    window.show_lecture(file_id)
    lecture_page = window.lecture_page
    lecture_page.choose("overview")
    assert "3 practice question(s)" in texts(lecture_page.detail_scroll)
    button(lecture_page, "removed_toggle").click()  # "Removed questions (1)"
    button(lecture_page, "put_back").click()
    settle(lecture_page)
    assert "4 practice question(s)" in texts(lecture_page.detail_scroll)
    assert len(cards(conn)) == 4 and lecture_page.findChild(QPushButton, "removed_toggle") is None


def test_open_a_question_s_section(qapp, lecture):
    conn, etudes, file_id = lecture
    study_all(conn, file_id)
    window = open_practice(conn, etudes)
    page = window.practice_page
    button(page, "start").click()
    card = page.session.current()
    page.section_requested.emit(card.file_id, card.section_id)  # the "⋯" menu: "Open its section"
    assert window.pages.currentWidget() is window.lecture_page
    assert window.lecture_page.current_key == f"section:{card.section_id}"
    window.show_page(PAGE_PRACTICE)  # back: the session is still there
    assert page.views.currentIndex() == 1 and page.session.current().id == card.id


def test_a_hard_part_from_missed_questions_shows_on_the_pages(qapp, lecture):
    conn, etudes, file_id = lecture
    first = study_store.sections_of(conn, file_id)[0]
    flashcard, choice = cards(conn, section_id=first["id"])
    for card in (flashcard, choice, flashcard):
        practice_store.record(conn, card.id, False, HAND, date.today())
    window = MainWindow(conn, etudes)
    window.show_subject("Analyse")
    subject = window.subject_page
    # N1: "Review hard parts (1)" in the header shows them in the week's place.
    review = subject.findChild(QPushButton, "review_hard")
    assert review is not None and review.text() == "Review hard parts (1)"
    review.click()
    settle(subject)
    assert any("practice questions missed 3 times in 14 days" in text for text in texts(subject.group_area))


def test_lectures_without_questions_offer_a_study_pack(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    asked = []
    monkeypatch.setattr(study_control, "ask_first", lambda parent, title, *rest: asked.append(title) or True)
    (tmp_path / "Analyse").mkdir()
    make_samples.make_pdf(tmp_path / "Analyse" / "C1.pdf")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    row = analysis_store.file_rows(conn)[0]
    analysis_store.save_answer(conn, analysis_store.to_analyze(row), analysis.check_answer(ANSWER),
                               FakeProvider(), "fake")
    window = open_practice(conn, tmp_path)
    page = window.practice_page
    # K16: nothing under the subject cards until you choose one (the user's answer); then its lectures.
    assert page.findChild(Card, f"without:{row['id']}") is None
    page.choose_subject(row["subject_id"])
    # No questions at all: the group is open, with the lecture and its button.
    assert button(page, "without_toggle").text().endswith("Lectures without questions (1)")
    assert page.findChild(Card, f"without:{row['id']}") is not None
    button(page, "prepare").click()
    assert asked == ["Prepare the study pack?"]  # it asks first, as on the lecture page
    deadline = time.monotonic() + 10
    while window.study.running:
        assert time.monotonic() < deadline, "took too long"
        qapp.processEvents()
        time.sleep(0.01)
    # The pack's questions are cards now, and the lecture moved to the lectures with questions.
    settle(page)
    assert len(cards(conn)) == 4
    assert page.findChild(Card, f"lecture:{row['id']}") is not None
    assert page.findChild(Card, f"without:{row['id']}") is None
    assert "4 question(s)" in page.eyebrow.full_text


def test_subject_cards_on_the_practice_page(qapp, lecture):
    # K16 (the user: "something like that for Practice too"): "Today" stays on top (all subjects); under it the
    # subjects as cards (questions, how much known); nothing under them until you choose one (the user's answer);
    # a click shows its lectures with "Practise"; a click on the chosen card again closes them.
    conn, etudes, file_id = lecture
    window = open_practice(conn, etudes)
    page = window.practice_page
    subject = conn.execute("SELECT subject_id FROM files WHERE id = ?", (file_id,)).fetchone()[0]
    assert page.findChild(Card, "today") is not None
    card = next(found for found in page.findChildren(Card) if found.objectName() == f"subject_card:{subject}"
                and found.isVisibleTo(page))
    assert "4 question(s)" in " ".join(texts(card))
    assert page.findChild(Card, f"lecture:{file_id}") is None
    card.clicked.emit()
    settle(page)
    assert page.findChild(Card, f"lecture:{file_id}") is not None and page.subject_id() == subject
    card = next(found for found in page.findChildren(Card) if found.objectName() == f"subject_card:{subject}"
                and found.isVisibleTo(page))
    assert card.property("chosen") == "true"
    card.clicked.emit()   # again: closed
    settle(page)
    assert page.subject_id() is None
    assert not [found for found in page.findChildren(Card) if found.objectName() == f"lecture:{file_id}"
                and found.isVisibleTo(page)]
    window.close()


def test_why_the_answer_is_right_after_you_answer(qapp, lecture):
    # Q4 (stage 5): each question's short "why", written in the same call, shown only after the answer.
    conn, etudes, file_id = lecture
    assert [card.why for card in cards(conn)][:2] == ["[fake] parce que Les limites", "[fake] A est juste"]
    window = open_practice(conn, etudes)
    page = window.practice_page
    study_all(conn, file_id)
    window.practice.changed.emit()
    button(page, "start").click()
    assert page.findChild(QLabel, "why") is None                      # not before the answer
    button(page, "show_answer").click()
    assert shown(page, "why") == "Why: [fake] parce que Les limites" and shown(page, "why_translated") == "(EN) because"
    button(page, "knew_it").click()
    button(page, "choice:0").click()
    assert shown(page, "why") == "Why: [fake] A est juste"
    window.close()
    # A question made before stage 5 has no "why" (its card shows none).
    with conn:
        conn.execute("UPDATE cards SET why = NULL, why_translated = NULL")
    assert {(card.why, card.why_translated) for card in cards(conn)} == {("", "")}
