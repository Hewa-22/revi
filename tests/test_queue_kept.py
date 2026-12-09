"""Checks for round 1 of fixes (2026-11-30): R10, the study products you chose are kept over a quit or a restart (they
are saved as the queue changes, the one being made first, and go on by themselves after a start, within the day's
calls: the user's answer); R12, one button stops everything waiting in the AI page's queue, after a question (what
is being made now finishes; the files wait again, the products leave it: the user's answers). The pretend AI, no
internet."""
import json
import threading

from app import analysis_store, study_store
from app.ai.provider import NotAvailable
from app.i18n import t
from app.config import load_config
from app.ui.main_window import MainWindow
from tests.test_ai_limit import lectures_window, used_today
from tests.test_analysis_control import wait_until
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the windows are deleted after each test)


def saved(conn) -> list[tuple]:
    """The queue as the database holds it: (file id, parts, languages), in its order."""
    return [(row["file_id"], json.loads(row["parts"]), json.loads(row["languages"]))
            for row in conn.execute("SELECT * FROM product_queue ORDER BY position")]


def restarted(conn, tmp_path) -> MainWindow:
    """The app started again on the same data."""
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path, config=load_config(config_path), config_path=config_path)
    MADE.append(window)
    return window


def test_the_products_you_chose_are_kept_over_a_restart_and_go_on_by_themselves(qapp, tmp_path):
    conn, window, (first, second, third) = lectures_window(tmp_path, 3)
    rows = {row["id"]: row for row in study_store.documents(conn, "Web")}
    window.analysis.held = True   # "Remind me next time": nothing is sent in this run
    window.study.make_products([(rows[first], ["summary"]), (rows[second], ["glossary", "summary"])], ["en", "ar"],
                               release=False)
    window.study.make_products([(rows[third], ["questions"])], ["en"], release=False)
    assert saved(conn) == [(first, ["summary"], ["en", "ar"]), (second, ["summary", "glossary"], ["en", "ar"]),
                           (third, ["questions"], ["en"])]   # saved at once, in their order
    window.study.shutdown()   # the app quits with them waiting

    again = restarted(conn, tmp_path)
    assert [(request.extra["file_id"], request.extra["parts"], request.extra["languages"], request.extra["over_limit"])
            for request in again.study.product_queue] == [(first, ["summary"], ["en", "ar"], False),
                                                          (second, ["summary", "glossary"], ["en", "ar"], False),
                                                          (third, ["questions"], ["en"], False)]
    again.analysis.after_scan()   # the first search after the start: they go on by themselves
    wait_until(qapp, lambda: not again.study.running and not again.study.product_queue)
    assert len(again.analysis.provider.calls) == 3 and saved(conn) == []
    assert study_store.pack_for(conn, rows[third]["sha256"], "fake").questions


def test_the_product_being_made_when_the_app_quits_is_made_again_first(qapp, tmp_path):
    conn, window, (first, second) = lectures_window(tmp_path, 2)
    rows = {row["id"]: row for row in study_store.documents(conn, "Web")}
    provider = window.analysis.provider
    calling, release = threading.Event(), threading.Event()

    def held_call(_number: int) -> None:
        calling.set()
        release.wait(10)
        raise NotAvailable("cancelled")   # the app closing stops the call

    provider.on_call = held_call
    window.study.make_products([(rows[first], ["summary"]), (rows[second], ["summary"])], ["en"])
    assert calling.wait(10)
    assert saved(conn) == [(first, ["summary"], ["en"]), (second, ["summary"], ["en"])]   # the one being made first
    release.set()
    window.study.shutdown()
    wait_until(qapp, lambda: not window.study.running)
    assert saved(conn) == [(first, ["summary"], ["en"]), (second, ["summary"], ["en"])]   # nothing new starts

    again = restarted(conn, tmp_path)
    assert [request.extra["file_id"] for request in again.study.product_queue] == [first, second]
    again.analysis.after_scan()
    wait_until(qapp, lambda: not again.study.running and not again.study.product_queue)
    assert saved(conn) == [] and all(study_store.pack_for(conn, rows[lecture]["sha256"], "fake").summary
                                     for lecture in (first, second))


def test_removed_or_kept_for_the_next_days_they_leave_the_saved_queue(qapp, tmp_path):
    conn, window, (first, second, third) = lectures_window(tmp_path, 3)
    rows = {row["id"]: row for row in study_store.documents(conn, "Web")}
    window.analysis.held = True
    window.study.make_products([(rows[lecture], ["summary"]) for lecture in (first, second, third)], ["en"],
                               release=False)
    window.study.unqueue_product(1)   # "Remove" on the second line
    assert saved(conn) == [(first, ["summary"], ["en"]), (third, ["summary"], ["en"])]
    used_today(conn, 15)              # no call left today: P9 keeps them for the next days
    window.analysis.held = False
    window.study.go_on()
    assert window.study.product_queue == [] and saved(conn) == []
    assert [file_id for file_id, *_rest in study_store.pending_list(conn)] == [first, third]


def test_a_saved_product_of_a_lecture_that_is_gone_is_left_out_at_the_start(qapp, tmp_path):
    conn, window, (first, second) = lectures_window(tmp_path, 2)
    rows = {row["id"]: row for row in study_store.documents(conn, "Web")}
    window.analysis.held = True
    window.study.make_products([(rows[first], ["summary"]), (rows[second], ["summary"])], ["en"], release=False)
    window.study.shutdown()
    conn.execute("UPDATE files SET event = 'missing' WHERE id = ?", (first,))   # gone while the app was closed

    again = restarted(conn, tmp_path)
    assert [request.extra["file_id"] for request in again.study.product_queue] == [second]
    assert saved(conn) == [(second, ["summary"], ["en"])]


# ----- R12: one button stops everything waiting -----

def test_stop_all_empties_the_queue_after_a_question_and_what_is_made_now_finishes(qapp, tmp_path, monkeypatch):
    conn, window, (first, second, third) = lectures_window(tmp_path, 3)
    rows = {row["id"]: row for row in study_store.documents(conn, "Web")}
    provider = window.analysis.provider
    calling, release = threading.Event(), threading.Event()
    provider.on_call = lambda _number: (calling.set(), release.wait(10))
    window.study.make_products([(rows[first], ["summary"]), (rows[second], ["summary"])], ["en"])
    assert calling.wait(10)                                    # the first is being made now
    study_store.add_pending(conn, third, ["glossary"], ["en"])   # kept for the next days
    analysis_store.set_state(conn, [third], "queued")            # a file waits for its analysis
    page = window.ai_page
    page.refresh_queue()
    assert page.stop_all_button.isVisibleTo(page)
    asked = []
    monkeypatch.setattr(page, "ask_stop_all", lambda details: asked.append(details) or False)   # Cancel
    page.stop_all()
    assert len(window.study.product_queue) == 1 and study_store.pending_count(conn) == 1
    assert window.analysis.state(window.analysis.rows([third])[0]) == "queued"

    monkeypatch.setattr(page, "ask_stop_all", lambda details: asked.append(details) or True)
    page.stop_all()
    for line in (t("ai_stop_all_files", count=1), t("ai_stop_all_products", count=2), t("ai_stop_all_now")):
        assert line in asked[-1]
    assert window.study.product_queue == [] and study_store.pending_count(conn) == 0
    assert window.analysis.state(window.analysis.rows([third])[0]) == "waiting"   # it waits again
    assert saved(conn) == [(first, ["summary"], ["en"])]   # the one being made stays saved until it is done
    assert not page.stop_all_button.isVisibleTo(page)      # nothing waits any more
    release.set()
    wait_until(qapp, lambda: not window.study.running)
    assert len(provider.calls) == 1 and saved(conn) == []
    assert study_store.pack_for(conn, rows[first]["sha256"], "fake").summary
    assert study_store.pack_for(conn, rows[second]["sha256"], "fake") is None


def test_stop_all_shows_only_while_something_waits(qapp, tmp_path):
    conn, window, (first,) = lectures_window(tmp_path, 1)
    page = window.ai_page
    page.refresh_queue()
    assert not page.queue_card.isVisibleTo(page)
    window.analysis.held = True
    window.study.make_products([(study_store.document(conn, first), ["summary"])], ["en"], release=False)
    page.refresh_queue()
    assert page.queue_card.isVisibleTo(page) and page.stop_all_button.isVisibleTo(page)
