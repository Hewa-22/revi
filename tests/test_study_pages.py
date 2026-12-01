"""Checks for part 5j (stage 5): the study pages. P35 the focus timer (a sleep is a pause, the lengths of Settings,
the app's own title bar, the translated minutes); P36 the notes of a renamed part (still shown, also in the Fiche de
cours); P37 six small things (the header's count, the reader's "where did I stop", a PDF that cannot open, F3's
ticks and "Continue", Enter in F3's window, an unticked part after a new analysis)."""
from datetime import datetime
from functools import partial

import pymupdf
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from app import analysis, analysis_store, already_studied, db, fiche, i18n, notes_store, progress_store, study_store
from app.ai.fake import FakeProvider
from app.ui import focus_timer
from app.ui.already_studied_dialog import AlreadyStudiedDialog
from app.ui.focus_timer import FocusTimer, Lengths, TimerWindow, lengths_of, timer_tip
from app.ui.lecture_page import NOTES
from app.ui.main_window import MainWindow
from app.ui.note_box import NoteBox
from app.ui.reader import ReaderWindow
from app.ui.widgets import ElidedLabel
from tests.test_planner import add_document, add_subject
from tests.test_progress import Clock, run
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)
from tests.test_warm_pages import ANSWER, settle, texts, visible
from tests.test_warm_pages import lecture  # noqa: F401  (a fixture: one analyzed lecture, two sections)

NOW = datetime(2026, 11, 25, 20, 0)


def seconds_of(conn, section_id: int) -> int:
    return progress_store.section_progress(conn, [section_id])[section_id].seconds


# ----- P35, the focus timer -----

def test_a_sleep_during_a_block_is_a_pause(qapp, lecture):
    conn, _etudes, file_id = lecture
    section = study_store.sections_of(conn, file_id)[0]
    clock = Clock()
    timer = FocusTimer(conn, clock)
    timer.start(section["id"], section["title_fr"], "Analyse", 0)
    run(timer, clock, 10 * 60)
    clock.now += 2 * 3600                     # the lid closed for two hours
    timer.tick()
    assert timer.paused and timer.slept and round(timer.elapsed()) == 10 * 60
    assert timer.phase == "focus" and seconds_of(conn, section["id"]) == 0   # not a whole block saved
    timer.resume()
    run(timer, clock, 5 * 60)
    timer.stop()
    assert seconds_of(conn, section["id"]) == 15 * 60


def test_a_stop_right_after_a_sleep_counts_only_until_the_sleep(qapp, lecture):
    conn, _etudes, file_id = lecture
    section = study_store.sections_of(conn, file_id)[0]
    clock = Clock()
    timer = FocusTimer(conn, clock)
    timer.start(section["id"], section["title_fr"], "Analyse", 0)
    run(timer, clock, 20)
    clock.now += 4 * 60
    timer.tick()                              # a gap of 4 minutes: paused at 20 s
    timer.resume()
    run(timer, clock, 25 * 60)
    clock.now += 600                          # asleep again, then Stop before the next tick
    timer.stop()
    assert seconds_of(conn, section["id"]) == 25 * 60 + 20


def test_a_block_saves_at_most_its_length(qapp, lecture):
    conn, _etudes, file_id = lecture
    section = study_store.sections_of(conn, file_id)[0]
    clock = Clock()
    timer = FocusTimer(conn, clock)
    timer.start(section["id"], section["title_fr"], "Analyse", 0)
    run(timer, clock, focus_timer.BLOCK_SECONDS - 10)
    clock.now += 25                           # past the block's end, with no tick in between (under the gap)
    timer.stop()
    assert seconds_of(conn, section["id"]) == focus_timer.BLOCK_SECONDS


def test_a_break_goes_on_during_a_sleep(qapp, lecture):
    conn, _etudes, file_id = lecture
    section = study_store.sections_of(conn, file_id)[0]
    clock = Clock()
    timer = FocusTimer(conn, clock)
    timer.start(section["id"], section["title_fr"], "Analyse", 0)
    run(timer, clock, focus_timer.BLOCK_SECONDS)
    assert timer.phase == "break"
    clock.now += 3600                         # asleep during the break: a rest too
    timer.tick()
    assert timer.phase == "waiting" and not timer.paused


def test_the_timer_follows_the_plans_lengths_in_settings(qapp, lecture):
    conn, etudes, file_id = lecture
    config = {"planner": {"block_minutes": 25, "break_minutes": 5, "long_break_minutes": 20,
                          "blocks_before_long_break": 3}}
    assert lengths_of(config) == Lengths(25 * 60, 5 * 60, 20 * 60, 3)
    assert lengths_of(None) == Lengths()       # the defaults: 50 + 10, 30 after 2
    assert timer_tip(lengths_of(config)) == "25 minutes of study, then a 5-minute break"
    section = study_store.sections_of(conn, file_id)[0]
    clock = Clock()
    timer = FocusTimer(conn, clock, settings=partial(lengths_of, config))
    timer.start(section["id"], section["title_fr"], "Analyse", 0)
    assert timer.length() == 25 * 60
    run(timer, clock, 25 * 60)
    assert (timer.phase, timer.length()) == ("break", 5 * 60)
    config["planner"]["block_minutes"] = 40     # changed in Settings: the next block follows
    timer.next_block()
    assert timer.length() == 40 * 60
    timer.stop()

    window = MainWindow(conn, etudes, planner_settings={"block_minutes": 30, "break_minutes": 10})
    MADE.append(window)
    window.progress.start_timer(study_store.document(conn, file_id), section)
    timer_window = window.progress.timer_window
    assert timer_window.time_label.text() == "30:00"
    # P35: the app's own title bar, like every window of the app.
    assert timer_window.windowFlags() & Qt.WindowType.ExpandedClientAreaHint
    window.show_document(file_id)
    page = window.lecture_page
    page.choose(f"section:{section['id']}")
    settle(page)
    timer_window.close()


def test_the_timers_stopped_line_is_translated(qapp, lecture, monkeypatch):
    conn, _etudes, file_id = lecture
    section = study_store.sections_of(conn, file_id)[0]
    clock = Clock()
    timer = FocusTimer(conn, clock)
    window = TimerWindow(timer)
    MADE.append(window)
    monkeypatch.setattr(i18n, "LANGUAGE", "ar")
    timer.start(section["id"], section["title_fr"], "Analyse", 0)
    run(timer, clock, 20)
    clock.now += 7 * 60
    timer.tick()                              # paused by a sleep: the window says so
    assert window.phase_label.text() == i18n.t("timer_slept")
    timer.resume()
    run(timer, clock, 3 * 60)
    timer.stop()
    assert "min" not in window.phase_label.text() and "دقائق" in window.phase_label.text()


# ----- P36, the notes of a renamed part -----

def test_the_note_of_a_renamed_part_stays_with_its_old_title(qapp, lecture):
    conn, etudes, file_id = lecture
    first, second = study_store.sections_of(conn, file_id)
    notes_store.save(conn, file_id, second["id"], "f(a) = lim f(x)")
    # Renamed and on other pages: it left (R8a: renamed on the same pages, it would be found again).
    renamed = dict(ANSWER, sections=[ANSWER["sections"][0], dict(ANSWER["sections"][1], title_fr="La continuité en a",
                                                                 start_page=3, end_page=3)])
    row = analysis_store.file_rows(conn)[0]
    analysis_store.save_answer(conn, analysis_store.to_analyze(row), analysis.check_answer(renamed), FakeProvider(),
                               "fake")
    assert notes_store.left_notes(conn, file_id) == [(second["id"], "La continuité")]
    window = MainWindow(conn, etudes)
    MADE.append(window)
    window.show_document(file_id)
    page = window.lecture_page
    page.choose(NOTES)
    settle(page)
    shown = texts(page.detail_scroll)
    assert i18n.t("notes_left_parts") in shown and "La continuité" in shown
    assert visible(page, NoteBox, f"note:{second['id']}").toPlainText() == "f(a) = lim f(x)"   # still yours to edit
    # The Fiche de cours too: after the lecture's parts, with the old title.
    subject_id = conn.execute("SELECT subject_id FROM files WHERE id = ?", (file_id,)).fetchone()[0]
    notes = fiche.fiche_notes(conn, subject_id)
    assert [note[2:] for note in notes] == [["La continuité", "f(a) = lim f(x)", True]]
    page_html = fiche.fiche_html("Analyse", 0, fiche.fiche_data(conn, subject_id), [], NOW, True, notes)
    assert "f(a) = lim f(x)" in page_html and "La continuité" in page_html
    assert "no longer in this document" in page_html


# ----- P37, six small things -----

def test_the_lecture_header_counts_only_the_parts_to_study(qapp, lecture):
    conn, etudes, file_id = lecture
    first, second = study_store.sections_of(conn, file_id)
    study_store.set_for_study(conn, second["id"], False)     # light yellow: not for studying
    window = MainWindow(conn, etudes)
    MADE.append(window)
    window.show_document(file_id)
    page = window.lecture_page
    assert "0 of 1 sections studied" in page.meta_label.text()
    progress_store.mark_studied(conn, first["id"], True)
    page.refresh()
    assert "1 of 1 sections studied" in page.meta_label.text()


def test_a_click_on_a_section_does_not_move_where_you_stopped(qapp, tmp_path):
    path = tmp_path / "C1.pdf"
    document = pymupdf.open()
    for _ in range(4):
        document.new_page()
    document.save(path)
    document.close()
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    file_id = add_document(conn, subject, "C1.pdf", "cours", [30])
    reader = ReaderWindow(conn, file_id, path, "C1", 3)
    MADE.append(reader)
    assert study_store.reading_page(conn, file_id) is None    # opened at a section's page: not yet
    assert reader.stay_timer.isActive()
    reader._stayed()                                         # what the timer does after a while on the page
    assert study_store.reading_page(conn, file_id) == 3
    reader.go_to(1)                                          # another section's click: not at once
    assert study_store.reading_page(conn, file_id) == 3
    reader.turn(1)                                           # a page you turned to: at once
    assert study_store.reading_page(conn, file_id) == 2 and not reader.stay_timer.isActive()
    reader.close()


def test_a_pdf_that_cannot_open_says_why(qapp, lecture, monkeypatch):
    conn, etudes, file_id = lecture
    window = MainWindow(conn, etudes)
    MADE.append(window)
    asked = []
    window.ask_reader = lambda title, text, buttons: asked.append((text, [key for key, *_ in buttons])) or "close"
    path = etudes / study_store.document(conn, file_id)["rel_path"]
    locked = pymupdf.open(path)
    locked.save(path.with_name("locked.pdf"), encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="u")
    locked.close()
    path.with_name("locked.pdf").replace(path)
    window.open_reader(file_id, 1)
    assert not window.readers and asked[-1][1] == ["open", "close"] and "password" in asked[-1][0]
    path.unlink()                                            # moved away since the last search for files
    window.open_reader(file_id, 1)
    assert not window.readers and asked[-1][1] == ["close"] and "no longer where it was" in asked[-1][0]
    path.write_bytes(b"not a pdf at all")
    window.open_reader(file_id, 1)
    assert not window.readers and "cannot be read" in asked[-1][0]


def test_studied_before_the_app_is_not_the_last_thing_you_did():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    first = add_document(conn, subject, "a01/cours.pdf", "cours", [30, 30])
    ticked = add_document(conn, subject, "a02/cours.pdf", "cours", [30, 30])
    add_document(conn, subject, "a03/cours.pdf", "cours", [30, 30])
    one = study_store.sections_of(conn, first)[0]
    conn.execute("UPDATE sections SET studied_at = '2026-11-20T18:00:00' WHERE id = ?", (one["id"],))
    shown = [document.id for document in already_studied.documents(conn, "Analyse")]
    already_studied.save(conn, {ticked}, shown, NOW)          # F3: ticked today, after the part studied in the app
    rows = study_store.documents(conn, "Analyse")
    point = progress_store.continue_point(conn, rows)
    # "Continue": where you really stopped (before P37: the lecture after the ticked one, a03).
    assert point.row["id"] == first and point.number == 2
    assert progress_store.last_studied(conn) == (subject, "2026-11-20T18:00:00")


def test_enter_in_the_f3_date_field_does_not_save(qapp):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    add_document(conn, subject, "a01/cours.pdf", "cours", [30])
    dialog = AlreadyStudiedDialog(conn, ["Analyse"], NOW.date())
    MADE.append(dialog)
    dialog.show()
    dialog.before.setFocus()
    QTest.keyClick(dialog.before, Qt.Key.Key_Return)
    assert dialog.isVisible() and dialog.result() == 0
    dialog.reject()


def test_a_shortened_name_keeps_its_ellipsis_at_its_end_in_arabic(qapp):
    # The batch of stage 5: the timer's French title, shortened in the Arabic interface, showed its "…" at its start.
    label = ElidedLabel()
    label.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    label.resize(60, 20)
    label.set_full_text("Notation scientifique et calcul avec les puissances de 10")
    assert label.text().startswith("‏⁨") and label.text().endswith("…")
    label.resize(2_000, 20)
    label.set_full_text(label.full_text)                  # (a hidden label gets no resize event)
    assert label.text() == "‏Notation scientifique et calcul avec les puissances de 10"   # whole: as before
    label.deleteLater()


def test_a_part_you_unticked_stays_unticked_after_a_new_analysis():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    lecture_id = add_document(conn, subject, "a01/cours.pdf", "cours", [])
    sections = [analysis.Section(source=1, title_fr=title, est_minutes=20, difficulty=2, keywords_en=[], keywords_fr=[])
                for title in ("Partie A", "Partie B")]
    analysis_store._merge_sections(conn, lecture_id, analysis.Answer(sections=sections))
    shown = [document.id for document in already_studied.documents(conn, "Analyse")]
    already_studied.save(conn, {lecture_id}, shown, NOW)
    part_b = study_store.sections_of(conn, lecture_id)[1]
    progress_store.mark_studied(conn, part_b["id"], False)    # you unticked it in the app
    more = sections + [analysis.Section(source=1, title_fr="Partie C", est_minutes=20, difficulty=2, keywords_en=[],
                                        keywords_fr=[])]
    analysis_store._merge_sections(conn, lecture_id, analysis.Answer(sections=more))
    assert [section["studied_at"] is not None for section in study_store.sections_of(conn, lecture_id)] == [
        True, False, True]                                   # only the new part C is studied by itself
