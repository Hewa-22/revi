"""Checks for part 5i (stage 3): the AI queue. P33: a product asked again on its lecture's page is never made twice,
"Stop" is kept until the next part of a long file (or the call about to start), and each part of a long file is kept
as it arrives. P34: every page of a call with several must get its own answer, else it is sent alone, and a stop
that is not about the account makes the file "failed" the third time. The pretend AI, no internet."""
import threading
from datetime import date

import pytest

from app import analysis, analysis_store, study_store
from app.ai.claude_cli import ClaudeCliProvider
from app.ai.fake import FakeProvider
from app.ai.provider import NotAvailable
from app.ui.main_window import MainWindow
from tests.test_ai_fixes import long_file  # noqa: F401  (a fixture: one long web page, cut into parts)
from tests.test_analysis_control import controller, wait_until
from tests.test_analysis_control import course  # noqa: F401  (a fixture: two small web pages, found by a scan)
from tests.test_study import Answers, lecture  # noqa: F401  (a fixture: one analyzed lecture)
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the windows are deleted after each test)


# ----- P33: a product never made twice -----

def test_a_product_asked_again_on_its_page_leaves_the_queue(qapp, lecture, monkeypatch):  # noqa: F811
    conn, etudes, file_id = lecture
    Answers(monkeypatch, yes=True)
    window = MainWindow(conn, etudes)
    MADE.append(window)
    row = study_store.document(conn, file_id)
    provider = window.analysis.provider
    asked, extract = [], provider.extract

    def noted(text, instructions, schema, stop=None, purpose="analysis"):
        asked.append(sorted(schema["properties"]))
        return extract(text, instructions, schema, stop, purpose)

    provider.extract = noted
    window.analysis.held = True   # "Remind me next time": the AI page's queue waits
    window.study.make_products([(row, ["summary", "before"])], ["en"], release=False)
    study_store.add_pending(conn, file_id, ["summary", "glossary"], ["en"])   # kept for the next days too
    assert [request.extra["parts"] for request in window.study.product_queue] == [["before", "summary"]]

    window.study.make_again(row, "summary")   # asked on the lecture's page: made now
    assert [request.extra["parts"] for request in window.study.product_queue] == [["before"]]
    assert study_store.pending_list(conn)[0][2] == ["glossary"]
    wait_until(qapp, lambda: not window.study.running)
    window.analysis.held = False
    window.study.go_on()
    wait_until(qapp, lambda: not window.study.running and not window.study.product_queue
               and not study_store.pending_count(conn))
    assert asked == [["summary"], ["goals", "introduction"], ["glossary"]]   # each part once
    pack = study_store.pack_for(conn, row["sha256"], "fake")
    assert pack.summary and pack.goals and pack.glossary


def test_a_part_waiting_in_the_queue_is_not_queued_again(qapp, lecture, monkeypatch):  # noqa: F811
    conn, etudes, file_id = lecture
    window = MainWindow(conn, etudes)
    MADE.append(window)
    row = study_store.document(conn, file_id)
    window.analysis.held = True
    window.study.make_products([(row, ["summary"])], ["en"], release=False)
    window.study.make_products([(row, ["summary", "before"])], ["en"], release=False)
    assert [request.extra["parts"] for request in window.study.product_queue] == [["summary"], ["before"]]
    window.analysis.held = False
    window.study.go_on()   # the summary is being made now: asked again, it is not queued again
    window.study.make_products([(row, ["summary"])], ["en"])
    assert [request.extra["parts"] for request in window.study.product_queue] == [["before"]]
    wait_until(qapp, lambda: not window.study.running and not window.study.product_queue)


# ----- P33: "Stop" is kept; each part is kept as it arrives -----

def test_stop_between_two_parts_sends_no_further_part(qapp, long_file):  # noqa: F811
    conn, etudes = long_file
    provider = FakeProvider(max_chars_per_call=300)
    first_call, go_on = threading.Event(), threading.Event()

    def hold_the_first(number):
        if number == 1:
            first_call.set()
            assert go_on.wait(10)

    provider.on_call = hold_the_first
    control = controller(conn, etudes, provider)
    control.queue(control.waiting_rows())
    wait_until(qapp, first_call.is_set)
    control.stop_current()   # while part 1 is being sent: the pretend AI has no process to kill
    go_on.set()
    wait_until(qapp, lambda: control.thread is None)
    assert len(provider.calls) == 1   # part 2 was never sent
    assert {control.state(row) for row in control.rows()} == {"waiting"}
    assert [row["part"] for row in conn.execute("SELECT part FROM analysis_parts")] == [1]   # part 1 is kept

    control.queue(control.waiting_rows())   # asked again: only the missing parts
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    assert "(part 1 of" not in "".join(provider.calls[1:]) and {control.state(row) for row in control.rows()} == {"done"}


def test_each_part_is_kept_as_it_arrives(qapp, long_file):  # noqa: F811
    conn, etudes = long_file
    provider = FakeProvider(max_chars_per_call=300)
    third_call, go_on = threading.Event(), threading.Event()

    def hold_the_third(number):
        if number == 3:
            third_call.set()
            assert go_on.wait(10)

    provider.on_call = hold_the_third
    control = controller(conn, etudes, provider)
    control.queue(control.waiting_rows())
    wait_until(qapp, third_call.is_set)
    wait_until(qapp, lambda: len(conn.execute("SELECT part FROM analysis_parts").fetchall()) == 2)
    assert control.thread is not None   # kept while the file is still being sent (the app could be closed now)
    go_on.set()
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())


def test_a_stop_just_before_the_call_sends_nothing(tmp_path, monkeypatch):
    provider = ClaudeCliProvider({}, tmp_path, command=["claude.exe"])
    stop = threading.Event()
    stop.set()

    def no_process(*args, **kwargs):
        raise AssertionError("a call was started after Stop")

    monkeypatch.setattr("app.ai.provider.subprocess.Popen", no_process)
    with pytest.raises(NotAvailable) as stopped:
        provider.extract("text", "rules", {}, stop=stop)
    assert stopped.value.reason == "cancelled"


# ----- P34: every page gets its own answer -----

class LeavesOut(FakeProvider):
    """Answers a call of several pages without the document of the ones in `missing` (or with every number + 1)."""

    def __init__(self, missing=(), shifted=False):
        super().__init__()
        self.missing, self.shifted = set(missing), shifted

    def extract(self, text, instructions, schema, stop=None):
        reply = super().extract(text, instructions, schema, stop)
        if text.count("=== Source ") > 1:
            for name in analysis.LIST_NAMES:
                items = reply.data[name]
                if self.shifted:
                    for item in items:
                        item["source"] += 1
                elif name == "documents":
                    reply.data[name] = [item for item in items if item["source"] not in self.missing]
        return reply


def test_a_page_without_its_answer_is_sent_alone(qapp, course):  # noqa: F811
    conn, etudes = course
    provider = LeavesOut(missing={2})
    control = controller(conn, etudes, provider)
    control.queue(control.waiting_rows())
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    assert [text.count("=== Source ") for text in provider.calls] == [2, 1]   # together, then the second one alone
    assert {control.state(row) for row in control.rows()} == {"done"}
    names = sorted(row["display_name"] for row in analysis_store.file_rows(conn))
    assert names == ["[fake] Dérivées", "[fake] Limites"]   # each with its own answer, none empty


def test_shifted_numbers_send_every_page_alone(qapp, course):  # noqa: F811
    conn, etudes = course
    provider = LeavesOut(shifted=True)
    control = controller(conn, etudes, provider)
    control.queue(control.waiting_rows())
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    assert [text.count("=== Source ") for text in provider.calls] == [2, 1, 1]
    assert {control.state(row) for row in control.rows()} == {"done"}
    assert conn.execute("SELECT COUNT(*) FROM deadlines WHERE due_date = '2027-01-26'").fetchone()[0] == 1


def test_the_check_of_the_numbers():
    answer = analysis.Answer(documents=[analysis.Document(source=1, document_type="cours", display_title_fr="A"),
                                        analysis.Document(source=3, document_type="cours", display_title_fr="C")])
    assert analysis.unanswered(answer, [1, 2, 3]) == {2}
    answer.documents.append(analysis.Document(source=4, document_type="cours", display_title_fr="D"))
    assert analysis.unanswered(answer, [1, 2, 3]) == {1, 2, 3}   # a number that was not sent: none is trusted


# ----- P34: a stop that never goes away -----

def test_a_file_that_always_stops_is_failed_the_third_time(qapp, course, monkeypatch):  # noqa: F811
    conn, etudes = course
    provider = FakeProvider()
    control = controller(conn, etudes, provider)
    rows = control.waiting_rows()
    analysis_store.set_state(conn, [rows[0]["id"]], "queued")   # the first page only

    server_error = NotAvailable("offline", "API Error: 500 Internal server error")
    for attempt in range(1, 4):
        provider.fail_next = server_error
        if attempt == 1:
            control.start()
        else:
            control.try_now()   # what the pause's "Try again now" does
        wait_until(qapp, lambda: control.thread is None)
        if attempt < 3:
            assert control.is_paused() and control.queued_count() == 1
    first = analysis_store.file_rows(conn, [rows[0]["id"]])[0]
    assert control.state(first) == "failed" and "500" in first["analysis_note"]
    assert not control.is_paused()   # the queue goes on with the other files

    # The limit or the login never makes a file "failed".
    analysis_store.set_state(conn, [rows[1]["id"]], "queued")
    for _ in range(4):
        provider.fail_next = NotAvailable("limit", "You've hit your limit")
        control.try_now()
        wait_until(qapp, lambda: control.thread is None)
    assert control.state(analysis_store.file_rows(conn, [rows[1]["id"]])[0]) == "queued"


def test_a_product_that_always_stops_is_not_made_the_third_time(qapp, lecture, monkeypatch):  # noqa: F811
    conn, etudes, file_id = lecture
    window = MainWindow(conn, etudes)
    MADE.append(window)
    row = study_store.document(conn, file_id)
    provider = window.analysis.provider
    for attempt in range(1, 4):
        provider.fail_next = NotAvailable("offline", "API Error: 503 overloaded")
        if attempt == 1:
            window.study.make_products([(row, ["summary"])], ["en"])
        else:
            window.analysis.try_now()
        wait_until(qapp, lambda: not window.study.running)
    assert window.study.product_queue == [] and "overloaded" not in window.study.problem
    assert window.study.problem.startswith("Fake AI (test) could not help")
    assert analysis_store.calls_today(conn, date.today(), "fake") == 0   # "not available" calls do not count
