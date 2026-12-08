"""Checks for M5: your notes on a whole document and on a section: kept as you type, shown in the lecture page ("My
notes", each section's card), in the Fiche de cours (its "What changed" box stays), found by the search; they stay
with their file when a website renames it (K22)."""
from PySide6.QtWidgets import QPushButton

from app import fiche, notes_store, search, versions
from app.ui.lecture_page import NOTES
from app.ui.main_window import MainWindow
from app.ui.note_box import NoteBox
from tests.test_fiche import pdf_text
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)
from tests.test_versions import FOLDER, LESSON, NOW, bin_of, row_of, site
from tests.test_warm_pages import lecture  # noqa: F401  (a fixture: one analyzed lecture, two sections)
from tests.test_warm_pages import settle, texts, visible


def section_ids(conn, file_id: int) -> list[int]:
    return [row[0] for row in conn.execute("SELECT id FROM sections WHERE file_id = ? ORDER BY position", (file_id,))]


def test_a_note_is_kept_as_you_type_and_an_empty_one_goes(qapp, lecture):
    conn, _etudes, file_id = lecture
    box = NoteBox(conn, file_id, notes_store.DOCUMENT)
    box.show()
    box.setPlainText("Le chapitre 3 n'est pas à l'examen")
    assert notes_store.note(conn, file_id) == ""          # a moment after the last key
    assert box.timer.isActive()
    box.hide()                                              # or when the box closes
    assert notes_store.note(conn, file_id) == "Le chapitre 3 n'est pas à l'examen"
    first = section_ids(conn, file_id)[0]
    notes_store.save(conn, file_id, first, "Formule clé")
    assert notes_store.notes_of(conn, file_id) == {0: "Le chapitre 3 n'est pas à l'examen", first: "Formule clé"}
    notes_store.save(conn, file_id, first, "  \n")
    assert notes_store.notes_of(conn, file_id) == {0: "Le chapitre 3 n'est pas à l'examen"}
    box.deleteLater()


def test_my_notes_in_the_lecture_page(qapp, lecture):
    conn, etudes, file_id = lecture
    window = MainWindow(conn, etudes)
    MADE.append(window)
    window.show_document(file_id)
    page = window.lecture_page
    assert NOTES in page.list.items and page.current_key != NOTES    # shown only when you choose it
    first, second = section_ids(conn, file_id)
    changed = []
    page.notes_changed.connect(lambda: changed.append(True))
    # A section's card has its own box.
    page.choose(f"section:{second}")
    box = visible(page, NoteBox, f"note:{second}")
    box.setPlainText("La continuité : f(a) = lim f(x)")
    box.save()
    assert notes_store.note(conn, file_id, second) == "La continuité : f(a) = lim f(x)" and changed
    assert window.notes_timer.isActive()                    # the Fiche de cours follows a little later
    # "My notes": the whole document's box, then the notes of its sections, each opening its section.
    page.choose(NOTES)
    settle(page)
    assert visible(page, NoteBox, "note:0").toPlainText() == ""
    assert "La continuité : f(a) = lim f(x)" in texts(page.detail_scroll)
    assert visible(page, QPushButton, f"note_open:{first}") is None
    visible(page, QPushButton, f"note_open:{second}").click()
    assert page.current_key == f"section:{second}" and page.list.current() == f"section:{second}"
    assert visible(page, NoteBox, f"note:{second}").toPlainText() == "La continuité : f(a) = lim f(x)"
    window.notes_timer.stop()
    window.close()


def test_the_fiche_shows_the_notes_and_keeps_what_changed(qapp, lecture):
    conn, etudes, file_id = lecture
    subject = conn.execute("SELECT id, name, color FROM subjects").fetchone()
    path = fiche.update_fiche(conn, etudes, subject)
    before = conn.execute("SELECT changes FROM fiches").fetchone()[0]
    notes_store.save(conn, file_id, notes_store.DOCUMENT, "Le chapitre 3 n'est pas à l'examen")
    notes_store.save(conn, file_id, section_ids(conn, file_id)[0], "Revoir la définition epsilon-delta")
    assert fiche.update_fiche(conn, etudes, subject) is not None   # a note rebuilds the fiche
    text = pdf_text(path)
    assert "Le chapitre 3 n'est pas à l'examen" in text and "Revoir la définition epsilon-delta" in text
    assert "My note" in text
    assert text.index("Les limites") < text.index("Revoir la définition")   # under its section
    assert conn.execute("SELECT changes FROM fiches").fetchone()[0] == before   # not a change of the course
    assert fiche.update_fiche(conn, etudes, subject) is None                  # then left alone


def test_the_search_finds_a_note_and_opens_its_place(qapp, lecture):
    conn, etudes, file_id = lecture
    first = section_ids(conn, file_id)[0]
    notes_store.save(conn, file_id, first, "Penser à la règle de L'Hôpital")
    notes_store.save(conn, file_id, notes_store.DOCUMENT, "Chapitre 3 pas à l'examen\nune deuxième ligne")
    hits = search.find(conn, "hopital")
    assert [(hit.kind, hit.section_id) for hit in hits] == [("note", first)]
    assert hits[0].title == "Penser à la règle de L'Hôpital" and hits[0].where.endswith("Les limites")
    window = MainWindow(conn, etudes)
    MADE.append(window)
    window.open_hit(hits[0])
    assert window.lecture_page.current_key == f"section:{first}"
    whole = search.find(conn, "chapitre 3")[0]
    assert whole.kind == "note" and whole.title == "Chapitre 3 pas à l'examen"
    window.open_hit(whole)
    assert window.lecture_page.current_key == NOTES
    window.close()


def test_a_renamed_file_keeps_its_notes_and_a_copy_with_a_note_is_left_apart(tmp_path):
    etudes = tmp_path / "Etudes"
    conn, _subject = site(etudes, {
        "semaine-4-a0d7a061.pdf": (LESSON, "removed"),
        "semaine-4_Rb0UahkZSv.pdf": (LESSON, "ok"),
        "semaine-5-2ef04e3e.pdf": (LESSON[:30], "removed"),
        "semaine-5_gBDoCh7GFV.pdf": (LESSON[:30], "ok"),
    })
    old = row_of(conn, f"{FOLDER}/semaine-4-a0d7a061.pdf")
    notes_store.save(conn, old["id"], notes_store.DOCUMENT, "Le routage tombe à l'examen")
    notes_store.save(conn, row_of(conn, f"{FOLDER}/semaine-5_gBDoCh7GFV.pdf")["id"], 0, "Écrit sur la nouvelle copie")
    _recycle, trash = bin_of(etudes)
    joined = versions.join_renamed(conn, etudes, NOW, trash)
    assert [new for _old, new in joined] == [f"{FOLDER}/semaine-4_Rb0UahkZSv.pdf"]
    assert notes_store.note(conn, row_of(conn, f"{FOLDER}/semaine-4_Rb0UahkZSv.pdf")["id"]) == \
        "Le routage tombe à l'examen"
    assert row_of(conn, f"{FOLDER}/semaine-5-2ef04e3e.pdf") is not None
