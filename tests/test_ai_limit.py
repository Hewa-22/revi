"""Checks for H5 of the third round (PLAN.md point 20): when Claude stops (its limit, the login, the network),
the time it gives ("resets 6:30pm") is the next try, and a pop-up asks: "Continue when it comes back" or "Remind
me next time". The study products wait with the analysis (one AI, one limit). P9 to P11 (part 5p2): the daily limit
for every use of the AI, products only for lectures, "Remind me next time" kept. The pretend AI, no internet."""
import json
import logging
from datetime import datetime, time, timedelta

from PySide6.QtWidgets import QLabel

from app import analysis, analysis_store, db, i18n, popups, scanner, study_store
from app.ai.claude_cli import read_output, reset_moment
from app.ai.fake import FakeProvider
from app.ai.provider import NotAvailable
from app.config import load_config
from app.i18n import t
from app.ui import study_control
from app.ui.analysis_control import RESUME_MARGIN
from app.ui.main_window import MainWindow
from app.ui.popup_control import PopupControl
from tests.test_analysis_control import controller, wait_until
from tests.test_analysis_control import course  # noqa: F401  (a fixture: two course files, found by a scan)
from tests.test_planner import add_document, add_subject
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the windows are deleted after each test)

WEDNESDAY = datetime(2026, 11, 18, 15, 30)


def test_the_time_claude_gives():
    message = "You've hit your 5-hour limit · resets 6:30pm (Europe/Zurich)"   # seen on the user's PC
    assert reset_moment(message, WEDNESDAY) == datetime(2026, 11, 18, 18, 30)
    assert reset_moment(message, datetime(2026, 11, 18, 19, 0)) == datetime(2026, 11, 19, 18, 30)
    assert reset_moment("limit reached · resets 5pm", WEDNESDAY) == datetime(2026, 11, 18, 17, 0)
    assert reset_moment("resets 12am", WEDNESDAY) == datetime(2026, 11, 19, 0, 0)
    assert reset_moment("resets 17:00", WEDNESDAY) == datetime(2026, 11, 18, 17, 0)
    assert reset_moment("weekly limit · resets Nov 24, 9am", WEDNESDAY) == datetime(2026, 11, 24, 9, 0)
    assert reset_moment("weekly limit · resets Mon 9am", WEDNESDAY) == datetime(2026, 11, 23, 9, 0)
    stamp = int(datetime(2026, 11, 18, 20, 0).timestamp())
    assert reset_moment(f"Claude AI usage limit reached|{stamp}", WEDNESDAY) == datetime(2026, 11, 18, 20, 0)
    assert reset_moment("You've hit your limit", WEDNESDAY) is None
    assert reset_moment("resets 25:00", WEDNESDAY) is None
    # What claude prints: the time comes with the stop.
    output = json.dumps({"is_error": True, "subtype": "success", "result": message}).encode()
    try:
        read_output(output, b"", 1.0, "sonnet")
    except NotAvailable as problem:
        assert problem.reason == "limit" and problem.until.time() == time(18, 30) and problem.until > datetime.now()
    else:
        raise AssertionError("no stop")


def test_the_queue_waits_until_claude_comes_back(qapp, course):
    conn, etudes = course
    provider = FakeProvider()
    back = (datetime.now() + timedelta(hours=3)).replace(second=0, microsecond=0)
    provider.fail_next = NotAvailable("limit", "resets …", back)
    control = controller(conn, etudes, provider)
    asked = []
    control.paused.connect(lambda: asked.append(control.pause_info()))
    control.queue(control.waiting_rows())
    wait_until(qapp, lambda: control.thread is None)
    assert control.paused_until == back and control.pauses[control.provider.name].exact   # Claude's time
    (info,) = asked
    assert info["reason"] == "limit" and info["files"] == 2 and info["products"] == 0 and info["exact"]
    # "Continue when it comes back": a timer a minute after that time.
    control.continue_after_pause()
    wanted = (back + RESUME_MARGIN - datetime.now()).total_seconds() * 1000
    assert control.resume_timer.isActive() and abs(control.resume_timer.remainingTime() - wanted) < 5000
    # The network stops it again before an answer: no new question, a new try in 15 minutes.
    control.pauses[control.provider.name].until = datetime.now() - timedelta(seconds=1)
    provider.fail_next = NotAvailable("offline")
    control.start()                                                    # what the timer does
    wait_until(qapp, lambda: control.thread is None)
    assert len(asked) == 1 and control.resume_timer.isActive()
    assert timedelta(minutes=14) < control.paused_until - datetime.now() <= timedelta(minutes=15)
    control.pauses[control.provider.name].until = datetime.now() - timedelta(seconds=1)
    control.start()
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    assert {control.state(row) for row in control.rows()} == {"done"} and not control.keep_trying
    assert control.pause_info() is None


def test_the_pop_up_and_remind_me_next_time(qapp, course, monkeypatch):
    conn, etudes = course
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    provider = FakeProvider()
    provider.fail_next = NotAvailable("limit", "resets …", datetime.now() + timedelta(hours=3))
    control = controller(conn, etudes, provider)
    control.queue(control.waiting_rows())
    wait_until(qapp, lambda: control.thread is None)
    now = datetime.now()
    found = popups.candidates(conn, now, ai_stop=control.pause_info())
    (stop,) = [candidate for candidate in found if candidate.kind == "ai_stop"]
    assert stop.urgent and "ai_stop" in popups.SILENT_KINDS          # shown at once, without the sound
    (message,) = popups.save(conn, [stop], now)
    view = popups.describe(message, now.date())
    assert view.title == t("pop_ai_stop_title") and view.line == t("pop_ai_why_limit")
    assert t("pop_ai_files", count=2) in view.detail and "Claude comes back" in view.detail
    assert [key for key, _ in view.buttons] == ["ai_continue", "claude_change", "ai_remind"]   # O26: another account
    login = popups.describe(popups.Message(0, "ai_stop:x", "ai_stop", True, None, dict(message.data, reason="login"),
                                           "", None, None, None, None), now.date())
    assert "claude auth login" in login.line   # L1: the button that fixes it comes first
    assert [key for key, _ in login.buttons] == ["claude_login", "ai_try_now", "ai_remind"]

    # "Remind me next time": the files wait again, nothing goes by itself, and the usual "files to analyze"
    # reminder is put off to tomorrow.
    PopupControl(conn, None, control, {}).answer(message.id, "ai_remind")
    assert not control.queued_count() and control.held and control.paused_until is None
    reminder = conn.execute("SELECT later_day FROM messages WHERE kind = 'analyze'").fetchone()
    assert reminder["later_day"] == (now.date() + timedelta(days=1)).isoformat()
    control.after_scan()           # a search: nothing goes by itself in this run
    assert control.thread is None and not control.queued_count()
    control.queue(control.waiting_rows())                              # you start it again
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    assert not control.held and {control.state(row) for row in control.rows()} == {"done"}


def test_the_study_products_wait_with_the_analysis(qapp, tmp_path):
    conn = db.connect(":memory:")
    web = add_subject(conn, "Web")
    (tmp_path / "Web").mkdir()
    lecture = add_document(conn, web, "C1.html", "cours", [30, 20])
    (tmp_path / "Web" / "C1.html").write_text("<h1>Le Web</h1><p>HTTP et HTML.</p>", encoding="utf-8")
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path, config=load_config(config_path), config_path=config_path)
    MADE.append(window)
    analysis, study = window.analysis, window.study
    asked = []
    analysis.paused.connect(lambda: asked.append(analysis.pause_info()))
    row = next(row for row in study_store.documents(conn, "Web") if row["id"] == lecture)
    analysis.provider.fail_next = NotAvailable("limit", "resets …", datetime.now() + timedelta(hours=2))
    study.make_products([(row, ["summary"])], ["en"])
    wait_until(qapp, lambda: not study.running)
    # Not lost, not failed: it waits first in line, and the pop-up counts it.
    assert len(study.product_queue) == 1 and analysis.paused_until is not None
    assert asked[0]["products"] == 1 and asked[0]["files"] == 0
    analysis.continue_after_pause()
    analysis.pauses[analysis.provider.name].until = datetime.now() - timedelta(seconds=1)
    analysis.start()                                                   # what the timer does
    wait_until(qapp, lambda: not study.running and not study.product_queue)
    sha = conn.execute("SELECT sha256 FROM files WHERE id = ?", (lecture,)).fetchone()[0]
    assert study_store.pack_for(conn, sha, analysis.provider.name).summary.startswith("[fake] summary")
    window.close()


def used_today(conn, count: int, provider: str = "fake") -> None:
    """`count` AI calls made earlier today."""
    for _ in range(count):
        analysis_store.log_call(conn, analysis.CallRecord(datetime.now().isoformat(timespec="seconds"), provider, 1,
                                                          10, outcome="ok"))


def lectures_window(tmp_path, count: int):
    """The Web subject with `count` analyzed lectures (C1.html...), in a window with the pretend AI."""
    conn = db.connect(":memory:")
    web = add_subject(conn, "Web")
    (tmp_path / "Web").mkdir()
    lectures = []
    for number in range(1, count + 1):
        lectures.append(add_document(conn, web, f"C{number}.html", "cours", [30, 20]))
        (tmp_path / "Web" / f"C{number}.html").write_text(f"<h1>Le Web {number}</h1><p>HTTP et HTML.</p>",
                                                         encoding="utf-8")
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path, config=load_config(config_path), config_path=config_path)
    MADE.append(window)
    return conn, window, lectures


def test_a_long_file_starts_only_when_all_its_parts_fit_in_today_s_calls(qapp, tmp_path, monkeypatch):
    """P9: a long file is sent in parts, which went over the limit one by one (96 calls on 2026-11-22): it starts
    only when all its parts fit in today's calls, while a file that fits goes first; on the next day it goes."""
    (tmp_path / "Analyse").mkdir()
    lines = "".join(f"<p>Ligne {number} : les limites d'une suite et leurs propriétés.</p>" for number in range(60))
    (tmp_path / "Analyse" / "C1.html").write_text(f"<h1>Limites</h1>{lines}", encoding="utf-8")
    (tmp_path / "Analyse" / "C2.html").write_text("<h1>Dérivées</h1><p>Série 2 à rendre</p>", encoding="utf-8")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    provider = FakeProvider(max_chars_per_call=1000)
    control = controller(conn, tmp_path, provider)
    used_today(conn, 12)                                               # 3 of 15 left
    rows = control.waiting_rows()
    assert control.calls_for(rows) > 4
    control.queue(rows)
    wait_until(qapp, lambda: control.thread is None)
    states = {row["rel_path"]: control.state(row) for row in control.rows()}
    assert states == {"Analyse/C1.html": "queued", "Analyse/C2.html": "done"} and len(provider.calls) == 1
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    assert control.limit_reached and "1 file(s) will be analyzed tomorrow" in control.status_text()
    conn.execute("DELETE FROM ai_calls")                               # the next day
    control.start()
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    (long_one,) = [row for row in control.rows() if row["rel_path"] == "Analyse/C1.html"]
    assert control.state(long_one) == "done" and len(provider.calls) == 1 + control.real_calls[long_one["sha256"]] > 4


def test_products_past_the_limit_wait_for_the_next_days_also_over_a_restart(qapp, tmp_path, monkeypatch):
    """P9: the study products count in the daily limit too: past today's calls they are kept in the database (the
    user's answer: a restart keeps them), and they go on by themselves once calls are left again."""
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    conn, window, lectures = lectures_window(tmp_path, 3)
    used_today(conn, 14)                                               # 1 of 15 left
    rows = {row["id"]: row for row in study_store.documents(conn, "Web")}
    window.study.make_products([(rows[lecture], ["summary"]) for lecture in lectures], ["en"])
    wait_until(qapp, lambda: not window.study.running)
    assert len(window.analysis.provider.calls) == 1 and window.study.product_queue == []
    assert study_store.kept_count(conn) == 2 and window.analysis.limit_reached
    assert "2 study product(s)" in window.analysis.status_text()
    window.ai_page.refresh_queue()
    assert t("ai_next_days") in [label.text() for label in window.ai_page.findChildren(QLabel)]   # on the AI page
    window.close()
    conn.execute("DELETE FROM ai_calls")                               # the next day, after a restart
    config_path = tmp_path / "config.json"
    again = MainWindow(conn, tmp_path, config=load_config(config_path), config_path=config_path)
    MADE.append(again)
    again.analysis.after_scan()
    wait_until(qapp, lambda: not again.study.running and not again.study.product_queue
               and not study_store.pending_count(conn))
    assert len(again.analysis.provider.calls) == 2
    assert all(study_store.pack_for(conn, rows[lecture]["sha256"], "fake").summary for lecture in lectures)
    again.close()


def test_continue_anyway_products_go_while_the_others_wait(qapp, tmp_path):
    """P9: when today's calls run out, the products of "Continue anyway" still go; the others wait for the next days."""
    conn, window, (first, second, third) = lectures_window(tmp_path, 3)
    used_today(conn, 14)                                               # 1 of 15 left
    rows = {row["id"]: row for row in study_store.documents(conn, "Web")}
    window.study.make_products([(rows[first], ["summary"])], ["en"])   # the last call of today
    window.study.make_products([(rows[second], ["summary"])], ["en"])
    window.study.make_products([(rows[third], ["summary"])], ["en"], over_limit=True)
    wait_until(qapp, lambda: not window.study.running and not window.study.product_queue)
    assert len(window.analysis.provider.calls) == 2
    assert [file_id for file_id, *_rest in study_store.pending_list(conn)] == [second]
    window.close()


def test_a_request_of_yours_past_the_limit_asks_send_anyway(qapp, tmp_path, monkeypatch):
    """P9, the user's answer: a request of yours (here "Make it again") past today's calls says so, with "Send anyway"
    or "Cancel" (Cancel the default, as for every study question); nothing waits for the next days."""
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    conn, window, (lecture,) = lectures_window(tmp_path, 1)
    used_today(conn, 15)
    asked, answers = [], [False, True]
    monkeypatch.setattr(study_control, "ask_first", lambda _parent, _title, _text, details, yes, _no:
                        asked.append((details, yes)) or answers.pop(0))
    row = study_store.document(conn, lecture)
    window.study.make_again(row, "goals")                              # Cancel
    assert window.analysis.provider.calls == [] and not study_store.pending_count(conn)
    window.study.make_again(row, "goals")                              # Send anyway
    wait_until(qapp, lambda: not window.study.running)
    assert len(window.analysis.provider.calls) == 1
    details, yes = asked[0]
    assert yes == "Send anyway" and "Past today's limit: 0 of your 15 AI calls are left today" in details
    assert details.startswith("1 AI call(s) ≈")
    window.close()


def test_only_lectures_get_their_products_after_the_analysis(caplog):
    """P10: products asked for files not analyzed yet are made only for the files the analysis found to be lectures;
    the others (a series, a TP, an information page) leave the list, said in the log. P9: at most the calls left."""
    conn = db.connect(":memory:")
    web = add_subject(conn, "Web")
    first = add_document(conn, web, "C1.html", "cours", [30])
    series = add_document(conn, web, "S1.html", "serie", [30])
    second = add_document(conn, web, "C2.html", "cours", [30])
    waiting = add_document(conn, web, "C3.html", "cours", [])         # not analyzed yet: no sections
    for file_id in (first, series, second, waiting):
        study_store.add_pending(conn, file_id, ["summary"], ["en"])
    with caplog.at_level(logging.INFO):
        ready = study_store.pending_ready(conn, limit=1)
    assert [row["id"] for row, _parts, _languages in ready] == [first]
    assert "S1.html: it is not a lecture" in caplog.text
    assert {file_id for file_id, *_rest in study_store.pending_list(conn)} == {second, waiting}
    assert study_store.kept_count(conn) == 1                           # C2 waits for calls, C3 for its analysis
    study_store.add_pending(conn, second, ["goals"], ["fr"])           # asked again: its earlier choice stays
    ((_row, parts, languages),) = study_store.pending_ready(conn)
    assert parts == ["before", "summary"] and languages == ["en", "fr"]   # O11: "goals" is "before" now


def test_products_made_after_an_analysis_keep_remind_me_next_time(qapp, tmp_path):
    """P11: after "Remind me next time" nothing is sent by itself in this run: an analysis that ends (or a file whose
    answer was known) does not undo it for the products that waited for it; they stay saved for later."""
    conn, window, (lecture,) = lectures_window(tmp_path, 1)
    window.analysis.remind_next_time()
    study_store.add_pending(conn, lecture, ["summary"], ["en"])
    window.analysis.results_saved.emit()
    assert window.analysis.held and window.study.product_queue == [] and not window.study.running
    assert window.analysis.provider.calls == [] and study_store.pending_count(conn) == 1
    window.close()
