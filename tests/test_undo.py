"""Checks for M3: Undo after a tick, "Mark the past ones done" or the delete of a date or an activity: the rows
come back as they were; the done message offers it for 10 seconds (Ctrl+Z too)."""
from datetime import date, timedelta

from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QPushButton

from app import dates_store, db
from app.i18n import t
from app.ui import dates_control, toast
from app.ui.main_window import MainWindow
from tests.test_planner import MONDAY, add_date, add_document, add_subject
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)


def item_titled(conn, title: str):
    return next(item for item in dates_store.deadline_items(conn, include_removed=True) if item.title == title)


def test_the_rows_come_back_as_they_were():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    tp = add_document(conn, subject, "tp1.pdf", "tp", [60])
    add_date(conn, tp, "rendu", MONDAY + timedelta(days=2), "Rendu TP1")
    item = item_titled(conn, "Rendu TP1")
    before = dates_store.snapshot(conn, [item])
    dates_store.set_done(conn, item, True)
    assert item_titled(conn, "Rendu TP1").done
    dates_store.restore(conn, before)
    assert not item_titled(conn, "Rendu TP1").done
    # One of yours, deleted: it comes back with its own id.
    dates_store.save_deadline(conn, None, subject, "examen", "Mon examen", (MONDAY + timedelta(days=9)).isoformat(),
                              "08:15")
    mine = item_titled(conn, "Mon examen")
    before = dates_store.snapshot(conn, [mine])
    dates_store.delete(conn, mine)
    assert all(each.title != "Mon examen" for each in dates_store.deadline_items(conn))
    dates_store.restore(conn, before)
    back = item_titled(conn, "Mon examen")
    assert back.own_id == mine.own_id and back.due_time == "08:15" and not back.done


def test_undo_in_the_done_message(qapp, tmp_path, monkeypatch):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    tp = add_document(conn, subject, "tp1.pdf", "tp", [60])
    add_date(conn, tp, "rendu", date.today() + timedelta(days=2), "Rendu TP1")
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    window.dates.set_done(item_titled(conn, "Rendu TP1"), True)
    button = window.toast.findChild(QPushButton, "toast_undo")
    assert window.toast.text() == t("undo_done", title="Rendu TP1") and not button.isHidden()
    assert window.toast.timer.interval() == toast.UNDO_MS
    button.click()
    assert not item_titled(conn, "Rendu TP1").done and window.toast.text() == t("undone") and button.isHidden()
    assert not window.toast.undo_now()               # once only
    # A delete, then Ctrl+Z (the window's Undo shortcut) while the message is there.
    monkeypatch.setattr(dates_control, "ask_delete", lambda parent, item: True)
    window.dates.delete(item_titled(conn, "Rendu TP1"))
    assert all(each.title != "Rendu TP1" for each in dates_store.deadline_items(conn))
    keys = [shortcut for shortcut in window.findChildren(QShortcut)
            if shortcut.key() == QKeySequence(QKeySequence.StandardKey.Undo)]
    assert keys
    keys[0].activated.emit()
    assert any(each.title == "Rendu TP1" for each in dates_store.deadline_items(conn))
    # Too late: after the message went away, nothing to undo.
    window.dates.set_done(item_titled(conn, "Rendu TP1"), True)
    window.toast.fade_away()
    assert not window.toast.undo_now() and item_titled(conn, "Rendu TP1").done
    window.close()


def test_mark_the_past_ones_done_is_one_undo(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    tp = add_document(conn, subject, "tp1.pdf", "tp", [60])
    for day, title in ((1, "Rendu A"), (2, "Rendu B")):
        add_date(conn, tp, "rendu", date.today() - timedelta(days=day), title)
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    window.dates.set_all_done([item_titled(conn, "Rendu A"), item_titled(conn, "Rendu B")])
    assert window.toast.text() == t("undo_all_done", count=2)
    assert window.toast.undo_now()
    assert not item_titled(conn, "Rendu A").done and not item_titled(conn, "Rendu B").done
    window.close()
