"""Checks for part 5g (stage 3): O26, "Change account…" for Claude Code's login (on the AI connection card and on the
"Claude stopped" card of a used-up limit), with the account's e-mail on the card only; P29, a check of the login that
fails in an unexpected way says "cannot tell" instead of "Checking…" for ever. Never the real Claude Code, never the
real PowerShell: the tests give their own reader and terminal."""
import logging
from datetime import datetime, timedelta

from PySide6.QtWidgets import QPushButton

from app import popups
from app.ai import connection
from app.ai.connection import ClaudeState
from app.i18n import t
from app.ui.analysis_control import Pause
from app.ui.main_window import PAGE_SETTINGS
from tests.test_ai_connection import PROGRAM, answer, card_texts, claude_window
from tests.test_popup_cards import cards
from tests.test_study import wait_until
from tests.test_today_page import visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

EMAIL = "student@example.org"


def logged_in(email: str = EMAIL) -> ClaudeState:
    return ClaudeState(True, True, True, "pro", datetime.now() + timedelta(days=20), email=email)


# ----- P29: a check that fails says "cannot tell" -----

def test_a_check_that_fails_says_cannot_tell(qapp, tmp_path, caplog):
    states = [logged_in()]
    window, _opened = claude_window(tmp_path, states)

    def broken(program):
        raise ValueError(f"unexpected answer for {EMAIL}")

    window.connection.reader = broken
    window.show_page(PAGE_SETTINGS)
    with caplog.at_level(logging.INFO):
        window.connection.check(force=True)
        wait_until(qapp, lambda: window.connection.state is not None and not window.connection.busy())
    assert t("conn_unknown") in card_texts(window) and t("conn_checking") not in card_texts(window)
    assert visible(window.settings_page, QPushButton, "conn_check")   # "Check again"
    assert "could not be read: ValueError (test_claude_account.py:" in caplog.text and EMAIL not in caplog.text
    window.connection.reader = lambda program: states[0]   # "Check again" works again
    visible(window.settings_page, QPushButton, "conn_check")[0].click()
    wait_until(qapp, lambda: window.connection.state.logged_in)
    window.connection._end()
    window.close()


def test_odd_answers_of_claude_auth_status():
    deep = b"[" * 100_000 + b"]" * 100_000
    assert connection.check(PROGRAM, lambda *_a, **_k: type("R", (), {"stdout": deep, "stderr": b""})()).problem
    state = connection.check(PROGRAM, answer({"loggedIn": True, "authMethod": "claude.ai",
                                              "loginExpiresAt": "0001-01-01T00:00:00Z"}))
    assert state.logged_in and state.expires is None   # a date this PC cannot show: none


# ----- O26: the e-mail on the card only -----

def test_the_card_shows_the_account_and_never_logs_it(qapp, tmp_path, caplog):
    window, _opened = claude_window(tmp_path, [logged_in()])
    state = connection.check(PROGRAM, answer({"loggedIn": True, "authMethod": "claude.ai", "email": EMAIL,
                                              "orgName": "School"}))
    assert state.email == EMAIL and EMAIL not in repr(state) and "School" not in repr(state)
    with caplog.at_level(logging.DEBUG):
        window.show_page(PAGE_SETTINGS)
        wait_until(qapp, lambda: window.connection.state is not None and not window.connection.busy())
    assert any(EMAIL in text for text in card_texts(window))
    assert EMAIL not in caplog.text
    assert visible(window.settings_page, QPushButton, "conn_change")   # on the login line
    window.connection._end()
    window.close()


# ----- O26: "Change account…" -----

def test_change_account_asks_first_and_follows_the_new_login(qapp, tmp_path):
    states = [logged_in()]
    window, opened = claude_window(tmp_path, states)
    asked = []
    window.connection.ask = lambda: asked.append(True) or False   # "Cancel"
    window.show_page(PAGE_SETTINGS)
    wait_until(qapp, lambda: window.connection.state is not None and not window.connection.busy())
    visible(window.settings_page, QPushButton, "conn_change")[0].click()
    assert asked == [True] and opened == [] and not window.connection.poll.isActive()

    window.connection.ask = lambda: True
    # The old account's limit is used up: its files wait.
    window.analysis.pauses[window.analysis.provider.name] = Pause(datetime.now() + timedelta(hours=3), "limit",
                                                                  since=datetime.now())
    visible(window.settings_page, QPushButton, "conn_change")[0].click()
    assert opened == [connection.change_command(PROGRAM)] and window.connection.poll.isActive()
    assert opened[0][-1] == "& 'C:/tools/claude.exe' auth logout; & 'C:/tools/claude.exe' auth login --claudeai"
    assert t("conn_waiting_login") in card_texts(window)

    window.connection.check(force=True)   # the old login, still there for a moment: it waits
    wait_until(qapp, lambda: not window.connection.busy())
    assert window.connection.changing and window.analysis.is_paused()
    states[0] = ClaudeState(True, logged_in=False)   # logged out, the browser is open
    window.connection.check(force=True)
    wait_until(qapp, lambda: not window.connection.busy())
    assert window.connection.changing and window.connection.left
    states[0] = logged_in("other@example.org")   # logged in with the other account
    window.connection.check(force=True)
    wait_until(qapp, lambda: not window.connection.changing)
    assert not window.connection.poll.isActive() and not window.analysis.is_paused()   # it went on at once
    assert any("other@example.org" in text for text in card_texts(window))
    window.connection._end()
    window.close()


def test_another_account_without_a_logout_seen_is_enough(qapp, tmp_path):
    states = [logged_in()]
    window, opened = claude_window(tmp_path, states)
    window.connection.ask = lambda: True
    window.connection.check(force=True)
    wait_until(qapp, lambda: window.connection.state is not None and not window.connection.busy())
    assert window.connection.change_account() and window.connection.changing
    states[0] = logged_in("other@example.org")   # logged in before the first check came
    window.connection.check(force=True)
    wait_until(qapp, lambda: not window.connection.changing)
    window.connection._end()
    window.close()


def test_the_stopped_card_of_a_used_up_limit_offers_it(qapp, tmp_path):
    window, opened = claude_window(tmp_path, [logged_in()])
    window.connection.ask = lambda: True
    window.popups.clock = datetime.now
    window.popups.sound = lambda: None
    stop = {"since": "s1", "reason": "limit", "files": 2, "products": 0,
            "until": (datetime.now() + timedelta(hours=2)).isoformat(), "exact": True}
    window.analysis.pause_info = lambda: stop
    window.popups.check()
    card = cards(window)["ai_stop"]
    card.findChild(QPushButton, "popup:claude_change").click()
    assert opened == [connection.change_command(PROGRAM)] and "ai_stop" in cards(window)   # the card stays
    # Only for the limit: the network's stop has no such button.
    view = popups.describe(popups.Message(0, "ai_stop:x", "ai_stop", True, None, dict(stop, reason="offline"), "",
                                          None, None, None, None), datetime.now().date())
    assert [key for key, _ in view.buttons] == ["ai_continue", "ai_remind"]
    window.connection._end()
    window.close()
