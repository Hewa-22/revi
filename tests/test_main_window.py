"""Checks for the main window and the "Show text" window."""
from datetime import date, timedelta

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from app import analysis_store, db, display_name, i18n, scanner
from app.ui.date_rows import long_date
from app.ui.main_window import PAGE_FILES, MainWindow, next_date_text
from app.ui.text_dialog import TextDialog
from app.ui.theme import theme
from app.ui.widgets import Card, SubjectChip, progress_bar
from tools import make_samples


def scan(conn, etudes):
    """Search for files and guess their names, like main.py does."""
    result = scanner.scan(conn, etudes)
    display_name.refresh_auto_names(conn, etudes, result.moved)
    return result


def card_texts(window, name: str) -> list[str]:
    """The texts of one subject card. Only the cards in the grid count: the cards replaced by a
    refresh are still there until Qt deletes them."""
    grid = window.subject_grid
    for index in range(grid.count()):
        box = grid.itemAt(index).widget()
        if isinstance(box, Card) and box.objectName() == f"subject:{name}":
            # A shortened label keeps its whole text.
            return [getattr(label, "full_text", label.text()) for label in box.findChildren(QLabel)]
    raise AssertionError(f"no card for {name}")


def test_window_shows_hint_then_files_with_display_names(qapp, tmp_path, monkeypatch):
    # French texts are easier to check in a test.
    monkeypatch.setattr(i18n, "LANGUAGE", "fr")
    conn = db.connect(":memory:")
    window = MainWindow(conn, tmp_path)
    window.show_page(PAGE_FILES)  # the table is on the Files page

    # No files yet: the hint is shown instead of the table.
    assert window.empty_label.isVisibleTo(window)
    assert not window.table.isVisibleTo(window)

    (tmp_path / "Analyse").mkdir()
    (tmp_path / "Analyse" / "chap1.pdf").write_bytes(b"chapter one")
    window.show_scan_result(scan(conn, tmp_path))

    assert window.table.isVisibleTo(window)
    assert window.table.rowCount() == 1
    assert window.table.item(0, 0).text() == "Analyse"
    assert window.table.item(0, 1).text() == "Chapitre 1"  # display name, not "chap1.pdf"
    assert "Analyse/chap1.pdf" in window.table.item(0, 1).toolTip()
    assert window.table.item(0, 2).text() == "Nouveau"
    assert "nouveaux : 1" in window.summary_label.text()


def test_file_buttons_need_a_selected_file_and_names_can_be_edited(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "fr")
    (tmp_path / "Analyse").mkdir()
    (tmp_path / "Analyse" / "chap1.pdf").write_bytes(b"chapter one")
    conn = db.connect(":memory:")
    scan(conn, tmp_path)
    window = MainWindow(conn, tmp_path)

    assert not window.show_text_button.isEnabled()
    window.table.selectRow(0)
    assert window.show_text_button.isEnabled() and window.edit_name_button.isEnabled()

    window.set_name(window.files[0]["id"], "Mon cours de limites")
    assert window.table.item(0, 1).text() == "Mon cours de limites"
    assert "nom modifié par vous" in window.table.item(0, 1).toolTip()
    window.set_name(window.files[0]["id"], "")
    assert window.table.item(0, 1).text() == "Chapitre 1"
    # The real file was not renamed.
    assert (tmp_path / "Analyse" / "chap1.pdf").exists()


def test_adding_a_subject_creates_its_folder_and_remembers_its_website(qapp, tmp_path, monkeypatch):
    from app.ui.add_subject import SOURCE_BOTH, SOURCE_FOLDER, SubjectChoice
    from app.web import sites

    monkeypatch.setattr(i18n, "LANGUAGE", "fr")
    conn = db.connect(":memory:")
    window = MainWindow(conn, tmp_path)
    window.scan_requested.connect(lambda: window.show_scan_result(scan(conn, tmp_path)))

    window.create_subject(SubjectChoice(SOURCE_FOLDER, "Analyse", ""))
    assert (tmp_path / "Analyse").is_dir()
    assert "0 fichier(s)" in card_texts(window, "Analyse")

    window.create_subject(SubjectChoice(SOURCE_BOTH, "Analyse", "https://s.ch/analyse/"))
    assert sites.subject_by_name(conn, "Analyse")["start_url"] == "https://s.ch/analyse/"
    # The card's small line now names the website.
    assert "0 fichier(s) · s.ch" in card_texts(window, "Analyse")
    assert "(0)" in window.external_button.text()


def test_subject_card_shows_how_much_is_analyzed_and_the_next_date(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    (tmp_path / "Analyse").mkdir()
    for name in ("C1.html", "C2.html"):
        (tmp_path / "Analyse" / name).write_text(f"<h1>{name}</h1>", encoding="utf-8")
    conn = db.connect(":memory:")
    scan(conn, tmp_path)
    first = analysis_store.file_rows(conn)[0]
    # One file of two is analyzed (by the pretend AI of the tests), and it gives an exam in 12 days.
    analysis_store.set_state(conn, [first["id"]], "done", "fake")
    with conn:
        conn.execute("INSERT INTO deadlines (file_id, title_fr, kind, due_date) VALUES (?, 'Examen écrit', 'examen', ?)",
                     (first["id"], (date.today() + timedelta(days=12)).isoformat()))
    window = MainWindow(conn, tmp_path)
    texts = card_texts(window, "Analyse")
    # Since Stage 9 the big number is the ring (% studied); "% analyzed" is a small line.
    assert "2 file(s)" in texts and "50% of files analyzed" in texts and "studied" in texts
    assert "Exam in 12 days" in texts


def test_next_date_texts(monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    today = date(2026, 11, 8)
    assert next_date_text("examen", "2026-11-20", today) == "Exam in 12 days"
    assert next_date_text("rendu", "2026-11-09", today) == "Next date tomorrow"
    assert next_date_text("test", "2026-11-08", today) == "Test today"
    assert next_date_text("", "", today) == "No upcoming dates"


def test_dates_use_the_digits_0_to_9_in_every_language(qapp, monkeypatch):
    sunday = date(2026, 11, 8)
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    assert long_date(sunday) == "Sunday 8 November"
    monkeypatch.setattr(i18n, "LANGUAGE", "fr")
    assert long_date(sunday) == "Dimanche 8 novembre"
    monkeypatch.setattr(i18n, "LANGUAGE", "ar")
    arabic = long_date(sunday)
    # Qt writes Arabic dates with other digits (U+0660 to U+0669): the app shows 0-9 everywhere.
    assert "8" in arabic and not any("٠" <= letter <= "٩" for letter in arabic)


def test_no_separate_title_bar(qapp, tmp_path):
    # Stage 5b: the windows draw up to their top edge (Windows 11 style). Windows draws its title
    # and its 3 buttons in an empty strip at the top.
    window = MainWindow(db.connect(":memory:"), tmp_path)
    dialog = TextDialog(tmp_path / "gone.pdf", "Gone")
    for widget in (window, dialog):
        assert widget.windowFlags() & Qt.WindowType.ExpandedClientAreaHint
        assert widget.windowFlags() & Qt.WindowType.NoTitleBarBackgroundHint
    strip = dialog.layout().itemAt(0)
    assert strip.spacerItem() is not None
    assert strip.sizeHint().height() == theme.size("titlebar-height")
    assert window.windowTitle() == i18n.t("app_name")


def test_progress_bar_and_subject_chip(qapp):
    bar = progress_bar(130, 12)
    assert bar.value() == 100 and bar.property("subject") == "2" and not bar.isTextVisible()
    assert progress_bar(-5).value() == 0
    chip = SubjectChip(3)
    assert chip.width() == chip.height() == theme.size("chip-size")
    assert not chip.grab().isNull()  # it paints without an error


def test_text_window_shows_the_text_or_the_problem(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "fr")
    path = tmp_path / "planning.html"
    make_samples.make_html(path)
    dialog = TextDialog(path, "Planning du cours")
    assert "Planning du semestre" in dialog.text_box.toPlainText()
    assert "Page web" in dialog.info_label.text()

    missing = TextDialog(tmp_path / "gone.pdf", "Gone")
    assert "fichier introuvable" in missing.info_label.text()
    assert not missing.text_box.isVisibleTo(missing)


def test_text_window_shows_a_web_page_without_the_sites_menu(qapp, tmp_path, monkeypatch):
    # Fix of 2026-11-11: the text of a web page is its lesson; the window says what is left out.
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    path = tmp_path / "dns.html"
    path.write_text("<body><nav>A01 A02 A03</nav><main><h1>DNS</h1><p>Le DNS traduit les noms.</p></main>"
                    "<footer>Copyright</footer></body>", encoding="utf-8")
    dialog = TextDialog(path, "DNS")
    assert dialog.text_box.toPlainText() == "# DNS\nLe DNS traduit les noms."
    assert "Only the lesson is shown: the site's menus, header and footer are left out" in dialog.info_label.text()
    # A page without a menu says nothing about it.
    path.write_text("<body><h1>DNS</h1><p>Le DNS traduit les noms.</p></body>", encoding="utf-8")
    assert "left out" not in TextDialog(path, "DNS").info_label.text()


def test_every_page_says_what_it_is_for(qapp, tmp_path):
    """M2: a "?" in the header of every page (the sidebar's pages, a subject, a lecture, exam mode): what the page is
    for, in the interface language."""
    import json
    from pathlib import Path

    from PySide6.QtWidgets import QPushButton

    from app.i18n import t
    from tests.test_today_page import MADE

    window = MainWindow(db.connect(":memory:"), tmp_path)
    MADE.append(window)
    pages = {window.today_page: "today", window.practice_page: "practice", window.deadlines_page: "deadlines",
             window.activities_page: "activities", window.marks_page: "marks", window.ai_page: "ai_cards",
             window.inbox_page: "inbox", window.settings_page: "settings", window.subject_page: "subject_cards",
             window.lecture_page: "lecture", window.exam_page: "exam"}
    for page, key in pages.items():
        helps = page.findChildren(QPushButton, "page_help")
        assert helps and t(f"page_help_{key}") in helps[0].toolTip(), key
    tips = [button.toolTip() for button in window.findChildren(QPushButton, "page_help")]
    assert any(t("page_help_subjects_sites") in tip for tip in tips) and any(t("page_help_files") in tip
                                                                             for tip in tips)
    for language in ("en", "fr", "ar"):
        texts = json.loads((Path("app/i18n") / f"{language}.json").read_text(encoding="utf-8"))
        assert all(texts.get(f"page_help_{key}") for key in [*pages.values(), "subjects_sites", "files"]), language
    window.close()
