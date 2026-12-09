"""Checks for part 5f (stage 3, O16): the files' text is read by a small program of its own (app/read.py), in the
background, so the window's thread never reads a file before an AI call. The real small program runs here; the
other tests read in their own process (tests/conftest.py)."""
import threading
import time
from datetime import date

import pytest

from app import analysis, analysis_store, db, extract, read, reading, scanner, study, study_store
from app.ai.fake import FakeProvider
from app.ui.analysis_control import AnalysisController, ReadThread
from tests.test_study import Answers, lecture  # noqa: F401  (pytest uses it: one analyzed lecture)
from tools import make_samples

REAL_RUN = reading.run_program   # the real small program (tests/conftest.py replaces it in every test)


def wait_until(qapp, condition, seconds=20):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "took too long"
        qapp.processEvents()
        time.sleep(0.01)


# ----- the small program -----

def test_the_small_program_reads_files_and_draws_pages(tmp_path):
    make_samples.make_pdf(tmp_path / "C1.pdf")
    (tmp_path / "page.html").write_text("<h1>Limites</h1><p>Une limite décrit une fonction.</p>", encoding="utf-8")
    (tmp_path / "broken.pdf").write_bytes(b"not a pdf at all")
    reader = reading.Reader(run=REAL_RUN)
    pdf, page, broken = reader.texts([tmp_path / "C1.pdf", tmp_path / "page.html", tmp_path / "broken.pdf"])
    assert pdf["status"] == "ok" and pdf["text"] == extract.extract(tmp_path / "C1.pdf").text and not pdf["scanned"]
    assert page["status"] == "ok" and "Une limite décrit une fonction." in page["text"]   # accents as they are
    assert (broken["status"], broken["reason"]) == ("failed", "damaged")
    folder = tmp_path / "pages"
    folder.mkdir()
    names, pages = reader.images(tmp_path / "C1.pdf", folder, 1)
    assert (names, pages) == (["page-01.png"], 2) and (folder / "page-01.png").stat().st_size > 0


def test_a_request_it_cannot_do_says_why(tmp_path):
    assert read.answer({"images": {"file": str(tmp_path / "none.pdf"), "folder": str(tmp_path), "limit": 1}})["error"]
    with pytest.raises(reading.ReadFailed):
        reading.Reader(run=REAL_RUN).images(tmp_path / "none.pdf", tmp_path, 1)


def test_a_stopped_reading_raises_cancelled(tmp_path):
    reader = reading.Reader(run=REAL_RUN)
    reader.cancel()
    with pytest.raises(reading.Cancelled):
        reader.texts([tmp_path / "C1.pdf"])


# ----- the analysis: read in the background, then sent -----

class Watched:
    """Reads in this process, and notes in which thread; `gate` holds the reading until the test lets it go."""

    def __init__(self):
        self.threads: list[bool] = []
        self.gate = threading.Event()
        self.gate.set()

    def __call__(self, reader, request):
        self.threads.append(threading.current_thread() is threading.main_thread())
        assert self.gate.wait(10)
        return read.answer(request)


@pytest.fixture
def course(tmp_path, monkeypatch):
    (tmp_path / "Analyse").mkdir()
    make_samples.make_pdf(tmp_path / "Analyse" / "C1.pdf")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    watched = Watched()
    monkeypatch.setattr(reading, "run_program", watched)
    return conn, tmp_path, watched


def test_the_window_never_reads_a_file_before_a_call(qapp, course):
    conn, etudes, watched = course
    provider = FakeProvider()
    control = AnalysisController(conn, etudes, {"max_calls_per_day": 15}, "en", provider)
    watched.gate.clear()
    control.queue(control.waiting_rows())
    assert isinstance(control.thread, ReadThread) and control.running   # start() did not wait for the reading
    assert provider.calls == []
    watched.gate.set()
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    assert watched.threads == [False] and len(provider.calls) == 1   # read in the background, then sent
    assert {control.state(row) for row in control.rows()} == {"done"}


def test_stop_while_its_files_are_read(qapp, course):
    conn, etudes, watched = course
    provider = FakeProvider()
    control = AnalysisController(conn, etudes, {"max_calls_per_day": 15}, "en", provider)
    watched.gate.clear()
    control.queue(control.waiting_rows())
    control.stop_current()
    assert control.reader.cancelled
    watched.gate.set()
    wait_until(qapp, lambda: control.thread is None)
    assert provider.calls == [] and {control.state(row) for row in control.rows()} == {"waiting"}


def test_a_file_the_program_cannot_read_is_failed(qapp, course, monkeypatch):
    conn, etudes, _watched = course

    def silent(reader, request):
        raise reading.ReadFailed("the reading program gave no answer: exit code 3")

    monkeypatch.setattr(reading, "run_program", silent)
    control = AnalysisController(conn, etudes, {"max_calls_per_day": 15}, "en", FakeProvider())
    control.queue(control.waiting_rows())
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    row, = control.rows()
    assert control.state(row) == "failed" and "exit code 3" in row["analysis_note"]


# ----- the study products: read in their own thread -----

def test_a_study_request_reads_its_lecture_in_its_thread(qapp, lecture, monkeypatch):  # noqa: F811
    from app.ui.main_window import MainWindow

    conn, etudes, file_id = lecture
    watched = Watched()
    monkeypatch.setattr(reading, "run_program", watched)
    answers = Answers(monkeypatch, yes=True)
    window = MainWindow(conn, etudes)
    row = study_store.document(conn, file_id)
    section = study_store.sections_of(conn, file_id)[1]
    window.study.explain(row, section, "en")
    wait_until(qapp, lambda: not window.study.running)
    # Its text, then (Q5) its pages drawn as pictures: both in the request's own thread.
    assert answers.asked == ["Explain this section?"] and watched.threads == [False, False]
    assert "Section to explain: La continuité" in window.analysis.provider.calls[-1]
    window.close()
    window.deleteLater()


def test_a_lecture_without_text_sends_nothing(qapp, lecture, monkeypatch):  # noqa: F811
    from app.ui.main_window import MainWindow

    conn, etudes, file_id = lecture
    monkeypatch.setattr(reading, "run_program", lambda reader, request: {"files": [{"status": "ok", "text": " "}]})
    Answers(monkeypatch, yes=True)
    window = MainWindow(conn, etudes)
    window.study.make_pack(study_store.document(conn, file_id))
    wait_until(qapp, lambda: not window.study.running)
    assert window.analysis.provider.calls == []
    assert window.study.problem == "The text of this file cannot be read, so nothing can be sent."
    assert analysis_store.calls_today(conn, date.today(), "fake") == 0
    assert conn.execute("SELECT COUNT(*) FROM ai_calls").fetchone()[0] == 0   # nothing in the log either
    window.close()
    window.deleteLater()


def test_an_explanations_estimate_is_its_pages_share():
    sections = [{"start_page": 1, "end_page": 4}, {"start_page": 5, "end_page": 10}]
    assert study.part_chars(10_000, sections[1], sections, 150_000) == 7_000   # pages 4 to 10 of 10
    assert study.part_chars(10_000, {"start_page": None, "end_page": None}, sections, 150_000) == 10_000
    assert study.part_chars(10_000, sections[0], sections, 3_000) == 3_000      # never more than one call
    assert analysis.MAX_IMAGES == 10 and read.IMAGE_SIDE == 1568
