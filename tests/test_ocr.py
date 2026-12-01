"""Checks for Stage 7: Windows OCR for scans and photos, and the image fallback.
Most tests use a pretend OCR; two read the sample scan with the real Windows OCR (free, on this
PC, no internet) and are skipped where it is not available."""
import tempfile
import time
from pathlib import Path

import pymupdf
import pytest

from app import analysis_store, db, i18n, ocr, ocr_store, scanner
from app.ui import analysis_control
from app.ui.main_window import MainWindow
from app.ui.ocr_control import HelperRunner
from app.ui.text_dialog import TextDialog
from tools import make_samples

LESSON = "Série 4 : dérivées\nExamen écrit : mardi 15 décembre 2026 (60 % de la note), TP : 40 %."


def windows_ocr_works() -> bool:
    try:
        ocr.windows_recognizer(ocr.LANGUAGE)
    except ocr.OcrUnavailable:
        return False
    return True


needs_windows_ocr = pytest.mark.skipif(not windows_ocr_works(), reason="Windows OCR is not available here")


def wait_until(qapp, condition, seconds=20):
    """Let Qt work (the background thread sends its messages) until `condition()` is true."""
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "took too long"
        qapp.processEvents()
        time.sleep(0.01)


def scanned_pdf(path: Path, pages: int) -> Path:
    """A scanned PDF with this many pages (each one a small picture)."""
    picture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 80), 0)
    picture.clear_with(200)
    document = pymupdf.open()
    for _ in range(pages):
        page = document.new_page()
        page.insert_image(page.rect, pixmap=picture)
    document.save(path)
    return path


class PretendRunner:
    """Plays the small OCR program: always gives `answer`, and counts the files it read."""

    def __init__(self, answer: dict):
        self.answer = answer
        self.read: list[str] = []

    def __call__(self, path: Path) -> dict:
        self.read.append(path.name)
        return dict(self.answer)


# ----- reading -----

def test_pages_are_read_in_order_with_page_lines(tmp_path):
    path = scanned_pdf(tmp_path / "scan.pdf", 2)
    pages = iter(["Chapitre 1 : les limites, une limite décrit une fonction", "Chapitre 2 : la continuité des fonctions"])
    result = ocr.read_file(path, recognize=lambda _picture: next(pages))
    assert (result.status, result.pages) == ("ok", 2)
    assert result.text.index("=== Page 1 ===") < result.text.index("Chapitre 1") < result.text.index("=== Page 2 ===")


def test_almost_no_text_means_page_images_are_needed(tmp_path):
    path = scanned_pdf(tmp_path / "notes.pdf", 3)
    assert ocr.read_file(path, recognize=lambda _picture: "x y").status == "too_little"


def test_a_damaged_file_cannot_be_read(tmp_path):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"not a pdf at all")
    assert ocr.read_file(path, recognize=lambda _picture: LESSON).status == "failed"


def test_scanned_pages_are_drawn_at_their_own_resolution(tmp_path):
    # Drawn bigger than the scan itself, Windows read "40 %" as "40 0/0" (checked on 2026-11-08).
    path = tmp_path / "scan.pdf"
    make_samples.make_scanned_pdf(path)  # a picture of 150 dpi
    with pymupdf.open(path) as document:
        assert round(ocr.page_dpi(document[0])) == 150
    with pymupdf.open() as document:
        assert ocr.page_dpi(document.new_page()) == ocr.DPI  # no picture: the usual resolution


@needs_windows_ocr
def test_windows_reads_the_sample_scan(tmp_path):
    path = tmp_path / "scan.pdf"
    make_samples.make_scanned_pdf(path)
    result = ocr.read_file(path)
    assert result.status == "ok" and result.language == "fr-FR"
    assert "Série 4 : dérivées" in result.text and "(60 % de la note), TP : 40 %." in result.text


@needs_windows_ocr
def test_the_small_ocr_program_answers_in_json(tmp_path):
    path = tmp_path / "photo.png"
    make_samples.make_photo(path)
    answer = HelperRunner()(path)
    assert answer["status"] == "ok" and "dérivées" in answer["text"]


# ----- in the app -----

def course_with_a_scan(tmp_path, pages: int = 1):
    """The Analyse subject with one scanned PDF, found by a scan."""
    (tmp_path / "Analyse").mkdir()
    scanned_pdf(tmp_path / "Analyse" / "scan_0001.pdf", pages)
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    return conn


def test_a_scan_is_read_then_analyzed_like_any_file(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    conn = course_with_a_scan(tmp_path)
    runner = PretendRunner({"status": "ok", "text": "=== Page 1 ===\n" + LESSON, "pages": 1, "language": "fr-FR"})
    window = MainWindow(conn, tmp_path, ai_settings={"max_calls_per_day": 15}, ocr_runner=runner)
    assert window.analysis.state(window.files[0]) == "waiting"  # not measured yet
    finished = []
    window.ocr.finished.connect(lambda: finished.append(True))

    window.ocr.start()
    assert window.table.item(0, 3).text() == "Reading text…"  # while Windows reads it
    wait_until(qapp, lambda: finished)
    assert runner.read == ["scan_0001.pdf"]
    assert ocr_store.result_for(conn, window.files[0]["sha256"])["status"] == "ok"

    # Now it has text: the analysis sends the OCR text.
    window.analysis.queue(window.analysis.waiting_rows())
    wait_until(qapp, lambda: window.analysis.thread is None and not window.analysis.queued_count())
    assert "Série 4 : dérivées" in window.analysis.provider.calls[0]
    window.refresh()
    assert window.analysis.state(window.files[0]) == "done"

    # Read only once: the next search finds nothing to read.
    window.ocr.start()
    assert window.ocr.thread is None and runner.read == ["scan_0001.pdf"]


def test_a_scan_without_text_offers_its_page_images(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    # The page images go to a temporary folder: here, one of this test only.
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    conn = course_with_a_scan(tmp_path, pages=12)
    runner = PretendRunner({"status": "too_little", "text": "", "pages": 12, "language": "fr-FR"})
    window = MainWindow(conn, tmp_path, ocr_runner=runner)
    window.ocr.start()
    wait_until(qapp, lambda: window.ocr.thread is None)
    assert window.analysis.state(window.files[0]) == "needs_images"
    assert window.table.item(0, 3).text() == "Needs page images"

    # "Analyze file" asks first; Cancel sends nothing.
    asked = []

    def answer(*arguments, send: bool):
        asked.append(arguments[1:4])  # (name, images, pages)
        return send

    monkeypatch.setattr(analysis_control.ask_analysis, "ask_images", lambda *a: answer(*a, send=False))
    window.analysis.ask_files([window.files[0]["id"]])
    assert window.analysis.provider.calls == []

    monkeypatch.setattr(analysis_control.ask_analysis, "ask_images", lambda *a: answer(*a, send=True))
    window.analysis.ask_files([window.files[0]["id"]])
    wait_until(qapp, lambda: window.analysis.thread is None and not window.analysis.queued_count())
    assert asked[-1] == ("Scan 0001", 10, 12)
    # At most 10 page images, and the AI is told it gets only the first 10.
    assert window.analysis.provider.image_calls == [[f"page-{number:02d}.png" for number in range(1, 11)]]
    assert "Only its first 10 of 12 pages are given." in window.analysis.provider.calls[0]
    window.refresh()
    assert window.analysis.state(window.files[0]) == "done"
    assert list(temporary.iterdir()) == []  # the page images were deleted after the call


def test_windows_ocr_missing_saves_nothing(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    conn = course_with_a_scan(tmp_path)
    runner = PretendRunner({"status": "unavailable", "note": "no text recognition language is installed in Windows"})
    window = MainWindow(conn, tmp_path, ocr_runner=runner)
    window.ocr.start()
    wait_until(qapp, lambda: window.ocr.thread is None)
    assert ocr_store.result_for(conn, window.files[0]["sha256"]) is None
    assert "no text recognition language" in window.ocr.status_text()
    # It is not tried again in a loop (only after the app starts again).
    window.ocr.start()
    assert runner.read == ["scan_0001.pdf"]


def test_a_reading_stopped_by_closing_the_app_saves_nothing(qapp, tmp_path):
    conn = course_with_a_scan(tmp_path)
    window = MainWindow(conn, tmp_path, ocr_runner=PretendRunner({"status": "cancelled"}))
    window.ocr.start()
    wait_until(qapp, lambda: window.ocr.thread is None)
    assert ocr_store.result_for(conn, window.files[0]["sha256"]) is None
    assert ocr_store.waiting(conn)  # read again at the next start


def test_the_text_window_shows_what_ocr_read(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    path = tmp_path / "scan.pdf"
    make_samples.make_scanned_pdf(path)
    dialog = TextDialog(path, "Scan", None, {"status": "ok", "text": LESSON})
    assert "Série 4 : dérivées" in dialog.text_box.toPlainText()
    assert "Windows text recognition (OCR)" in dialog.info_label.text()
    dialog = TextDialog(path, "Scan", None, {"status": "too_little", "text": "x"})
    assert "Analyze file" in dialog.info_label.text()


def test_measured_states_follow_the_ocr_result(tmp_path):
    conn = course_with_a_scan(tmp_path)
    row = analysis_store.file_rows(conn)[0]
    analysis_store.measure(conn, tmp_path, [row])
    assert analysis_store.state_of(analysis_store.file_rows(conn)[0], "fake") == "no_text"
    for status, state in (("ok", "waiting"), ("too_little", "needs_images"), ("failed", "no_text")):
        ocr_store.save(conn, row["sha256"], ocr.OcrResult(status, LESSON if status == "ok" else "", 1))
        analysis_store.measure(conn, tmp_path, analysis_store.file_rows(conn))
        assert analysis_store.state_of(analysis_store.file_rows(conn)[0], "fake") == state, status
