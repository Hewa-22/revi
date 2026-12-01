"""Checks for asking, the queue, the daily limit and the windows, with the pretend AI."""
import time
from datetime import datetime, timedelta

import pytest
from PySide6.QtCore import Qt

from app import analysis_store, db, i18n, scanner
from app.ai.fake import FakeProvider
from app.ai.provider import NotAvailable
from app.ui import analysis_control
from app.ui.analysis_control import AnalysisController
from app.ui.ai_page import AiPage
from app.ui.week_cards import TickCard
from app.ui.crawl_report import CrawlReportDialog
from app.ui.main_window import MainWindow
from app.ui.tray import TrayIcon
from app.web.crawler import CrawlSettings
from tools import make_samples


def wait_until(qapp, condition, seconds=10):
    """Let Qt work (the background thread sends its messages) until `condition()` is true."""
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "took too long"
        qapp.processEvents()
        time.sleep(0.01)


@pytest.fixture
def course(tmp_path):
    """Two course files in Analyse, already found by a scan."""
    folder = tmp_path / "Analyse"
    folder.mkdir()
    (folder / "C1.html").write_text("<h1>Limites</h1><p>Examen le 26.01.2027</p>", encoding="utf-8")
    (folder / "C2.html").write_text("<h1>Dérivées</h1><p>Série 2 à rendre</p>", encoding="utf-8")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    return conn, tmp_path


def controller(conn, etudes, provider, **settings):
    return AnalysisController(conn, etudes, {"max_calls_per_day": 15, **settings}, "en", provider)


def test_queued_files_are_analyzed_and_a_restart_makes_no_new_call(qapp, course):
    conn, etudes = course
    provider = FakeProvider()
    control = controller(conn, etudes, provider)
    control.queue(control.waiting_rows())
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    # Two small pages of one subject: ONE call.
    assert len(provider.calls) == 1
    assert {control.state(row) for row in control.rows()} == {"done"}
    names = sorted(row["display_name"] for row in db.list_files(conn))
    assert names == ["[fake] Dérivées", "[fake] Limites"]
    assert conn.execute("SELECT outcome FROM ai_calls").fetchall()[0]["outcome"] == "ok"

    # "Restart": a new controller on the same database. Nothing is sent again.
    again = controller(conn, etudes, provider)
    again.after_scan()
    assert again.thread is None and len(provider.calls) == 1


def test_new_files_are_announced_once_and_nothing_is_sent(qapp, course):
    conn, etudes = course
    provider = FakeProvider()
    control = controller(conn, etudes, provider)
    announced = []
    control.new_waiting.connect(announced.append)
    control.after_scan()
    assert announced == [2]
    control.after_scan()                 # already said: the badges keep showing them
    assert announced == [2] and provider.calls == []
    assert {control.state(row) for row in control.rows()} == {"waiting"}


def page_for(control) -> AiPage:
    page = AiPage(control)
    page.refresh()
    return page


def test_enter_never_starts_an_analysis(qapp, course):
    conn, etudes = course
    page = page_for(controller(conn, etudes, FakeProvider()))
    assert not page.start_button.isDefault() and not page.start_button.autoDefault()


def test_enter_and_esc_cancel_the_big_cost_and_the_limit_questions(qapp, course, monkeypatch):
    """P12: in M1's big-cost warning and in the daily limit's question, Enter and Esc cancel: sending only by a
    click ("Send without these" and "Spread over the next days" send today's calls too)."""
    conn, _etudes = course
    asked = []
    monkeypatch.setattr(analysis_control.ask_analysis, "question",
                        lambda *_args, **options: asked.append(options) or options.get("escape") or options["safe"])
    files = [analysis_store.to_analyze(row) for row in analysis_store.file_rows(conn)]
    assert analysis_control.ask_analysis.ask_big_cost(None, files, FakeProvider(), {}) == "cancel"
    assert analysis_control.ask_analysis.ask_about_limit(None, 20, 3, 15) is None
    assert [(options["safe"], options.get("escape", "cancel")) for options in asked] == [("cancel", "cancel")] * 2


@pytest.mark.parametrize("confirm, sent", [(False, 0), (True, 1)])
def test_start_needs_a_second_yes(qapp, course, monkeypatch, confirm, sent):
    conn, etudes = course
    monkeypatch.setattr(analysis_control.ask_analysis, "confirm_analyze_all", lambda parent, files, provider: confirm)
    provider = FakeProvider()
    control = controller(conn, etudes, provider)
    page_for(control).start()
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    assert len(provider.calls) == sent
    expected = {"done"} if confirm else {"waiting"}
    assert {control.state(row) for row in control.rows()} == expected


@pytest.mark.parametrize("answer, sent", [(False, 0), (True, 1)])
def test_files_left_in_the_queue_are_only_sent_again_after_asking(qapp, course, monkeypatch, answer, sent):
    conn, etudes = course
    # Like quitting during an analysis: the files are still "queued" in the database.
    analysis_store.set_state(conn, [row["id"] for row in analysis_store.file_rows(conn)], "queued")
    questions = []
    monkeypatch.setattr(analysis_control.ask_analysis, "ask_resume",
                        lambda parent, count: questions.append(count) or answer)

    provider = FakeProvider()
    control = controller(conn, etudes, provider)  # the "next start"
    control.after_scan()
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    assert questions == [2] and len(provider.calls) == sent
    assert {control.state(row) for row in control.rows()} == ({"done"} if answer else {"waiting"})
    control.after_scan()
    assert questions == [2]  # asked only once per start


def test_only_the_ticked_files_are_analyzed_the_others_wait(qapp, course):
    conn, etudes = course
    provider = FakeProvider()
    control = controller(conn, etudes, provider)
    page = page_for(control)
    cards = [card for card in page.findChildren(TickCard) if card.objectName().startswith("ai_file:")]
    assert [card.title_label.text() for card in cards] == ["Cours 1", "Cours 2"] and len(page.ticked_ids()) == 2
    assert "2 web page(s)" in page.estimate.text()
    cards[1].set_ticked(False)                              # the total follows at once
    assert "1 web page(s)" in page.estimate.text()
    page.start()                                            # one file: no second question
    wait_until(qapp, lambda: control.thread is None)
    states = {row["rel_path"]: control.state(row) for row in control.rows()}
    assert states == {"Analyse/C1.html": "done", "Analyse/C2.html": "waiting"}
    page.tick_all(Qt.CheckState.Unchecked)
    assert not page.start_button.isEnabled() and page.ticked_ids() == []


def test_daily_limit_spreads_the_rest_to_the_next_days(qapp, tmp_path, monkeypatch):
    (tmp_path / "Analyse").mkdir()
    for number in (1, 2, 3):
        # PDFs are never grouped: one call each.
        make_samples.make_pdf(tmp_path / "Analyse" / f"C{number}.pdf")
        (tmp_path / "Analyse" / f"C{number}.pdf").write_bytes(
            (tmp_path / "Analyse" / f"C{number}.pdf").read_bytes() + b"%" + str(number).encode())
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    questions = []
    monkeypatch.setattr(analysis_control.ask_analysis, "ask_about_limit",
                        lambda parent, calls, left, limit: questions.append((calls, left, limit)) or "spread")

    provider = FakeProvider()
    control = controller(conn, tmp_path, provider, max_calls_per_day=1)
    control.request(control.waiting_rows())
    assert questions == [(3, 1, 1)]
    wait_until(qapp, lambda: control.thread is None)
    assert len(provider.calls) == 1 and control.queued_count() == 2 and control.limit_reached
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    assert "tomorrow" in control.status_text()

    # "Continue anyway" for the next request lets those files go over today's limit.
    control.over_limit_ids.update(row["id"] for row in control.rows() if control.state(row) == "queued")
    control.start()
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    assert len(provider.calls) == 3


def test_not_available_pauses_the_queue_for_an_hour(qapp, course, monkeypatch):
    conn, etudes = course
    provider = FakeProvider()
    provider.fail_next = NotAvailable("limit", "You've hit your limit")
    control = controller(conn, etudes, provider)
    control.queue(control.waiting_rows())
    wait_until(qapp, lambda: control.thread is None)
    assert control.pauses[control.provider.name].reason == "limit" and control.queued_count() == 2
    assert control.paused_until > datetime.now() + timedelta(minutes=50)
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    assert "usage limit" in control.status_text()

    control.start()  # still paused: nothing is sent
    assert control.thread is None and len(provider.calls) == 1
    control.pauses[control.provider.name].until = datetime.now() - timedelta(seconds=1)  # one hour later...
    control.start()
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    assert len(provider.calls) == 2 and {control.state(row) for row in control.rows()} == {"done"}


def test_a_file_changed_after_the_scan_is_not_sent(qapp, course):
    conn, etudes = course
    provider = FakeProvider()
    control = controller(conn, etudes, provider)
    rows = control.waiting_rows()
    (etudes / "Analyse" / "C1.html").write_text("<h1>Autre version</h1>", encoding="utf-8")
    control.queue(rows)
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    states = {row["rel_path"]: control.state(row) for row in control.rows()}
    # Only C2 was sent; C1 will be offered again after the next search.
    assert states == {"Analyse/C1.html": "waiting", "Analyse/C2.html": "done"}
    assert len(provider.calls) == 1 and "Autre version" not in provider.calls[0]


def test_stop_puts_the_queue_back_to_waiting(qapp, course):
    conn, etudes = course
    control = controller(conn, etudes, FakeProvider())
    analysis_store.set_state(conn, [row["id"] for row in control.waiting_rows()], "queued")
    control.stop()
    assert {control.state(row) for row in control.rows()} == {"waiting"}


def test_main_window_shows_scans_as_no_text_after_measuring(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    (tmp_path / "Analyse").mkdir()
    make_samples.make_photo(tmp_path / "Analyse" / "photo.png")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    window = MainWindow(conn, tmp_path)
    window.analysis.after_scan()  # measures the photo: no text
    assert window.table.item(0, 3).text() == "No text yet (scan)"
    assert window.analyze_button.text() == "Analyze waiting files (0)"


def test_main_window_shows_the_ai_name_its_translation_and_the_results(qapp, course, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "fr")
    conn, etudes = course
    window = MainWindow(conn, etudes, ai_settings={"max_calls_per_day": 15})
    assert window.table.item(0, 3).text() == "En attente"
    window.analysis.queue(window.analysis.waiting_rows())
    wait_until(qapp, lambda: window.analysis.thread is None and not window.analysis.queued_count())
    window.refresh()
    assert window.table.item(0, 1).text() == "[fake] Limites\n(EN) [fake] Limites"
    assert "analyse IA" in window.table.item(0, 1).toolTip()
    assert window.table.item(0, 3).text() == "Fait"
    window.table.selectRow(0)
    assert window.show_analysis_button.isEnabled() and not window.analyze_file_button.isEnabled()

    from app.ui.analysis_dialog import AnalysisDialog
    dialog = AnalysisDialog(conn, window.files[0]["id"], "Limites", True)
    text = dialog.browser.toPlainText()
    assert "Limites" in text and "26.01.2027" in text and "à vérifier" in text


def test_report_window_offers_the_analysis(qapp, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    conn = db.connect(":memory:")
    dialog = CrawlReportDialog(conn, None, CrawlSettings(), [], "2 web page(s) ≈ 9 000 tokens, about 1 AI call(s).")
    assert "Later, only new or changed pages" in dialog.offer_label.text()
    dialog._choose()
    assert dialog.choice == "choose"
    assert CrawlReportDialog(conn, None, CrawlSettings(), [], "").choice == "later"


def test_tray_badge_and_tooltip(qapp, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    tray = TrayIcon(qapp)
    tray.set_last_scan("10:30")
    tray.set_waiting(4)
    assert "10:30" in tray.toolTip() and "4 file(s) waiting" in tray.toolTip()
    tray.set_waiting(0)
    assert "waiting" not in tray.toolTip()


def test_nothing_is_sent_while_the_start_question_is_open(qapp, course, monkeypatch):
    # Review fix: a search ran while "Continue the analysis?" was open, and sent the old files.
    conn, etudes = course
    analysis_store.set_state(conn, [row["id"] for row in analysis_store.file_rows(conn)], "queued")
    provider = FakeProvider()
    control = controller(conn, etudes, provider)
    started_meanwhile = []

    def answer_cancel_after_a_search(parent, count):
        control.after_scan()  # the 30-minute search runs while you read the question
        started_meanwhile.append(control.thread is not None)
        return False          # you answer "Cancel (send nothing)"

    monkeypatch.setattr(analysis_control.ask_analysis, "ask_resume", answer_cancel_after_a_search)
    control.after_scan()
    wait_until(qapp, lambda: control.thread is None)
    assert started_meanwhile == [False] and provider.calls == []
    assert {control.state(row) for row in control.rows()} == {"waiting"}


def test_fiches_are_updated_once_when_the_run_ends(qapp, tmp_path):
    # Review fix: the fiche was rebuilt after each call, so "What changed" only showed the last call.
    (tmp_path / "Analyse").mkdir()
    for number in (1, 2, 3):  # 3 PDFs = 3 calls
        path = tmp_path / "Analyse" / f"C{number}.pdf"
        make_samples.make_pdf(path)
        path.write_bytes(path.read_bytes() + b"%" + str(number).encode())
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    window = MainWindow(conn, tmp_path, ai_settings={"max_calls_per_day": 15})
    runs_ended = []
    window.analysis.results_saved.connect(lambda: runs_ended.append(len(window.analysis.provider.calls)))
    window.analysis.queue(window.analysis.waiting_rows())
    wait_until(qapp, lambda: window.analysis.thread is None and not window.analysis.queued_count())
    assert runs_ended == [3]  # once, after the third call
    changes = conn.execute("SELECT changes FROM fiches").fetchone()["changes"]
    assert "First version" in changes or "Première version" in changes


@pytest.mark.parametrize("answer, sent, ticked", [("cancel", 0, 2), ("without", 0, 0), ("all", 1, 0)])
def test_a_big_cost_is_said_first(qapp, course, monkeypatch, answer, sent, ticked):
    """M1: from BIG_COST tokens a warning first, with the biggest files: "Send without these" leaves them for later
    (unticked; here they are all the files), "Send all", or nothing. No second question after it."""
    conn, etudes = course
    provider = FakeProvider()
    control = controller(conn, etudes, provider)
    files = [analysis_store.to_analyze(row) for row in control.rows()]
    monkeypatch.setattr(analysis_control.ask_analysis, "BIG_COST", analysis_control.ask_analysis.total_tokens(files,
                                                                                                          provider))
    seen = []

    def big(parent, shown, provider_, names):
        seen.append(sorted(names.values()))
        return answer

    monkeypatch.setattr(analysis_control.ask_analysis, "ask_big_cost", big)
    monkeypatch.setattr(analysis_control.ask_analysis, "confirm_analyze_all", lambda *_args: pytest.fail("asked twice"))
    page = page_for(control)
    page.start()
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    assert len(seen) == 1 and len(seen[0]) == 2 and len(provider.calls) == sent
    assert len(page.ticked_ids()) == ticked
