"""Checks for R4d (L4 and the user's answers): when an AI stops, the next one of My AIs goes on until the first comes
back, then the app goes back to it and says so; with no other AI, the card offers to add one; the day's limit offers
the next AI too. Pretend AIs only: nothing is ever sent."""
from datetime import date, datetime, time, timedelta
from pathlib import Path

from PySide6.QtCore import Qt

from app import analysis_store, db, popups
from app import analysis as analysis_module
from app.ai import catalog
from app.ai.choice import AiChoice
from app.ai.fake import FakeProvider
from app.ai.provider import NotAvailable
from app.i18n import t
from app.ui import ask_analysis, study_control
from app.ui.analysis_control import AnalysisController, Pause, _when
from tests.test_analysis_control import course  # noqa: F401  (a fixture: two course files, found by a scan)
from tests.test_my_ais import stop_message, two_ais_window
from tests.test_study import wait_until
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the windows are deleted after each test)


def pretend_choice(settings: dict) -> AiChoice:
    def make(name, _settings):
        provider = FakeProvider()
        provider.name, provider.label = name, catalog.label_of(name)
        return provider

    return AiChoice(settings, make)


def used_up(conn, name: str, count: int = 15) -> None:
    for _ in range(count):
        analysis_store.log_call(conn, analysis_module.CallRecord(datetime.now().isoformat(timespec="seconds"), name, 1,
                                                                 10, outcome="ok"))


def tomorrow() -> datetime:
    return datetime.combine(date.today() + timedelta(days=1), time.min)


def test_a_stand_in_works_until_its_time():
    settings = {"my_ais": ["claude", "chatgpt"], "one_ai": "claude"}
    choice = pretend_choice(settings)
    choice.stand_ins["claude"] = ("chatgpt", datetime.now() + timedelta(hours=1))
    assert choice.name_for("study") == "chatgpt" and choice.standing_in("claude") == "chatgpt"
    choice.stand_ins["claude"] = ("chatgpt", datetime.now() - timedelta(seconds=1))
    assert choice.name_for("study") == "claude" and not choice.standing_in("claude")
    choice.stand_ins["claude"] = ("chatgpt", datetime.now() + timedelta(hours=1))
    settings["my_ais"] = ["claude"]   # taken out of the list: it stands in for nobody
    assert choice.name_for("analysis") == "claude"


def test_after_a_stop_the_next_ai_goes_on_until_the_first_comes_back(qapp, course):
    conn, etudes = course
    window, _made, _opened = two_ais_window(etudes, conn)
    window.config["ai"].update({"my_ais": ["claude", "chatgpt"], "one_ai": "claude"})
    control = window.analysis
    notices, asked = [], []
    control.notice.connect(notices.append)
    control.paused.connect(lambda: asked.append(control.pause_info()))
    back = (datetime.now() + timedelta(hours=3)).replace(second=0, microsecond=0)
    control.provider.fail_next = NotAvailable("limit", "resets …", back)   # Claude's
    control.queue(control.waiting_rows())
    wait_until(qapp, lambda: control.thread is None and control.is_paused("claude"))
    stop = asked[-1]
    assert (stop["ai"], stop["next"], stop["alone"]) == ("claude", "chatgpt", False)
    view = popups.describe(stop_message(stop), date.today())
    assert view.buttons[0] == ("ai_next", t("pop_ai_go_on_with", ai="ChatGPT"))
    window.popups._run(stop_message(stop), "ai_next")
    assert control.provider.name == "chatgpt" and control.choice.stand_ins["claude"] == ("chatgpt", back)
    # Its day too after 21:00 (three hours later is tomorrow).
    assert notices[-1] == t("ai_stand_in_started", ai="ChatGPT", other="Claude", time=_when(back))
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    assert {row["analysis_provider"] for row in control.rows()} == {"chatgpt"}
    assert control.pause_info() is None   # nothing waits for Claude now: its card leaves
    # Claude's time comes: the app goes back to it, and says so.
    control.choice.stand_ins["claude"] = ("chatgpt", datetime.now() - timedelta(seconds=1))
    control.pauses["claude"].until = datetime.now() - timedelta(seconds=1)
    control._stand_ins_over()
    assert control.provider.name == "claude" and notices[-1] == t("ai_back", ai="Claude", other="ChatGPT")
    assert not control.is_paused("claude")
    # The same day Claude stops again: ChatGPT goes on by itself (you chose it today), and says so.
    asked.clear()
    control.pause_for(NotAvailable("limit", "resets …", back), "claude")
    assert control.provider.name == "chatgpt" and not asked
    assert notices[-1] == t("ai_stand_in_started", ai="ChatGPT", other="Claude", time=_when(back))
    window.close()


def test_with_no_other_ai_the_card_offers_to_add_one(qapp, course):
    conn, etudes = course
    window, _made, _opened = two_ais_window(etudes, conn)   # My AIs: Claude alone
    control = window.analysis
    control.provider.fail_next = NotAvailable("limit", "resets …", datetime.now() + timedelta(hours=1))
    control.queue(control.waiting_rows())
    wait_until(qapp, lambda: control.thread is None and control.is_paused("claude"))
    stop = control.pause_info()
    assert stop["next"] == "" and stop["alone"] is True
    view = popups.describe(stop_message(stop), date.today())
    assert view.buttons[0] == ("my_ais", t("pop_ai_add_ai")) and t("pop_ai_add_ai_hint") in view.detail
    window.popups._run(stop_message(stop), "my_ais")
    assert window.pages.currentWidget() is window.settings_page
    window.close()


def test_without_the_network_only_a_model_on_this_pc_goes_on(qapp):
    settings = {"my_ais": ["claude", "chatgpt", "ollama"], "one_ai": "claude", "max_calls_per_day": 15}
    control = AnalysisController(db.connect(":memory:"), Path("."), settings, "en", pretend_choice(settings))
    assert control.next_ai("claude", "offline") == "ollama" and control.next_ai("claude", "limit") == "chatgpt"
    control.pauses["chatgpt"] = Pause(datetime.now() + timedelta(hours=1), "limit")
    assert control.next_ai("claude", "limit") == "ollama"   # one that is stopped itself is passed over
    assert control.next_ai("claude", "model") == ""           # another model to choose, not another AI


def test_the_days_limit_question_offers_the_next_ai(qapp, monkeypatch):
    settings = {"my_ais": ["claude", "chatgpt"], "one_ai": "claude", "max_calls_per_day": 15}
    conn = db.connect(":memory:")
    control = AnalysisController(conn, Path("."), settings, "en", pretend_choice(settings))
    used_up(conn, "claude")
    offered = []

    def answer(parent, calls, left, limit, other=None):
        offered.append(other)
        return "next"

    monkeypatch.setattr(ask_analysis, "ask_about_limit", answer)
    assert control.ask_limit(3) == "within"   # ChatGPT has its own 15 calls
    assert offered == [("ChatGPT", 15)] and control.provider.name == "chatgpt"
    assert control.choice.stand_ins["claude"][1] == tomorrow()   # until Claude's calls come back (the next day)


def test_a_request_of_yours_past_the_limit_offers_the_next_ai(qapp, tmp_path, monkeypatch):
    window, _made, _opened = two_ais_window(tmp_path)
    window.config["ai"].update({"my_ais": ["claude", "chatgpt"], "one_ai": "claude"})
    used_up(window.conn, "claude")
    asked = []
    monkeypatch.setattr(study_control, "ask_next", lambda parent, title, text, details, other, yes, no:
                        asked.append(other) or "no")
    study = window.study
    assert not study._ask("Explain", "?", 1000, "Yes", "Cancel", 500, 1, kind="explain")
    assert asked == [t("limit_next", ai="ChatGPT", left=15)] and not study.analysis.choice.stand_ins
    monkeypatch.setattr(study_control, "ask_next", lambda *values: "next")
    assert study._ask("Explain", "?", 1000, "Yes", "Cancel", 500, 1, kind="explain")
    assert study.provider_for("explain").name == "chatgpt" and study.analysis.choice.stand_ins["claude"][1] == \
        tomorrow()
    window.close()


def test_the_notice_shows_in_the_window_or_as_a_windows_notification(qapp, tmp_path):
    window, _made, _opened = two_ais_window(tmp_path)
    notified, shown = [], []
    window.notification.connect(lambda title, text: notified.append(text))
    window.show_done = shown.append
    window.ai_notice("Claude is back")
    assert notified == ["Claude is back"] and not shown   # the window is not shown: Windows says it
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    window.ai_notice("ChatGPT goes on")
    assert shown == ["ChatGPT goes on"]
    window.close()
