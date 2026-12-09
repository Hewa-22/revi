"""Checks for L1: Claude Code's state read for free (`claude auth status`), the AI connection card in Settings and
the "Claude stopped" card's login button. P14 and P15 (part 5p2): only through your subscription, and the e-mail never
in the log. Never the real Claude Code, never the real PowerShell."""
import json
import subprocess
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QLabel, QPushButton

from app import db, popups, study_store
from app.ai import connection
from app.ai.connection import ClaudeState
from app.ai.fake import FakeProvider
from app.i18n import t
from app.ui import study_control
from app.ui.analysis_control import Pause
from app.ui.main_window import PAGE_SETTINGS, MainWindow
from app.ui.widgets import Card
from tests.test_analysis_control import controller
from tests.test_analysis_control import course  # noqa: F401  (a fixture: two course files, found by a scan)
from tests.test_planner import add_document, add_subject
from tests.test_popup_cards import cards
from tests.test_study import wait_until
from tests.test_today_page import MADE, visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

PROGRAM = ["C:/tools/claude.exe"]


def answer(data: dict):
    return lambda *_args, **_kwargs: SimpleNamespace(stdout=json.dumps(data).encode(), stderr=b"", returncode=0)


def test_the_state_is_read_for_free_and_only_what_is_needed():
    state = connection.check(PROGRAM, answer({"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "pro",
                                              "loginExpiresAt": "2026-12-19T09:00:00.000Z", "email": "a@b.ch"}))
    assert state.installed and state.logged_in and state.subscription and state.plan == "pro"
    assert state.expires is not None and state.expires.year == 2026 and "a@b.ch" not in repr(state)
    assert not connection.check(PROGRAM, answer({"loggedIn": True, "authMethod": "api_key"})).subscription
    assert not connection.check(PROGRAM, answer({"loggedIn": False})).logged_in
    assert connection.check(None).installed is False

    def missing(*_args, **_kwargs):
        raise FileNotFoundError

    def slow(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("claude", 60)

    assert connection.check(PROGRAM, missing).installed is False
    assert connection.check(PROGRAM, slow).problem
    assert connection.check(PROGRAM, lambda *_a, **_k: SimpleNamespace(stdout=b"oops", stderr=b"", returncode=1)).problem
    assert connection.login_command(PROGRAM) == ["powershell.exe", "-NoExit", "-Command",
                                                 "& 'C:/tools/claude.exe' auth login --claudeai"]


def claude_window(tmp_path, states: list) -> tuple[MainWindow, list]:
    pretend = FakeProvider()
    pretend.name = "claude"            # as Claude for the card; nothing is ever sent
    pretend.program = lambda: list(PROGRAM)
    window = MainWindow(db.connect(":memory:"), tmp_path, provider=pretend)
    MADE.append(window)
    opened = []
    window.connection.reader = lambda program: states[0]
    window.connection.open_terminal = lambda command: opened.append(command) or True
    return window, opened


def card_texts(window) -> list[str]:
    (box,) = visible(window.settings_page, Card, "settings:ai_connection")
    return [found.text() for found in box.findChildren(QLabel) if found.isVisibleTo(box)]


def test_the_ai_connection_card(qapp, tmp_path):
    states = [ClaudeState(True, logged_in=False)]
    window, opened = claude_window(tmp_path, states)
    window.show_page(PAGE_SETTINGS)
    wait_until(qapp, lambda: window.connection.state is not None)
    assert t("conn_installed") in card_texts(window) and t("conn_logged_out") in card_texts(window)
    visible(window.settings_page, QPushButton, "conn_log_in")[0].click()
    assert opened == [connection.login_command(PROGRAM)] and window.connection.poll.isActive()
    # Logged in, with the subscription: all green, the checks every 10 s stop.
    states[0] = ClaudeState(True, True, True, "pro", datetime.now() + timedelta(days=20))
    window.connection.check(force=True)
    wait_until(qapp, lambda: window.connection.state.logged_in)
    shown = card_texts(window)
    assert t("conn_subscription") in shown and any(text.startswith(t("conn_logged_in")) for text in shown)
    assert not window.connection.poll.isActive() and visible(window.settings_page, QPushButton, "conn_log_in") == []
    # An API key: said, with the login button.
    states[0] = ClaudeState(True, True, False)
    window.connection.check(force=True)
    wait_until(qapp, lambda: not window.connection.state.subscription and not window.connection.busy())
    assert t("conn_api_key") in card_texts(window) and visible(window.settings_page, QPushButton, "conn_log_in")
    # Claude stopped: why, with "Try again now".
    window.analysis.pauses[window.analysis.provider.name] = Pause(datetime.now() + timedelta(hours=1), "login")
    window.settings_page._fill_connection()
    visible(window.settings_page, QPushButton, "conn_try_now")[0].click()
    assert not window.analysis.is_paused()
    window.close()


def test_the_pretend_ai_has_nothing_to_check(qapp, tmp_path):
    window = MainWindow(db.connect(":memory:"), tmp_path)
    MADE.append(window)
    window.show_page(PAGE_SETTINGS)
    assert window.connection.pretend and window.connection.state is None and not window.connection.busy()
    assert t("conn_pretend") in card_texts(window)
    window.close()


def test_the_stopped_card_logs_in(qapp, tmp_path):
    window, opened = claude_window(tmp_path, [ClaudeState(True, False)])
    window.popups.clock = datetime.now
    window.popups.sound = lambda: None
    stop = {"since": "s1", "reason": "login", "files": 2, "products": 0, "until": datetime.now().isoformat(),
            "exact": False}
    window.analysis.pause_info = lambda: stop
    window.popups.check()
    card = cards(window)["ai_stop"]
    card.findChild(QPushButton, "popup:claude_login").click()
    assert opened == [connection.login_command(PROGRAM)] and "ai_stop" in cards(window)   # the card stays
    window.connection._end()
    window.close()


def test_the_e_mail_never_goes_into_the_log(monkeypatch):
    """P15: when `claude auth status` prints something that is not JSON, its own words (they may hold the e-mail,
    L1's rule) are never kept: its error output, else a word of ours. P14: with the calls' environment."""
    seen = {}

    def run(*_args, **options):
        seen.update(options)
        return SimpleNamespace(stdout=b"Logged in as a@b.ch (Claude Pro)", stderr=b"", returncode=0)

    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret-key")
    state = connection.check(PROGRAM, run)
    assert state.installed and state.problem and "a@b.ch" not in state.problem
    assert "ANTHROPIC_API_KEY" not in seen["env"]
    failed = connection.check(PROGRAM, lambda *_a, **_k: SimpleNamespace(stdout=b"a@b.ch", stderr=b"unknown option",
                                                                         returncode=1))
    assert failed.problem == "unknown option"


@pytest.mark.parametrize("login, reason", [(ClaudeState(True, False), "login"),
                                           (ClaudeState(True, True, False), "subscription")])
def test_nothing_goes_through_a_login_that_is_not_your_subscription(qapp, course, login, reason):
    """P14: before a run's first call the login is read for free: not logged in, or logged in with another account (an
    API key, a paid Console account), stops everything and says why, with "Log in to Claude" (the user's answer: no
    "send anyway"). Once the card reads your subscription, it goes on by itself. Read once a run, not each call."""
    conn, etudes = course
    provider = FakeProvider()
    provider.name = "claude"            # as Claude; nothing is ever sent outside
    control = controller(conn, etudes, provider)
    reads, stops = [], []
    control.read_login = lambda: reads.append(True) or login
    control.paused.connect(lambda: stops.append(control.pause_info()))
    control.queue(control.waiting_rows())
    assert provider.calls == [] and control.thread is None and control.queued_count() == 2
    assert [stop["reason"] for stop in stops] == [reason]
    view = popups.describe(popups.Message(0, "ai_stop:x", "ai_stop", True, None, stops[0], "", None, None, None, None),
                           datetime.now().date())
    assert view.line == t("pop_ai_why_" + reason)
    assert [key for key, _ in view.buttons] == ["claude_login", "ai_try_now", "ai_remind"]
    control.login_checked(ClaudeState(True, True, True, "pro"))
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    assert len(provider.calls) == 1 and reads == [True] and not control.is_paused()
    # No Claude Code: the call itself says so. 41k: a login that cannot be read asks first, once for that reading.
    control.login = ClaudeState(False)
    assert control.may_send()
    asked = []
    control.ask_unread_login = lambda ai, tool: asked.append((ai, tool)) or True
    control.login = ClaudeState(True, problem="timed out")
    assert control.may_send() and control.may_send() and asked == [("Claude", "Claude Code")]


def test_a_login_that_cannot_be_read_asks_before_the_call(qapp, course):
    """41k (the user's answer: ask first): with an API account the calls would be paid. "Wait" stops Claude like a
    login that is not right, with the same buttons; once the card reads your subscription, it goes on by itself."""
    conn, etudes = course
    provider = FakeProvider()
    provider.name = "claude"            # as Claude; nothing is ever sent outside
    control = controller(conn, etudes, provider)
    control.read_login = lambda: ClaudeState(True, problem="timed out")
    asked, stops = [], []
    control.ask_unread_login = lambda ai, tool: asked.append(ai) or False
    control.paused.connect(lambda: stops.append(control.pause_info()))
    control.queue(control.waiting_rows())
    assert provider.calls == [] and asked == ["Claude"] and [stop["reason"] for stop in stops] == ["unread"]
    view = popups.describe(popups.Message(0, "ai_stop:x", "ai_stop", True, None, stops[0], "", None, None, None, None),
                           datetime.now().date())
    assert view.line == t("pop_ai_why_unread")
    assert [key for key, _ in view.buttons] == ["claude_login", "ai_try_now", "ai_remind"]
    control.login_checked(ClaudeState(True, True, True, "pro"))
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    assert len(provider.calls) == 1 and not control.is_paused()


def test_a_study_request_waits_for_your_subscription_or_says_why(qapp, tmp_path, monkeypatch):
    """P14: a product waits with the analysis (first in line); a request of yours says why at once."""
    states = [ClaudeState(True, True, False)]                          # logged in with another account
    window, _opened = claude_window(tmp_path, states)
    conn, provider = window.analysis.conn, window.analysis.provider
    web = add_subject(conn, "Web")
    (tmp_path / "Web").mkdir()
    lecture = add_document(conn, web, "C1.html", "cours", [30, 20])
    (tmp_path / "Web" / "C1.html").write_text("<h1>Le Web</h1><p>HTTP et HTML.</p>", encoding="utf-8")
    window.analysis.read_login = lambda: states[0]
    monkeypatch.setattr(study_control, "ask_first", lambda *arguments: True)
    row = study_store.document(conn, lecture)
    window.study.make_again(row, "goals")
    assert provider.calls == [] and t("reason_subscription") in window.study.problem
    window.study.make_products([(row, ["summary"])], ["en"])
    assert provider.calls == [] and len(window.study.product_queue) == 1
    states[0] = ClaudeState(True, True, True, "pro")
    window.connection.check(force=True)                                # the card reads your subscription
    wait_until(qapp, lambda: len(provider.calls) == 1 and not window.study.running)
    assert window.study.product_queue == [] and not window.analysis.is_paused()
    window.connection._end()
    window.close()
