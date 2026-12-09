"""Checks for M4: the quick search (no internet, no AI): words without accents or case, every word must be there;
the box at the top of the sidebar, Ctrl+F, and a result opens its place."""
import json
from datetime import date, timedelta

from PySide6.QtGui import QKeySequence, QShortcut

from app import db, i18n, search
from app.ui.main_window import MainWindow
from app.ui.search_box import SearchBox
from tests.test_planner import add_date, add_document, add_subject
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)


def course(conn) -> tuple[int, int]:
    subject = add_subject(conn, "Électronique")
    lecture = add_document(conn, subject, "C3.pdf", "cours", [30, 30])
    conn.execute("UPDATE files SET ai_name = 'Cours 3 - Théorème de Thévenin' WHERE id = ?", (lecture,))
    conn.execute("UPDATE sections SET title_fr = 'Équivalent de Norton', keywords_fr = ? WHERE file_id = ? AND position = 2",
                 (json.dumps(["source de courant", "résistance interne"]), lecture))
    add_date(conn, lecture, "rendu", date.today() + timedelta(days=4), "Rendu du TP 4")
    return subject, lecture


def test_words_find_lectures_sections_and_dates():
    conn = db.connect(":memory:")
    subject, lecture = course(conn)
    assert search.plain("Thévenin") == "thevenin"
    hits = search.find(conn, "thevenin")
    assert [(hit.kind, hit.file_id) for hit in hits] == [("lecture", lecture)]
    section = search.find(conn, "RESISTANCE interne")       # a keyword, any case, without accents
    assert [hit.kind for hit in section] == ["section"] and section[0].where == "Électronique · Cours 3 - Théorème de Thévenin"
    assert [hit.kind for hit in search.find(conn, "rendu tp")] == ["date"]
    assert [hit.kind for hit in search.find(conn, "electro")] == ["subject"] and search.find(conn, "zzz") == []
    assert search.find(conn, "e") == []                    # one letter: nothing yet


def test_the_box_at_the_top_of_the_sidebar_opens_the_place(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject, lecture = course(conn)
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    box = window.search_box
    assert window.sidebar.layout().indexOf(box) == 0
    keys = [shortcut for shortcut in window.findChildren(QShortcut)
            if shortcut.key() == QKeySequence(QKeySequence.StandardKey.Find)]
    assert keys
    box.setText("norton")
    box.run()
    assert [hit.kind for hit in box.hits] == ["section"] and box.model.rowCount() == 1
    box._first()                                             # Enter: the first result
    assert window.pages.currentIndex() == window.pages.indexOf(window.lecture_page) and box.text() == ""
    assert window.lecture_page.chosen[lecture].startswith("section:")
    box.setText("rendu")
    box.run()
    box._open(box.hits[0])                                   # a date: its page, its subject chosen
    assert window.pages.currentWidget() is window.deadlines_page and window.deadlines_page.cards.current == subject
    box.setText("electronique")
    box.run()
    box._open(box.hits[0])
    assert window.pages.currentWidget() is window.subject_page
    box.setText("nothing like this")
    box.run()
    assert box.hits == [] and box.model.rowCount() == 1      # "Nothing found"
    box.completer.popup().hide()   # an open list would hide the next tests' tooltips
    window.close()


def test_a_shortened_line_keeps_its_dots_at_its_own_end(qapp, monkeypatch):
    """The checks of 2026-11-21: in Arabic a long French line lost its end and showed "…" before its start; each
    line is one isolated run now (FSI), so its "…" follows its own direction."""
    monkeypatch.setattr(i18n, "LANGUAGE", "ar")
    conn = db.connect(":memory:")
    course(conn)
    box = SearchBox(conn)
    box.setText("thevenin")
    box.run()
    assert box.model.item(0).text() == "\u2068Cours 3 - Théorème de Thévenin  ·  Électronique"
    box.completer.popup().hide()
    box.deleteLater()
