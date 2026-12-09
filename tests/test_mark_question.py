"""Checks for stage 6, part O15: "What was your mark?" after an exam or a test. A quiet card the day after (the user's
answer), with its field (it takes the keyboard only when you click it), "Not out yet" (a week later, four times at
most) and "Not graded"; a subject without parts first gets them (the course's, or "Set up the parts"); a date that
several parts may take asks which; the older ones together, once; the same field in the Inbox. A pretend evening:
Tuesday 17 November 2026, 19:30 (the exam was on Monday 16)."""
from datetime import date, datetime, timedelta

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QLabel, QPushButton

from app import dates_store, db, i18n, marks, popups
from app.i18n import t
from app.ui.main_window import MainWindow
from app.ui.marks_card import needed_text
from app.ui.popup_card import MarkField
from app.ui.theme import theme
from tests.test_planner import MONDAY, add_date, add_document, add_subject
from tests.test_today_page import MADE, texts, visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

NOW = datetime(2026, 11, 17, 19, 30)
SETTINGS = marks.make_settings()


def exam_subject(conn, parts: bool = True) -> tuple[int, int]:
    """Analyse: an exam yesterday and the final exam to come; with parts, Examens 70 % (its exams) and TP 30 %."""
    subject = add_subject(conn, "Analyse")
    lecture = add_document(conn, subject, "C1.pdf", "cours", [40], found=MONDAY - timedelta(days=60))
    add_date(conn, lecture, "examen", MONDAY, "Examen n°1")
    add_date(conn, lecture, "examen", MONDAY + timedelta(days=60), "Examen final")
    if parts:
        marks.save_parts(conn, subject, [marks.PartInput(None, "Examens", 70, None, "examen"),
                                         marks.PartInput(None, "TP", 30, None, "")], False, None, None)
    return subject, lecture


def candidates(conn, now: datetime = NOW, known: set | None = None) -> list[popups.Candidate]:
    found = popups.candidates(conn, now, known=popups.known_keys(conn, now.date()) if known is None else known)
    return [each for each in found if each.kind in ("mark", "marks_old")]


def make_window(conn, tmp_path) -> MainWindow:
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    window.popups.clock = lambda: NOW
    window.popups.sound = lambda: None
    window.marks.today = lambda: NOW.date()
    return window


def mark_card(window: MainWindow):
    """The question's message, made as the check makes it, and its card."""
    (message,) = popups.save(window.conn, candidates(window.conn), NOW)
    card = window.popups.show_card(message)
    MADE.append(card)
    return message, card


def test_a_past_exam_is_asked_the_day_after_once_and_never_when_graded(qapp):
    conn = db.connect(":memory:")
    exam_subject(conn)
    assert candidates(conn, datetime(2026, 11, 16, 20, 0)) == []   # its own day: not yet
    (asked,) = candidates(conn)
    exam = next(item for item in dates_store.deadline_items(conn) if item.title == "Examen n°1")
    assert asked.key == f"mark:{exam.key}" and asked.kind == "mark" and not asked.urgent
    popups.save(conn, [asked], NOW)
    assert candidates(conn) == []                                    # made once
    # A date with its grade (or "Not graded") is never asked.
    conn.execute("DELETE FROM messages")
    part = conn.execute("SELECT id FROM mark_parts WHERE name = 'Examens'").fetchone()[0]
    marks.grade_date(conn, asked.subject_id, part, exam, 5.0, "")
    assert candidates(conn) == []


def test_the_older_ones_are_asked_together_once(qapp):
    conn = db.connect(":memory:")
    subject, lecture = exam_subject(conn)
    add_date(conn, lecture, "examen", MONDAY - timedelta(days=20), "Examen de septembre")
    add_date(conn, lecture, "test", MONDAY - timedelta(days=30), "QCM 1")
    marks.save_parts(conn, subject, [marks.PartInput(None, "Examens", 70, None, "examen"),
                                     marks.PartInput(None, "QCM", 30, None, "test")], False, None, None)
    found = candidates(conn)
    assert [each.kind for each in found] == ["mark", "marks_old"]
    old = found[1]
    assert old.data["count"] == 2 and len(old.data["keys"]) == 2
    popups.save(conn, found, NOW)
    add_date(conn, lecture, "examen", MONDAY - timedelta(days=25), "Examen d'octobre")
    assert candidates(conn) == []                                    # together only once


def test_a_date_the_parts_leave_out_is_not_asked(qapp):
    conn = db.connect(":memory:")
    subject, lecture = exam_subject(conn)
    add_date(conn, lecture, "test", MONDAY, "QCM 3")
    marks.save_parts(conn, subject, [marks.PartInput(None, "Examens", 100, None, "examen")], False, None, None)
    assert [each.data["title"] for each in candidates(conn)] == ["Examen n°1"]
    # A part whose grades you type yourself may take it: asked, with that part to choose.
    marks.save_parts(conn, subject, [marks.PartInput(None, "Examens", 70, None, "examen"),
                                     marks.PartInput(None, "Projet", 30, None, "")], False, None, None)
    assert sorted(each.data["title"] for each in candidates(conn)) == ["Examen n°1", "QCM 3"]


def test_the_card_takes_the_mark_and_says_what_it_changes(qapp, tmp_path):
    conn = db.connect(":memory:")
    exam_subject(conn)
    window = make_window(conn, tmp_path)
    said = []
    window.popups.message.connect(said.append)
    message, card = mark_card(window)
    assert not card.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus   # its field can take the keyboard
    assert t("pop_mark_title") in texts(card) and "Examen n°1 · Analyse" in texts(card)
    (field,) = card.findChildren(MarkField)
    assert field.part is None                                                # its part is known: no list
    # Not a grade: nothing saved, the field says so.
    field.edit.setText("bien")
    field.edit.returnPressed.emit()
    assert conn.execute("SELECT COUNT(*) FROM marks").fetchone()[0] == 0 and field.edit.property("problem") == "true"
    field.edit.setText("4,5")
    field.edit.returnPressed.emit()
    row = conn.execute("SELECT grade, day, date_kind, title FROM marks").fetchone()
    assert tuple(row) == (4.5, MONDAY.isoformat(), "examen", "Examen n°1")
    assert popups.get(conn, message.id).done_at is not None
    state = window.marks.state(message.subject_id)
    result = i18n.lines(t("pop_mark_saved", grade="4.5"), needed_text(state.needed, False))
    assert said == [result] and card.detail.text() == result and not field.isVisible()
    window.close()


def test_not_out_yet_asks_again_a_week_later_four_times_at_most(qapp, tmp_path):
    conn = db.connect(":memory:")
    exam_subject(conn)
    window = make_window(conn, tmp_path)
    message, card = mark_card(window)
    card.findChild(QPushButton, "popup:not_out").click()
    again = popups.get(conn, message.id)
    assert again.later_day == (NOW.date() + timedelta(days=7)).isoformat() and again.data["asked"] == 1
    assert message.id not in window.popups.cards and again.done_at is None
    assert [each.id for each in popups.postponed(conn, NOW + timedelta(days=6))] == []
    assert [each.id for each in popups.postponed(conn, NOW + timedelta(days=7))] == [message.id]
    for _ in range(3):
        window.popups.answer(message.id, "not_out")
    assert popups.get(conn, message.id).done_at is not None   # the fourth time: it stops asking
    window.close()


def test_not_graded_takes_the_date_out_of_the_waiting_ones(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject, _ = exam_subject(conn)
    window = make_window(conn, tmp_path)
    assert window.marks.state(subject).waiting
    message, card = mark_card(window)
    card.findChild(QPushButton, "popup:not_graded").click()
    assert tuple(conn.execute("SELECT grade, level FROM marks").fetchone()) == (None, None)
    assert window.marks.state(subject).waiting == [] and popups.get(conn, message.id).done_at is not None
    window.close()


def test_a_subject_without_parts_gets_them_first(qapp, tmp_path, monkeypatch):
    conn = db.connect(":memory:")
    subject, lecture = exam_subject(conn, parts=False)
    conn.executemany("INSERT INTO grading_rules (file_id, component, weight_percent) VALUES (?, ?, ?)",
                     [(lecture, "Examen écrit", 60), (lecture, "TP", 40)])
    window = make_window(conn, tmp_path)
    message, card = mark_card(window)
    assert card.findChildren(MarkField) == [] and any("Examen écrit" in text for text in texts(card))
    card.findChild(QPushButton, "popup:use_parts").click()
    assert [row[0] for row in conn.execute("SELECT name FROM mark_parts ORDER BY position")] == ["Examen écrit", "TP"]
    card = window.popups.cards[message.id]   # the card again, now with its field
    MADE.append(card)
    assert card.findChildren(MarkField)
    # Without the course's parts: "Set up the parts" opens the parts window.
    conn.execute("DELETE FROM mark_parts")
    conn.execute("DELETE FROM grading_rules")
    asked = []
    monkeypatch.setattr(window.marks, "edit_parts", lambda subject_id, proposed=False: asked.append(subject_id))
    card = window.popups.show_card(popups.get(conn, message.id))
    MADE.append(card)
    assert t("pop_mark_no_parts") in " ".join(texts(card))
    card.findChild(QPushButton, "popup:set_parts").click()
    assert asked == [subject]
    window.close()


def test_a_date_several_parts_may_take_asks_which(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject, lecture = exam_subject(conn, parts=False)
    conn.execute("DELETE FROM deadlines")
    add_date(conn, lecture, "test", MONDAY, "QCM de la semaine")
    marks.save_parts(conn, subject, [marks.PartInput(None, "TE1", 50, None, "test"),
                                     marks.PartInput(None, "TE2", 50, None, "test")], False, None, None)
    window = make_window(conn, tmp_path)
    _message, card = mark_card(window)
    (field,) = card.findChildren(MarkField)
    assert [field.part.itemText(number) for number in range(field.part.count())] == ["TE1", "TE2"]
    field.edit.setText("5")
    field.edit.returnPressed.emit()      # no part chosen: nothing saved
    assert conn.execute("SELECT COUNT(*) FROM marks").fetchone()[0] == 0 and field.part.property("problem") == "true"
    field.part.setCurrentIndex(1)
    field.edit.returnPressed.emit()
    part = conn.execute("SELECT mark_parts.name FROM marks JOIN mark_parts ON mark_parts.id = marks.part_id").fetchone()
    assert part[0] == "TE2"
    window.close()


def test_the_inbox_row_has_the_same_field(qapp, tmp_path):
    from app.ui.main_window import PAGE_INBOX

    conn = db.connect(":memory:")
    exam_subject(conn)
    window = make_window(conn, tmp_path)
    window.inbox_page.clock = lambda: NOW
    (message,) = popups.save(conn, candidates(conn), NOW)
    window.show_page(PAGE_INBOX)
    (field,) = visible(window.inbox_page, MarkField, f"inbox_mark:{message.id}")
    assert field.edit.maximumWidth() == theme.size("mark-field-width")   # a short field (the batch of stage 6)
    field.edit.setText("A")
    field.edit.returnPressed.emit()
    assert tuple(conn.execute("SELECT grade, level FROM marks").fetchone()) == (None, "A")
    assert popups.get(conn, message.id).done_at is not None
    assert visible(window.inbox_page, MarkField) == [] and t("inbox_done") in texts(window.inbox_page)
    window.close()


def test_a_grade_typed_on_the_marks_card_answers_the_question(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject, _ = exam_subject(conn)
    window = make_window(conn, tmp_path)
    message, _card = mark_card(window)
    exam = next(item for item in dates_store.deadline_items(conn) if item.title == "Examen n°1")
    part = conn.execute("SELECT id FROM mark_parts WHERE name = 'Examens'").fetchone()[0]
    window.marks.grade_date(subject, part, exam, "5.5")
    assert popups.get(conn, message.id).done_at is not None and message.id not in window.popups.cards
    window.close()


def test_the_old_ones_open_the_marks_page(qapp, tmp_path):
    conn = db.connect(":memory:")
    _subject, lecture = exam_subject(conn)
    conn.execute("UPDATE deadlines SET due_date = ? WHERE title_fr = 'Examen n°1'",
                 ((MONDAY - timedelta(days=40)).isoformat(),))
    window = make_window(conn, tmp_path)
    (message,) = popups.save(conn, candidates(conn), NOW)
    assert message.kind == "marks_old"
    card = window.popups.show_card(message)
    MADE.append(card)
    assert t("pop_marks_old_line", count=1) in texts(card)
    card.findChild(QPushButton, "popup:marks").click()
    assert window.pages.currentWidget() is window.marks_page and popups.get(conn, message.id).done_at is not None
    window.close()


def test_a_card_without_a_field_never_takes_the_keyboard(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    tp = add_document(conn, subject, "tp1.pdf", "tp", [60])
    add_date(conn, tp, "rendu", date(2026, 11, 16), "Rendu TP1")
    window = make_window(conn, tmp_path)
    window.popups.check()
    (card,) = window.popups.cards.values()
    MADE.append(card)
    assert card.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert card.findChildren(QComboBox) == [] and card.findChildren(QLabel)
    window.close()
