"""Checks for Stage 10's rules (app/popups.py), with pretend days and times: what can pop up, the
limit of 3 non-urgent cards a day, free time, days off, "Later", the Inbox."""
from datetime import date, datetime, timedelta

from app import db, planner, popups, progress_store, study_store
from app.i18n import t
from tests.test_planner import MONDAY, add_date, add_document, add_subject

SETTINGS = popups.make_settings()


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute)


def keys(found: list) -> set[str]:
    return {item.key for item in found}


def kinds(found: list) -> list[str]:
    return [item.kind for item in found]


def test_the_urgent_ones():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    tp = add_document(conn, subject, "tp1.pdf", "tp", [60])
    add_date(conn, tp, "rendu", MONDAY - timedelta(days=1), "Rendu TP1")          # late
    add_date(conn, tp, "rendu", MONDAY - timedelta(days=2), "Rendu TP0", done=True)  # handed in: nothing
    add_date(conn, tp, "rendu", MONDAY + timedelta(days=1), "Rendu TP2")          # due tomorrow
    add_date(conn, tp, "examen", MONDAY + timedelta(days=1), "Examen")            # exam tomorrow
    add_date(conn, tp, "examen", MONDAY - timedelta(days=3), "Old exam")          # over: nothing
    found = popups.candidates(conn, at(MONDAY, 3))
    urgent = sorted((item.kind, item.data["title"]) for item in found if item.urgent)
    assert urgent == [("due", "Rendu TP2"), ("exam", "Examen"), ("late", "Rendu TP1")]
    late = next(item for item in found if item.kind == "late")
    view = popups.describe(popups.Message(1, late.key, late.kind, True, late.subject_id, late.data, "", None, None,
                                          None, None), MONDAY)
    assert view.title == t("pop_late_title") and view.line == "Rendu TP1 · Web"
    assert [action for action, _ in view.buttons] == ["handed_in", "not_yet", "not_required"]


def non_urgent(kind: str, key: str) -> popups.Candidate:
    return popups.Candidate(key, kind, None, {"count": 2, "subject": "Web", "days": 3, "items": [], "title": "x"})


def test_a_fourth_non_urgent_pop_up_goes_to_the_inbox():
    # The "Works when" of Stage 10: 4 things to say in one evening, 3 cards, 45 minutes apart.
    conn = db.connect(":memory:")
    found = [non_urgent("analyze", "a"), non_urgent("stopped", "b"), non_urgent("quiet", "c"),
             non_urgent("revision", "d")]
    shown = []
    for hour, minute in ((19, 0), (19, 20), (19, 46), (20, 35), (21, 30)):
        now = at(MONDAY, hour, minute)
        messages = popups.save(conn, found, now)
        chosen = popups.choose(conn, messages, now, SETTINGS, free=True, day_off=False)
        popups.mark_shown(conn, [message.id for message in chosen], now)
        shown.append([message.key for message in chosen])
    assert shown == [["a"], [], ["b"], ["c"], []]   # 19:20 is too soon after 19:00; a 4th is over the limit
    inbox = popups.inbox(conn)
    assert len(inbox) == 4 and popups.unread_count(conn) == 4
    assert next(message for message in inbox if message.key == "d").shown_at is None


def test_non_urgent_only_in_free_time_and_never_on_a_day_off():
    conn = db.connect(":memory:")
    messages = popups.save(conn, [non_urgent("stopped", "s"), non_urgent("plan", "p")], at(MONDAY, 8))
    # Outside the free time only today's plan may come (the first check of the day).
    chosen = popups.choose(conn, messages, at(MONDAY, 8), SETTINGS, free=False, day_off=False)
    assert [message.key for message in chosen] == ["p"]
    late = popups.save(conn, [popups.Candidate("late:x", "late", None, {})], at(MONDAY, 3))
    # On a day off: only the urgent ones, at any hour.
    chosen = popups.choose(conn, messages + late, at(MONDAY, 3), SETTINGS, free=True, day_off=True)
    assert [message.key for message in chosen] == ["late:x"]


def test_later_comes_back_tomorrow_and_an_answer_never():
    conn = db.connect(":memory:")
    now = at(MONDAY, 19)
    (message,) = popups.save(conn, [non_urgent("quiet", "q")], now)
    popups.mark_shown(conn, [message.id], now)
    popups.answer(conn, message.id, "later", now)
    again = popups.save(conn, [non_urgent("quiet", "q")], now)
    assert popups.choose(conn, again, at(MONDAY, 21), SETTINGS, free=True, day_off=False) == []
    tomorrow = at(MONDAY + timedelta(days=1), 19)
    again = popups.save(conn, [non_urgent("quiet", "q")], tomorrow)
    assert [message.key for message in popups.choose(conn, again, tomorrow, SETTINGS, True, False)] == ["q"]
    popups.answer(conn, again[0].id, "continue", tomorrow)
    later = at(MONDAY + timedelta(days=5), 19)
    again = popups.save(conn, [non_urgent("quiet", "q")], later)
    assert popups.choose(conn, again, later, SETTINGS, True, False) == []


def test_the_inbox():
    conn = db.connect(":memory:")
    now = at(MONDAY, 19)
    first, second, third = popups.save(conn, [non_urgent("quiet", "1"), non_urgent("hard", "2"),
                                              non_urgent("stopped", "3")], now)
    assert popups.unread_count(conn) == 3
    popups.mark_read(conn, first.id, now)
    popups.delete(conn, second.id)
    assert popups.unread_count(conn) == 1 and [message.key for message in popups.inbox(conn)] == ["3", "1"]
    # Read ones are kept until you delete them, unless the setting says 7 or 14 days.
    popups.clean(conn, 0, MONDAY + timedelta(days=30))
    assert len(popups.inbox(conn)) == 2
    popups.clean(conn, 7, MONDAY + timedelta(days=8))
    assert [message.key for message in popups.inbox(conn)] == ["3"]
    popups.delete_read(conn)
    assert len(popups.inbox(conn)) == 1
    assert popups.make_settings({"popups": {"inbox_keep_days": 5}}).inbox_keep_days == 0


def test_solved_messages_close_themselves():
    # K12: a message about something done elsewhere is done by itself: the hand-in ticked on another page, an exam
    # whose day is over, no file waiting any more, Claude back, logged in to Cyberlearn. The others stay open.
    from app import dates_store

    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    tp = add_document(conn, subject, "tp1.pdf", "tp", [60])
    add_date(conn, tp, "rendu", MONDAY + timedelta(days=1), "Rendu TP2")
    add_date(conn, tp, "examen", MONDAY + timedelta(days=1), "Examen")
    now = at(MONDAY, 19)
    found = popups.candidates(conn, now, waiting=3, login_days=10, ai_stop={"since": "2026-11-16T18:00:00"}) + [
        non_urgent("quiet", "quiet")]
    messages = {message.kind: message for message in popups.save(conn, found, now)}
    assert {"due", "exam", "analyze", "ai_stop", "quiet"} <= set(messages)
    assert popups.close_solved(conn, now, waiting=3, ai_stop={"since": "2026-11-16T18:00:00"}, logged_in=False) == []
    rendu = next(item for item in dates_store.deadline_items(conn) if item.kind == "rendu")
    dates_store.set_done(conn, rendu, True)   # ticked on the Deadlines page
    closed = popups.close_solved(conn, now, waiting=None, ai_stop={"since": "2026-11-16T18:00:00"})
    assert closed == [messages["due"].id] and popups.get(conn, messages["due"].id).done_at
    # The exam's day is over; no file waits; Claude goes on; the unknown (None) is not touched.
    later = at(MONDAY + timedelta(days=2), 9)
    closed = set(popups.close_solved(conn, later, waiting=0, ai_stop=None, logged_in=None))
    assert closed == {messages["exam"].id, messages["analyze"].id, messages["ai_stop"].id}
    assert not popups.get(conn, messages["quiet"].id).done_at


def test_a_date_is_reminded_7_and_3_days_before():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    lecture = add_document(conn, subject, "C1.pdf", "cours", [30])
    add_date(conn, lecture, "examen", MONDAY + timedelta(days=7), "Examen")
    for offset, reminded in ((0, True), (1, False), (4, True), (5, False)):
        found = popups.candidates(conn, at(MONDAY + timedelta(days=offset), 9))
        assert ("soon" in kinds(found)) is reminded, offset


def test_todays_plan_stopped_quiet_and_hard():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Web")
    lecture = add_document(conn, subject, "C1.pdf", "cours", [50, 50], found=MONDAY - timedelta(days=20))
    first, second = study_store.sections_of(conn, lecture)
    # Before 7:00 no plan; after, the day's blocks.
    assert "plan" not in kinds(popups.candidates(conn, at(MONDAY, 6)))
    plan = next(item for item in popups.candidates(conn, at(MONDAY, 8)) if item.kind == "plan")
    assert plan.data["count"] == 2 and plan.data["first"]["start"] == "19:15"
    # Nothing studied for 20 days: the subject is "quiet". Studied 3 days ago: "you stopped".
    assert "quiet" in kinds(popups.candidates(conn, at(MONDAY, 8)))
    progress_store.mark_studied(conn, first["id"], True)
    conn.execute("UPDATE sections SET studied_at = ? WHERE id = ?", ((MONDAY - timedelta(days=3)).isoformat(), first["id"]))
    found = popups.candidates(conn, at(MONDAY, 8))
    assert "stopped" in kinds(found) and "quiet" not in kinds(found)
    # A hard part you struggled with, once per section; a high difficulty alone is not enough.
    conn.execute("UPDATE sections SET difficulty = 5 WHERE id = ?", (second["id"],))
    assert "hard" not in kinds(popups.candidates(conn, at(MONDAY, 8)))
    progress_store.set_hard(conn, second["id"], True)
    found = popups.candidates(conn, at(MONDAY, 8))
    assert f"hard:{second['id']}" in keys(found)
    assert "hard" not in kinds(popups.candidates(conn, at(MONDAY, 8), known={f"hard:{second['id']}"}))
    # A day off: no plan card.
    planner.set_day_off(conn, MONDAY, True)
    assert "plan" not in kinds(popups.candidates(conn, at(MONDAY, 8)))


def test_every_kind_has_its_texts():
    for kind in popups.URGENT_KINDS + popups.ORDER:
        data = {"title": "Examen", "subject": "Web", "color": 0, "kind": "examen", "due_date": MONDAY.isoformat(),
                "due_time": "13:00", "count": 2, "days": 3, "section": "S", "document": "D",
                "reason": "limit" if kind == "ai_stop" else "days", "what": ["Cours 7"],
                "files": 2, "products": 1, "until": f"{MONDAY.isoformat()}T18:30", "exact": True, "since": "s",
                "items": [{"title": "Examen", "subject": "Web", "due_date": MONDAY.isoformat()}],
                "first": {"start": "19:15", "subject": "Web", "document": "D"},
                "minutes": 75, "subjects": [["Web", 0, 75]], "sections": 2, "answers": 3, "knew": 2,
                "late": [["Rendu", "Web", MONDAY.isoformat()]], "next": [["Examen", "Web", MONDAY.isoformat(), "", "examen"]]}
        view = popups.describe(popups.Message(1, "k", kind, kind in popups.URGENT_KINDS, None, data, "", None, None,
                                              None, None), MONDAY - timedelta(days=1))
        assert view.title and view.buttons and view.icon


def test_x_brings_an_urgent_card_back_after_the_delay():
    """K18: × on a card about work due, late work or tomorrow's exam: back after the delay, the same day only;
    0 or past midnight: only closed (each day makes its own message)."""
    conn = db.connect(":memory:")
    due = popups.Candidate("due:x:1", "due", None, {"due_date": MONDAY.isoformat()})

    def shown_at(hour: int, minute: int = 0) -> list[str]:
        current = popups.save(conn, [due], at(MONDAY, hour, minute))
        chosen = popups.choose(conn, current, at(MONDAY, hour, minute), SETTINGS, free=True, day_off=False)
        popups.mark_shown(conn, [message.id for message in chosen], at(MONDAY, hour, minute))
        return [message.key for message in chosen]

    assert shown_at(14) == ["due:x:1"]
    (message,) = popups.save(conn, [due], at(MONDAY, 14))
    popups.remind(conn, message.id, at(MONDAY, 14, 10), SETTINGS.remind_minutes)
    assert SETTINGS.remind_minutes == 60
    assert shown_at(15, 9) == [] and shown_at(15, 10) == ["due:x:1"] and shown_at(15, 30) == []
    popups.remind(conn, message.id, at(MONDAY, 23, 30), 60)      # back at 00:30: not this message any more
    assert shown_at(23, 59) == [] and popups.get(conn, message.id).read_at is not None
    other = popups.save(conn, [popups.Candidate("late:y:1", "late", None, {})], at(MONDAY, 9))[0]
    popups.mark_shown(conn, [other.id], at(MONDAY, 9))
    popups.remind(conn, other.id, at(MONDAY, 9, 5), 0)           # "Not before tomorrow"
    later = popups.save(conn, [popups.Candidate("late:y:1", "late", None, {})], at(MONDAY, 12))
    assert popups.choose(conn, later, at(MONDAY, 12), SETTINGS, free=True, day_off=False) == []
    # The setting: one of its choices, else the default.
    assert popups.make_settings({"popups": {"remind_minutes": 30}}).remind_minutes == 30
    assert popups.make_settings({"popups": {"remind_minutes": 7}}).remind_minutes == 60
    assert popups.REMIND_KINDS == ("late", "due", "exam")


def test_the_cards_clock_brings_it_back_when_chosen():
    """40: the card's clock: back after 15 minutes, 1 hour or 3 hours, or tomorrow; a card each day makes again (K18's
    kinds) is only closed when that would be past midnight, as its ×."""
    conn = db.connect(":memory:")
    due = popups.Candidate("due:x:1", "due", None, {"due_date": MONDAY.isoformat()})
    update = popups.Candidate("update:y", "update", None, {})   # urgent, not made again each day

    def shown(candidate, day, hour: int, minute: int = 0) -> bool:
        current = popups.save(conn, [candidate], at(day, hour, minute))
        chosen = popups.choose(conn, current, at(day, hour, minute), SETTINGS, free=True, day_off=False)
        popups.mark_shown(conn, [message.id for message in chosen], at(day, hour, minute))
        return [message.key for message in chosen] == [candidate.key]

    assert popups.SNOOZE_CHOICES == (15, 60, 180, 0)
    assert shown(due, MONDAY, 14)
    (message,) = popups.save(conn, [due], at(MONDAY, 14))
    popups.snooze(conn, message.id, at(MONDAY, 14, 5), 15)
    assert not shown(due, MONDAY, 14, 19) and shown(due, MONDAY, 14, 20)
    popups.snooze(conn, message.id, at(MONDAY, 22, 0), 180)        # past midnight: only closed
    assert popups.get(conn, message.id).read_at is not None and not shown(due, MONDAY, 23, 59)
    assert shown(update, MONDAY, 9)
    (other,) = popups.save(conn, [update], at(MONDAY, 9))
    popups.snooze(conn, other.id, at(MONDAY, 22, 0), 180)           # not made again: back at 01:00
    assert not shown(update, MONDAY, 23, 59) and shown(update, MONDAY + timedelta(days=1), 1, 0)
    popups.snooze(conn, other.id, at(MONDAY + timedelta(days=1), 9), 0)   # tomorrow, when the day's plan may come
    assert popups.get(conn, other.id).later_day == f"{(MONDAY + timedelta(days=2)).isoformat()}T07:00:00"
    assert not shown(update, MONDAY + timedelta(days=2), 6, 59) and shown(update, MONDAY + timedelta(days=2), 7, 0)
