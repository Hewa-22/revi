"""
Pop-ups (Stage 10): what can pop up now, and which of it appears as a card. No window here: the
card is app/ui/popup_card.py and the clicks go through app/ui/popup_control.py. The rules are in
PLAN.md, point 3:
  - urgent, at any time and also on a day off (a card that stays until you answer, with a
    sound): a late hand-in, a hand-in due today or tomorrow, an exam or test tomorrow; once per
    item a day
  - non-urgent, at most 3 a day, only in your free time, at least 45 minutes apart, none on a day
    off, in this order: files waiting for analysis, dates in 7 or 3 days, today's plan, "you
    stopped", a subject not studied for 7 days, a hard part (once per section), "behind"
    (Sundays), the first revision day of an exam. "Today's plan" comes first at the first check
    of the day (from 7:00), whatever the hour. M8: the week's recap (Settings: its day and time,
    Sunday 18:00 by default) comes first among them, up to two days after its time
  - everything that can pop up is at once a message of the Inbox; "Later" lets it come back on
    the next day; K18: × on a card about work due, late work or tomorrow's exam brings it back
    after an hour (Settings, Advanced: "remind_minutes")
  - O15 (stage 6): "What was your mark?", a quiet card the day after an exam or a test without a grade, with its field
    ("Not out yet" asks again a week later, at most four times); the ones older than two weeks when first seen are
    asked once, all together (the Marks page)
"""
import json
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from app import announced, cyberlearn, dates_store, i18n, marks, planner, progress_store, recap, study_store
from app.ai import catalog
from app.analysis import plain
from app.config import DEFAULTS, number_in
from app.i18n import t

URGENT_KINDS = ("late", "due", "exam", "update", "ai_stop", "screen")
# K13: the messages that ask you to do something: while not answered, at the top of the Inbox.
ACTION_KINDS = ("late", "due", "exam", "update", "ai_stop", "analyze", "login", "revision", "mark", "marks_old")
SILENT_KINDS = ("ai_stop", "screen")  # H5, K20: shown at once and kept until answered, but without the sound
REMIND_KINDS = ("late", "due", "exam")   # K18: their × brings them back after `remind_minutes`, the same day
SNOOZE_CHOICES = (15, 60, 180, 0)        # 40: the card's clock, in minutes (0: tomorrow)
DATE_KINDS = ("late", "due", "exam")     # P18: one message a day per date, its key made of the date's key
REMIND_CHOICES = (15, 30, 60, 120, 180, 0)   # the Settings page's choices; 0: not before the next day
# P38: made once (their key holds no day), so never found again as candidates: "Later" brings the message itself back.
ONCE_KINDS = ("hard", "revision", "mark", "marks_old")
ORDER = ("recap", "analyze", "soon", "plan", "mark", "marks_old", "login", "stopped", "quiet", "hard", "behind",
         "revision")  # first comes first
MARK_AFTER_DAYS = 1     # O15 (the user's answer): the question comes the day after an exam or a test
MARK_RECENT_DAYS = 14   # ... a date older than this when first seen is asked with the others, together
NOT_OUT_DAYS = 7        # "Not out yet": asked again this many days later
NOT_OUT_TIMES = 4       # ... at most this many times; then the date waits on the Marks card
SOON_DAYS = (7, 3)           # a date gets a reminder when this many days are left
STOPPED_DAYS = 2             # "you stopped 2 days ago"
QUIET_DAYS = 7               # "a subject you have not studied for 7 days"
PLAN_FROM = time(7, 0)       # today's plan never comes before this hour (an app that runs all night)
ICONS = {"late": "clock", "due": "calendar", "exam": "graduation-cap", "analyze": "sparkles", "soon": "calendar",
         "plan": "house", "stopped": "play", "quiet": "book-open", "hard": "triangle-alert",
         "behind": "triangle-alert", "revision": "graduation-cap", "login": "globe",
         "update": "download", "ai_stop": "sparkles", "screen": "refresh-cw", "recap": "chart-line",
         "mark": "chart-line", "marks_old": "chart-line"}


@dataclass
class PopupSettings:
    per_day: int
    gap_minutes: int
    hide_after_minutes: int
    inbox_keep_days: int
    remind_minutes: int = 60
    recap_day: str = "sun"      # M8: "mon" … "sun", or "off"
    recap_time: str = "18:00"


def make_settings(config: dict | None = None) -> PopupSettings:
    """config.json's "popups" group, with the defaults for what is missing or wrong."""
    defaults = DEFAULTS["popups"]
    group = {**defaults, **((config or {}).get("popups") or {})}

    def number(name: str, lowest: int) -> int:
        return number_in(group[name], defaults[name], lowest)

    keep, remind = number("inbox_keep_days", 0), number("remind_minutes", 0)
    day = group["recap_day"] if group["recap_day"] in (*recap.DAYS, recap.OFF) else defaults["recap_day"]
    try:
        clock = datetime.strptime(str(group["recap_time"]), "%H:%M").strftime("%H:%M")
    except ValueError:
        clock = defaults["recap_time"]
    return PopupSettings(number("per_day", 0), number("gap_minutes", 0), number("hide_after_minutes", 1),
                         keep if keep in (0, 7, 14) else defaults["inbox_keep_days"],
                         remind if remind in REMIND_CHOICES else defaults["remind_minutes"], day, clock)


@dataclass
class Candidate:
    """Something that can pop up now."""

    key: str                   # what it is about (the same key is one message)
    kind: str
    subject_id: int | None
    data: dict                 # the values of its texts and buttons

    @property
    def urgent(self) -> bool:
        return self.kind in URGENT_KINDS


@dataclass
class Message:
    """A pop-up the app made: a card when it was shown, and a row of the Inbox."""

    id: int
    key: str
    kind: str
    urgent: bool
    subject_id: int | None
    data: dict
    made_at: str
    shown_at: str | None
    later_day: str | None
    read_at: str | None
    done_at: str | None
    deleted: bool = False      # P40: out of the Inbox: it never pops up again


def _message(row) -> Message:
    return Message(row["id"], row["key"], row["kind"], bool(row["urgent"]), row["subject_id"], json.loads(row["data"]),
                   row["made_at"], row["shown_at"], row["later_day"], row["read_at"], row["done_at"],
                   bool(row["deleted"]))


# ----- what can pop up now -----

def _item_data(item: dates_store.Item) -> dict:
    return {"key": item.key, "title": item.title, "subject": item.subject, "subject_id": item.subject_id,
            "color": item.color, "kind": item.kind, "due_date": item.due_date, "due_time": item.due_time}


def candidates(conn: sqlite3.Connection, now: datetime, waiting: int = 0, config: dict | None = None,
               provider: str = "", known: set[str] = frozenset(), login_days: int | None = None,
               ai_stop: dict | None = None, recap_at: tuple[str, str] | None = None) -> list[Candidate]:
    """Everything that can pop up now. `waiting`: the files waiting for analysis (the analysis
    question). `known`: the keys of the messages already made (they are not computed again).
    `login_days`: remind you to log in to Cyberlearn when your last login is this old (17b); None
    when you are logged in now. `ai_stop`: the AI stopped while files or products wait (H5,
    AnalysisController.pause_info()); one message per stop. `recap_at`: the week's recap's day and time (M8)."""
    today = now.date()
    found = []
    if ai_stop:
        found.append(Candidate(f"ai_stop:{ai_stop['since']}", "ai_stop", None, ai_stop))
    when = recap.moment(now, *recap_at) if recap_at else None
    if when is not None and now - when <= recap.LATE:
        # Its numbers are counted once; afterwards it is only found again (its card may wait for your free time).
        key = f"recap:{when.date()}"
        found.append(Candidate(key, "recap", None, {} if key in known else recap.make(conn, when)))
    items = dates_store.deadline_items(conn)
    in_plan = {row["id"]: row["name"] for row in conn.execute(
        "SELECT id, name FROM subjects WHERE active = 1 AND in_plan = 1 ORDER BY name COLLATE NOCASE")}
    for item in items:
        state, days = dates_store.status(item, today)
        if item.doable and state == "late" and days <= dates_store.RECENT_DAYS:
            found.append(Candidate(f"late:{item.key}:{today}", "late", item.subject_id, _item_data(item)))
        elif item.doable and state in ("today", "tomorrow"):
            found.append(Candidate(f"due:{item.key}:{today}", "due", item.subject_id, _item_data(item)))
        elif item.kind in planner.EXAM_KINDS and state == "tomorrow":
            found.append(Candidate(f"exam:{item.key}:{today}", "exam", item.subject_id, _item_data(item)))
    if waiting:
        found.append(Candidate(f"analyze:{today}", "analyze", None, {"count": waiting}))
    soon = [item for item in items if dates_store.status(item, today)[0] == "soon"
            and dates_store.status(item, today)[1] in SOON_DAYS]
    if soon:
        found.append(Candidate(f"soon:{today}", "soon", None, {"items": [_item_data(item) for item in soon]}))
    settings = planner.make_settings(config)
    # An announced day (17d): new material on Cyberlearn today. Urgent; it replaces the login reminder.
    updates: dict[int, list] = {}
    for item in announced.due(conn, now):
        if item.channel == "cyberlearn":
            updates.setdefault(item.subject_id, []).append(item)
    for subject_id, coming in updates.items():
        found.append(Candidate(f"update:{subject_id}:{today}", "update", subject_id,
                               {"subject": coming[0].subject, "color": coming[0].color,
                                "what": [item.what for item in coming]}))
    if login_days and not updates:
        reason = cyberlearn.login_reason(conn, now, login_days)
        if reason:
            last = cyberlearn.last_login(conn)
            found.append(Candidate(f"login:{today}", "login", None,
                                   {"reason": reason, "days": (today - last.date()).days if last else 0}))
    plan = None   # C2a: today's plan, made once for "plan" and Sunday's "behind"
    if now.time() >= PLAN_FROM and f"plan:{today}" not in known:
        plan = planner.make_plan(conn, config, today, now.time(), days=1, provider=provider)
        found += _plan(plan, now)
    found += _stopped(conn, today, in_plan)
    found += _hard(conn, in_plan, known)
    week = today.isocalendar()
    if today.weekday() == 6 and f"behind:{week.year}-{week.week}" not in known:
        result = plan or planner.make_plan(conn, config, today, now.time(), days=1, provider=provider)
        if result.behind:   # O19: never for a review or a practice session before an exam
            found.append(Candidate(f"behind:{week.year}-{week.week}", "behind", None, {"count": len(result.behind)}))
    for item in items:
        days = settings.revision_days.get(item.kind, 0)
        if (item.kind in planner.EXAM_KINDS and days and item.subject_id in in_plan and item.due_date
                and not item.done and date.fromisoformat(item.due_date) - timedelta(days=days) == today):
            key = planner.exam_key(item)
            found.append(Candidate(f"revision:{key[0]}:{key[1]}:{key[2]}", "revision", item.subject_id,
                                   _item_data(item)))
    found += _marks(conn, items, today, known)
    return found


def mark_asked(item: dates_store.Item, state: "marks.SubjectMarks | None") -> bool:
    """O15: whether a past exam or test without its grade is asked about: its subject has no parts yet (the card
    proposes them), or a part takes it (or may: P41), or a part takes no dates (its grades are typed by hand)."""
    if state is None or not state.parts:
        return True
    part_id, choices = marks.date_part(state, item)
    return bool(part_id or choices)


def _marks(conn, items: list, today: date, known: set[str]) -> list[Candidate]:
    """O15: "What was your mark?" for each exam or test of the last two weeks, from the day after it, while it has no
    grade (one message per date, made once); the older ones, never asked, in one message together (once)."""
    past = [item for item in items if item.kind in planner.EXAM_KINDS and item.due_date
            and (today - date.fromisoformat(item.due_date)).days >= MARK_AFTER_DAYS]
    waiting = [item for item in past if f"mark:{item.key}" not in known]
    if not waiting:
        return []
    graded: set[str] = set()
    for subject_id in {item.subject_id for item in waiting}:
        graded |= marks.graded_dates(conn, subject_id, [item for item in items if item.subject_id == subject_id])
    waiting = [item for item in waiting if item.key not in graded]
    states: dict[int, marks.SubjectMarks | None] = {}
    settings = marks.make_settings()
    found, old = [], []
    for item in waiting:
        recent = (today - date.fromisoformat(item.due_date)).days <= MARK_RECENT_DAYS
        if not recent and "marks_old" in known:
            continue
        if item.subject_id not in states:
            has_parts = conn.execute("SELECT 1 FROM mark_parts WHERE subject_id = ?", (item.subject_id,)).fetchone()
            states[item.subject_id] = marks.subject_marks(conn, item.subject_id, today, settings) if has_parts else None
        if not mark_asked(item, states[item.subject_id]):
            continue
        if recent:
            found.append(Candidate(f"mark:{item.key}", "mark", item.subject_id, {**_item_data(item), "asked": 0}))
        else:
            old.append(item)
    if old:
        found.append(Candidate("marks_old", "marks_old", None, {"count": len(old), "keys": [item.key for item in old]}))
    return found


def _plan(result: planner.Plan, now: datetime) -> list[Candidate]:
    """Today's plan (`result`, made at `now`): the blocks still to come today."""
    blocks = [block for block in result.blocks if block.day == now.date()]
    if not blocks or result.days[0].kind == "off":
        return []
    work, piece, _ = blocks[0].pieces[0]
    first = {"start": planner.clock(blocks[0].start), "subject": work.row["subject"], "color": work.row["subject_color"],
             "document": study_store.name_of(work.row)}
    return [Candidate(f"plan:{now.date()}", "plan", work.row["subject_id"], {"count": len(blocks), "first": first})]


def _stopped(conn, today: date, in_plan: dict) -> list[Candidate]:
    """"You stopped 2 days ago" (all your study), and the subjects of the plan you have not
    studied for 7 days (since their first files were found, if never)."""
    found = []
    last = progress_store.last_studied_by_subject(conn)
    if last:
        subject_id = max(last, key=lambda key: last[key])
        day = date.fromisoformat(last[subject_id][:10])
        if (today - day).days >= STOPPED_DAYS and subject_id in in_plan:
            found.append(Candidate(f"stopped:{day}", "stopped", subject_id,
                                   {"subject": in_plan[subject_id], "days": (today - day).days}))
    for subject_id, name in in_plan.items():
        since = last.get(subject_id)
        if since is None:
            first = conn.execute("SELECT MIN(first_seen) FROM files WHERE subject_id = ? AND event != 'missing'",
                                 (subject_id,)).fetchone()[0]
            since = first
        if not since:
            continue
        day = date.fromisoformat(since[:10])
        if (today - day).days < QUIET_DAYS:
            continue   # C2a: a subject's progress is counted only when it may be quiet
        percent = progress_store.subject_progress(conn, subject_id).percent
        if percent is not None and percent < 100:
            found.append(Candidate(f"quiet:{subject_id}:{day}", "quiet", subject_id,
                                   {"subject": name, "days": (today - day).days}))
    return found


def _hard(conn, in_plan: dict, known: set[str]) -> list[Candidate]:
    """The first hard part you struggled with (you clicked "Hard", it took you long, or you missed
    its questions; a high difficulty alone is not enough), once per section."""
    for subject_id, name in in_plan.items():
        for row, section, reasons in progress_store.hard_parts(conn, name):
            if set(reasons) - {"difficulty"} and f"hard:{section['id']}" not in known:
                return [Candidate(f"hard:{section['id']}", "hard", subject_id,
                                  {"subject": name, "file_id": row["id"], "section_id": section["id"],
                                   "section": section["title_fr"], "document": study_store.name_of(row)})]
    return []


# ----- the messages -----

def save(conn: sqlite3.Connection, found: list[Candidate], now: datetime) -> list[Message]:
    """Make a message of every candidate that has none yet; the messages of all of them."""
    stamp = now.isoformat(timespec="seconds")
    with conn:
        for candidate in found:
            if candidate.kind in DATE_KINDS or candidate.kind == "mark":
                _follow_key(conn, candidate, now)
            conn.execute("INSERT OR IGNORE INTO messages (key, kind, urgent, subject_id, data, made_at) VALUES (?, ?, ?, ?, ?, ?)",
                         (candidate.key, candidate.kind, int(candidate.urgent), candidate.subject_id,
                          json.dumps(candidate.data, ensure_ascii=False), stamp))
    if not found:
        return []
    marks = ", ".join("?" for _ in found)
    rows = conn.execute(f"SELECT * FROM messages WHERE key IN ({marks})", [candidate.key for candidate in found])
    return [_message(row) for row in rows]


def _follow_key(conn: sqlite3.Connection, candidate: Candidate, now: datetime) -> None:
    """P18: today's message about the same date under another key (made before the update of 2026-11-25, or
    before a second date of its kind came on its day and added the time to its key) takes the new key: the
    same card does not come twice in a day, and keeps its state (shown, read, answered)."""
    if conn.execute("SELECT 1 FROM messages WHERE key = ?", (candidate.key,)).fetchone():
        return
    data = candidate.data
    same = ("subject_id", "kind", "due_date", "due_time")
    # O15: a mark's question is made once (its key holds no day).
    pattern = "mark:%" if candidate.kind == "mark" else f"%:{now.date()}"
    for row in conn.execute("SELECT id, key, data FROM messages WHERE kind = ? AND key LIKE ?",
                            (candidate.kind, pattern)).fetchall():
        old = json.loads(row["data"])
        if all(old.get(name) == data.get(name) for name in same) and plain(old.get("title", "")) == plain(
                data.get("title", "")):
            conn.execute("UPDATE messages SET key = ?, data = ? WHERE id = ?",
                         (candidate.key, json.dumps({**old, "key": data["key"]}, ensure_ascii=False), row["id"]))
            return


def postpone(conn: sqlite3.Connection, candidate: Candidate, now: datetime) -> None:
    """Make this message now and put it off to tomorrow (H5, "Remind me next time": the "files to
    analyze" reminder does not come a minute later, but the next day)."""
    (message,) = save(conn, [candidate], now)
    if not message.done_at:
        answer(conn, message.id, "later", now)


def known_keys(conn: sqlite3.Connection, since: date) -> set[str]:
    """The keys of the messages made since this day, and of the once-only ones (hard parts, "behind", recaps, the
    marks' questions)."""
    rows = conn.execute("SELECT key FROM messages WHERE made_at >= ? OR kind IN ('hard', 'behind', 'recap', 'mark',"
                        " 'marks_old')", (since.isoformat(),))
    return {row["key"] for row in rows}


def ask_again(conn: sqlite3.Connection, message_id: int, now: datetime) -> bool:
    """O15, "Not out yet": the mark's question comes back a week later; the fourth time, it stops asking (the date
    waits on the Marks card). Returns whether it will ask again."""
    message = get(conn, message_id)
    if message is None:
        return False
    asked = int(message.data.get("asked", 0)) + 1
    stamp = now.isoformat(timespec="seconds")
    with conn:
        conn.execute("UPDATE messages SET data = ?, read_at = COALESCE(read_at, ?) WHERE id = ?",
                     (json.dumps({**message.data, "asked": asked}, ensure_ascii=False), stamp, message_id))
        if asked >= NOT_OUT_TIMES:
            conn.execute("UPDATE messages SET done_at = ? WHERE id = ?", (stamp, message_id))
            return False
        conn.execute("UPDATE messages SET later_day = ? WHERE id = ?",
                     ((now.date() + timedelta(days=NOT_OUT_DAYS)).isoformat(), message_id))
    return True


def postponed(conn: sqlite3.Connection, now: datetime) -> list[Message]:
    """P38: the messages made once (`ONCE_KINDS`) whose "Later" day has come; 41a: any message the card's clock put
    off until a moment of today that has come ("Today's plan", "behind" and "The screen changed" are not found again
    as candidates). They come back as cards."""
    stamp = now.isoformat(timespec="seconds")
    marks = ", ".join("?" for _ in ONCE_KINDS)
    rows = conn.execute(f"SELECT * FROM messages WHERE (kind IN ({marks}) OR (later_day LIKE '%T%' AND later_day >= ?))"
                        " AND done_at IS NULL AND deleted = 0 AND later_day IS NOT NULL AND later_day <= ?",
                        (*ONCE_KINDS, now.date().isoformat(), stamp))
    return [message for message in map(_message, rows) if _may_show(message, stamp)]


def _back_now(message: Message, moment: str) -> bool:
    """41a: put off by the card's clock (or K18's ×) until a moment that has come: it comes back whatever the
    non-urgent cards' limits."""
    return bool(message.later_day) and "T" in message.later_day and _may_show(message, moment)


def show_again(conn: sqlite3.Connection) -> int:
    """P38, at the app's start: an urgent card that was on the screen when the app or the PC stopped (shown, not
    answered, closed or read) comes again. Returns how many."""
    with conn:
        return conn.execute("UPDATE messages SET shown_at = NULL WHERE urgent = 1 AND shown_at IS NOT NULL"
                            " AND done_at IS NULL AND read_at IS NULL AND deleted = 0").rowcount


def _may_show(message: Message, now: str) -> bool:
    """`now` as "YYYY-MM-DDTHH:MM:SS". `later_day` holds a day ("Later": from that day on) or, K18, a moment (×:
    from then on); compared as text, a day comes before every moment of that day."""
    if message.done_at or message.deleted:
        return False
    if message.later_day:
        return message.later_day <= now and (message.shown_at is None or message.shown_at < message.later_day)
    return message.shown_at is None


def choose(conn: sqlite3.Connection, current: list[Message], now: datetime, settings: PopupSettings, free: bool,
           day_off: bool) -> list[Message]:
    """Which of the current messages appear now as cards. Every urgent one; at most one
    non-urgent one, when the day's limit, the gap since the last one, your free time (except
    today's plan) and no day off allow it."""
    today, moment = now.date().isoformat(), now.isoformat(timespec="seconds")
    show = [message for message in current
            if (message.urgent and _may_show(message, moment)) or _back_now(message, moment)]
    if day_off:
        return show
    shown = [row[0] for row in conn.execute(
        "SELECT shown_at FROM messages WHERE urgent = 0 AND shown_at >= ? ORDER BY shown_at DESC", (today,))]
    if len(shown) >= settings.per_day:
        return show
    if shown and now - datetime.fromisoformat(shown[0]) < timedelta(minutes=settings.gap_minutes):
        return show
    shown_now = {message.id for message in show}
    waiting = sorted((message for message in current
                      if not message.urgent and message.id not in shown_now and _may_show(message, moment)),
                     key=lambda message: (message.kind != "plan", ORDER.index(message.kind)))
    chosen = next((message for message in waiting if free or message.kind == "plan"), None)
    return show + ([chosen] if chosen is not None else [])


def mark_shown(conn: sqlite3.Connection, ids: list[int], now: datetime) -> None:
    with conn:
        conn.executemany("UPDATE messages SET shown_at = ? WHERE id = ?",
                         [(now.isoformat(timespec="seconds"), number) for number in ids])


def answer(conn: sqlite3.Connection, message_id: int, action: str, now: datetime) -> None:
    """You clicked a card's button: "later" (it may come back tomorrow), "close" (×) or an
    answer (it is done: never again)."""
    stamp = now.isoformat(timespec="seconds")
    with conn:
        if action == "later":
            conn.execute("UPDATE messages SET later_day = ?, read_at = ? WHERE id = ?",
                         ((now.date() + timedelta(days=1)).isoformat(), stamp, message_id))
        elif action == "close":
            conn.execute("UPDATE messages SET read_at = COALESCE(read_at, ?) WHERE id = ?", (stamp, message_id))
        else:
            conn.execute("UPDATE messages SET done_at = ?, read_at = COALESCE(read_at, ?) WHERE id = ?",
                         (stamp, stamp, message_id))


def remind(conn: sqlite3.Connection, message_id: int, now: datetime, minutes: int) -> None:
    """K18, × on a card about work due, late work or tomorrow's exam: it comes back after `minutes`, the same day.
    With 0, or past midnight, it is only closed: each day makes its own message anyway."""
    back = now + timedelta(minutes=minutes)
    if minutes <= 0 or back.date() != now.date():
        answer(conn, message_id, "close", now)
        return
    _back_at(conn, message_id, back, now)


def snooze(conn: sqlite3.Connection, message_id: int, now: datetime, minutes: int) -> None:
    """40, the card's clock: it comes back after `minutes`, or tomorrow (0) when the day's plan may come (41a: a
    moment, so that a card found only once comes back too). A message made for this day (its key ends with the day,
    and Sunday's "behind") is only closed when that is past midnight, as K18's ×: the next day brings its own."""
    message = get(conn, message_id)
    if message is None:
        return
    if minutes > 0:
        back = now + timedelta(minutes=minutes)
    else:
        back = datetime.combine(now.date() + timedelta(days=1), PLAN_FROM)
    made_for_today = (message.kind in REMIND_KINDS or message.kind == "behind"
                      or message.key.endswith(f":{now.date().isoformat()}"))
    if made_for_today and back.date() != now.date():
        answer(conn, message_id, "close", now)
    else:
        _back_at(conn, message_id, back, now)


def _back_at(conn: sqlite3.Connection, message_id: int, back: datetime, now: datetime) -> None:
    """It comes back at that moment (`later_day` holds it: _may_show)."""
    with conn:
        conn.execute("UPDATE messages SET later_day = ?, read_at = COALESCE(read_at, ?) WHERE id = ?",
                     (back.isoformat(timespec="seconds"), now.isoformat(timespec="seconds"), message_id))


def close_screen(conn: sqlite3.Connection, now: datetime) -> list[int]:
    """K20: the screen's scale is right again (or the app started again): "The screen changed" is done."""
    ids = [row[0] for row in conn.execute("SELECT id FROM messages WHERE kind = 'screen' AND done_at IS NULL")]
    if ids:
        with conn:
            conn.executemany("UPDATE messages SET done_at = ? WHERE id = ?",
                             [(now.isoformat(timespec="seconds"), number) for number in ids])
    return ids


def close_solved(conn: sqlite3.Connection, now: datetime, waiting: int | None = None, ai_stop: dict | None = None,
                 logged_in: bool | None = None) -> list[int]:
    """K12: a message about something done elsewhere is done by itself (the Inbox shows it greyed, "Done"):
    a hand-in or an exam you ticked (or deleted), an exam whose day is over, "files to analyze" when none
    waits (`waiting`), "Claude stopped" when it goes on again (`ai_stop`: the stop now, or None),
    "log in to Cyberlearn" once you are logged in (`logged_in`). None: not known now (not checked).
    Returns the ids of the messages it closed (their cards leave)."""
    today = now.date().isoformat()
    open_ones = [_message(row) for row in conn.execute(
        "SELECT * FROM messages WHERE done_at IS NULL AND deleted = 0")]
    if not open_ones:
        return []
    dates = dates_store.deadline_items(conn, include_removed=True)
    graded: dict[int, set[str]] = {}

    def over(data: dict, exam: bool) -> bool:
        item = dates_store.find(dates, data.get("key", ""))
        return item is None or item.done or (exam and item.due_date < today)

    def has_mark(key: str) -> bool:
        """O15: the date is gone, or got its grade (or "Not graded") elsewhere, on the Marks card."""
        item = dates_store.find(dates, key)
        if item is None or item.removed:
            return True
        if item.subject_id not in graded:
            graded[item.subject_id] = marks.graded_dates(
                conn, item.subject_id, [each for each in dates if each.subject_id == item.subject_id])
        return item.key in graded[item.subject_id]

    closed = []
    for message in open_ones:
        kind, data = message.kind, message.data
        if kind in ("late", "due"):
            solved = over(data, exam=False)
        elif kind in ("exam", "revision"):
            solved = over(data, exam=True)
        elif kind == "soon":
            solved = all(over(each, exam=each.get("kind") in planner.EXAM_KINDS) for each in data.get("items", []))
        elif kind == "analyze":
            solved = waiting == 0
        elif kind == "ai_stop":
            solved = ai_stop is None or message.key != f"ai_stop:{ai_stop['since']}"
        elif kind == "login":
            solved = logged_in is True
        elif kind == "mark":
            solved = has_mark(data.get("key", ""))
        elif kind == "marks_old":
            solved = all(has_mark(key) for key in data.get("keys", []))
        else:
            solved = False
        if solved:
            closed.append(message.id)
    if closed:
        stamp = now.isoformat(timespec="seconds")
        with conn:
            conn.executemany("UPDATE messages SET done_at = ? WHERE id = ?", [(stamp, number) for number in closed])
    return closed


# ----- the Inbox -----

def get(conn: sqlite3.Connection, message_id: int) -> Message | None:
    row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
    return _message(row) if row is not None else None


def inbox(conn: sqlite3.Connection) -> list[Message]:
    """Every message not deleted, the newest first."""
    rows = conn.execute("SELECT * FROM messages WHERE deleted = 0 ORDER BY made_at DESC, id DESC")
    return [_message(row) for row in rows]


def inbox_groups(messages: list[Message], today: date) -> list[tuple[str, list[Message]]]:
    """K13: the Inbox's groups, in order: what still waits for you (asks you to do something, not answered), then
    the rest by day: "today", "yesterday", "earlier" (each the newest first). Empty groups are left out."""
    waiting = [message for message in messages if message.kind in ACTION_KINDS and not message.done_at]
    days: dict[str, list[Message]] = {"today": [], "yesterday": [], "earlier": []}
    for message in messages:
        if message in waiting:
            continue
        made = date.fromisoformat(message.made_at[:10])
        days["today" if made == today else "yesterday" if made == today - timedelta(days=1) else "earlier"].append(
            message)
    return [(key, group) for key, group in (("waiting", waiting), *days.items()) if group]


def unread_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM messages WHERE deleted = 0 AND read_at IS NULL").fetchone()[0]


def mark_read(conn: sqlite3.Connection, message_id: int, now: datetime) -> None:
    with conn:
        conn.execute("UPDATE messages SET read_at = COALESCE(read_at, ?) WHERE id = ?",
                     (now.isoformat(timespec="seconds"), message_id))


def mark_all_read(conn: sqlite3.Connection, now: datetime) -> None:
    """You looked at the Inbox: everything in it is read (the sidebar's count goes)."""
    with conn:
        conn.execute("UPDATE messages SET read_at = ? WHERE read_at IS NULL AND deleted = 0",
                     (now.isoformat(timespec="seconds"),))


def delete(conn: sqlite3.Connection, message_id: int) -> None:
    """Out of the Inbox (the row stays, so the same thing does not pop up again)."""
    with conn:
        conn.execute("UPDATE messages SET deleted = 1, read_at = COALESCE(read_at, made_at) WHERE id = ?",
                     (message_id,))


# P40: a message that still waits for your answer (K13's first group) stays, also when it was read.
_NOT_WAITING = ("NOT (kind IN (" + ", ".join(f"'{kind}'" for kind in ACTION_KINDS) + ") AND done_at IS NULL)")


def delete_read(conn: sqlite3.Connection) -> None:
    """"Delete read": the read messages leave the Inbox, but never one that still waits for your answer (P40)."""
    with conn:
        conn.execute("UPDATE messages SET deleted = 1 WHERE read_at IS NOT NULL AND " + _NOT_WAITING)


def clean(conn: sqlite3.Connection, keep_days: int, today: date) -> None:
    """The setting "inbox_keep_days": a read message goes away after 7 or 14 days (0: never); one that still waits
    for your answer stays (P40)."""
    if keep_days:
        with conn:
            conn.execute("UPDATE messages SET deleted = 1 WHERE read_at IS NOT NULL AND read_at < ? AND "
                         + _NOT_WAITING, ((today - timedelta(days=keep_days)).isoformat(),))


# ----- what a message says -----

@dataclass
class View:
    """The texts, icon and buttons of a card or of a row of the Inbox."""

    title: str
    line: str                  # the item: "TP 4 · Langage C"
    detail: str
    icon: str
    color: int | None          # the subject's colour (its dot), or None
    buttons: list              # (action, label); the first one is the main one
    # O15: a mark's field: {"part_id": its part or None, "parts": [(id, name)] to choose from, "levels": [...]}
    field: dict | None = None


def _day_title(due: str, today: date, today_key: str, tomorrow_key: str, past_key: str) -> str:
    """P40: a card's or an Inbox row's title says the day as it is now: "Due today", "Due tomorrow", or for an old
    message "Was due Mon 23" (it said "Due tomorrow" after its day)."""
    day = date.fromisoformat(due)
    if day == today:
        return t(today_key)
    if day > today:
        return t(tomorrow_key)
    return t(past_key, date=recap.day_label(due))


def _when(due: str, today: date) -> str:
    days = (today - date.fromisoformat(due)).days
    return t("pop_yesterday") if days == 1 else t("pop_days_ago", days=days)


def _back_text(data: dict, today: date, ai: str = "") -> str:
    """When the AI comes back (its own time, `exact`), or when it is tried again."""
    until = datetime.fromisoformat(data["until"])
    clock, days = until.strftime("%H:%M"), (until.date() - today).days
    when = (t("pop_ai_at", time=clock) if days <= 0 else t("pop_ai_tomorrow_at", time=clock) if days == 1
            else t("pop_ai_days_at", days=days, time=clock))   # a weekly limit
    if not data["exact"]:
        return t("pop_ai_next_try", time=when)
    return t("pop_ai_other_back_at", ai=ai, time=when) if ai else t("pop_ai_back_at", time=when)


OTHER_WHYS = ("limit", "login", "subscription", "not_installed", "model", "update", "offline", "no_answer",
              "unread")


def _with_next(view: View, data: dict) -> View:
    """R4 (L4): "Go on with ChatGPT" first when the next AI of My AIs can (until the first comes back); with no other
    AI in the list, "Add a new AI…" and a line that asks."""
    after = data.get("next")
    if isinstance(after, str) and after:
        view.buttons = [("ai_next", t("pop_ai_go_on_with", ai=catalog.label_of(after)))] + view.buttons
    elif data.get("alone") is True and data.get("reason") in NEXT_STOPS:
        view.buttons = [("my_ais", t("pop_ai_add_ai"))] + [button for button in view.buttons if button[0] != "my_ais"]
        view.detail = i18n.lines(view.detail, t("pop_ai_add_ai_hint"))
    return view


NEXT_STOPS = ("limit", "login", "subscription", "not_installed", "script", "update")


def _other_stop_view(data: dict, today: date, known: catalog.KnownAi, waiting: str) -> View:
    """R4: the same card for another AI of My AIs, in its own words (its tool, its login)."""
    reason = data["reason"]
    title = t("pop_ai_other_stop_title", ai=known.label)
    why = t("pop_ai_other_why_" + (reason if reason in OTHER_WHYS else "offline"), ai=known.label, tool=known.tool)
    try_now, remind = ("ai_try_now", t("pop_ai_try_now")), ("ai_remind", t("pop_ai_remind"))
    return _with_next(_other_stop_buttons(data, today, known, waiting, title, why, try_now, remind), data)


def _other_stop_buttons(data: dict, today: date, known: catalog.KnownAi, waiting: str, title: str, why: str,
                        try_now: tuple, remind: tuple) -> View:
    reason = data["reason"]
    if known.way == "local" and reason in ("not_installed", "model"):   # R4c: Ollama on this PC
        buttons = [("ai_settings", t("pop_ai_choose_model"))] if reason == "model" else []
        return View(title, t("pop_ai_local_why_" + reason), waiting, ICONS["ai_stop"], None,
                    buttons + [try_now, remind])
    if known.way == "key" and reason in ("login", "subscription"):   # R4b: a key to save (again) in My AIs
        return View(title, t("pop_ai_key_why_login", ai=known.label), waiting, ICONS["ai_stop"], None,
                    [("my_ais", t("pop_ai_open_my_ais")), try_now, remind])
    if reason in ("login", "subscription", "unread"):
        return View(title, why, waiting, ICONS["ai_stop"], None,
                    [("tool_login", t("tool_log_in", ai=known.label)), try_now, remind])
    if reason in ("not_installed", "update"):
        return View(title, why, waiting, ICONS["ai_stop"], None, [try_now, remind])
    if reason == "model":
        return View(title, why, waiting, ICONS["ai_stop"], None,
                    [("ai_settings", t("pop_ai_choose_model")), try_now, remind])
    buttons = [("ai_continue", t("pop_ai_continue"))]
    if reason == "limit":
        buttons.append(("tool_change", t("conn_change_account")))
    return View(title, why, i18n.lines(waiting, _back_text(data, today, known.label)), ICONS["ai_stop"], None,
                buttons + [remind])


def _ai_stop_view(data: dict, today: date) -> View:
    """H5: why the AI stopped, what still waits, and when it comes back (Claude's own time, or the next try).
    Its limit or the network: "Continue when it comes back"; the login: "Try again now" (after you logged in).
    R4: the AI that stopped ("ai"; Claude in a message made before R4)."""
    waiting = i18n.facts(t("pop_ai_files", count=data["files"]) if data["files"] else "",
                         t("pop_ai_products", count=data["products"]) if data["products"] else "")
    ai = data.get("ai") or "claude"
    if ai != "claude" and ai in catalog.KNOWN:
        return _other_stop_view(data, today, catalog.KNOWN[ai], waiting)
    return _with_next(_claude_stop_view(data, today, waiting), data)


def _claude_stop_view(data: dict, today: date, waiting: str) -> View:
    reason = data["reason"]
    if reason in ("login", "subscription", "unread"):   # L1: the button that fixes it, then "Try again now" (P14)
        return View(t("pop_ai_stop_title"), t("pop_ai_why_" + reason), waiting, ICONS["ai_stop"], None,
                    [("claude_login", t("conn_log_in")), ("ai_try_now", t("pop_ai_try_now")),
                     ("ai_remind", t("pop_ai_remind"))])
    if reason in ("not_installed", "script"):
        return View(t("pop_ai_stop_title"), t("pop_ai_why_" + reason), waiting, ICONS["ai_stop"], None,
                    [("ai_try_now", t("pop_ai_try_now")), ("ai_remind", t("pop_ai_remind"))])
    if reason == "model":   # R3: another model or effort for the analysis, in Settings (it goes on once changed)
        return View(t("pop_ai_stop_title"), t("pop_ai_why_model"), waiting, ICONS["ai_stop"], None,
                    [("ai_settings", t("pop_ai_choose_model")), ("ai_try_now", t("pop_ai_try_now")),
                     ("ai_remind", t("pop_ai_remind"))])
    back = _back_text(data, today)
    buttons = [("ai_continue", t("pop_ai_continue"))]
    if reason == "limit":   # O26: another Claude account, whose limit is not used up
        buttons.append(("claude_change", t("conn_change_account")))
    return View(t("pop_ai_stop_title"), t("pop_ai_why_" + reason), i18n.lines(waiting, back), ICONS["ai_stop"], None,
                buttons + [("ai_remind", t("pop_ai_remind"))])


def _mark_view(data: dict, item_line: str) -> View:
    """O15: "What was your mark?" with its field, "Not out yet" and "Not graded". A subject without parts first gets
    them: the course's ("Use these") or your own ("Set up the parts"); a grade needs its part. The values about the
    subject's parts are read when the card is made (PopupControl.view())."""
    when = t("pop_mark_day", date=recap.day_label(data["due_date"], "ddd d MMM"))
    not_out = ("not_out", t("pop_mark_not_out"))
    if not data.get("has_parts", True):
        proposal = data.get("proposal", "")
        detail = i18n.lines(when, t("marks_proposal", parts=proposal) if proposal else t("pop_mark_no_parts"))
        first = ("use_parts", t("marks_use_proposal")) if proposal else ("set_parts", t("marks_set_up"))
        return View(t("pop_mark_title"), item_line, detail, ICONS["mark"], data.get("color"), [first, not_out])
    field = {"part_id": data.get("part_id"), "parts": [tuple(part) for part in data.get("parts", [])],
             "levels": list(data.get("levels", []))}
    return View(t("pop_mark_title"), item_line, when, ICONS["mark"], data.get("color"),
                [not_out, ("not_graded", t("marks_not_graded_button"))], field)


def describe(message: Message, today: date) -> View:
    """What a message says, in the interface language of now."""
    data, kind = message.data, message.kind
    later = ("later", t("pop_later"))
    # i18n.facts(): in Arabic the line reads from right to left, its French parts each in their own direction.
    item_line = i18n.facts(data.get("title", ""), data.get("subject", ""))
    if kind == "late":
        return View(t("pop_late_title"), item_line, t("pop_late_detail", when=_when(data["due_date"], today)),
                    ICONS[kind], data.get("color"),
                    [("handed_in", t("pop_handed_in")), ("not_yet", t("pop_not_yet")),
                     ("not_required", t("pop_not_required"))])
    if kind == "due":
        title = _day_title(data["due_date"], today, "pop_due_today", "pop_due_tomorrow", "pop_due_past")
        detail = t("pop_at", time=data["due_time"]) if data.get("due_time") else ""
        return View(title, item_line, detail, ICONS[kind], data.get("color"),
                    [("handed_in", t("pop_handed_in")), ("dates", t("all_dates"))])
    if kind == "exam":
        word = "exam" if data["kind"] == "examen" else "test"
        title = _day_title(data["due_date"], today, f"pop_{word}_today", f"pop_{word}_tomorrow", f"pop_{word}_past")
        detail = t("pop_at", time=data["due_time"]) if data.get("due_time") else ""
        return View(title, item_line, detail, ICONS[kind], data.get("color"), [("revision", t("revision_plan"))])
    if kind == "analyze":
        return View(t("pop_analyze_title", count=data["count"]), "", t("pop_analyze_detail"), ICONS[kind], None,
                    [("analyze", t("pop_analyze")), later])
    if kind == "soon":
        lines = [i18n.facts(item["title"], item["subject"],
                            t("state_in_days", days=(date.fromisoformat(item["due_date"]) - today).days))
                 for item in data["items"]]
        return View(t("pop_soon_title", count=len(lines)), lines[0], "\n".join(lines[1:3]), ICONS[kind],
                    data["items"][0].get("color"), [("dates", t("all_dates")), later])
    if kind == "plan":
        first = data["first"]
        return View(t("pop_plan_title", count=data["count"]), i18n.facts(first["start"], first["subject"]),
                    first["document"], ICONS[kind], first.get("color"),
                    [("start", t("pop_start")), ("day_off", t("day_off"))])
    if kind == "stopped":
        return View(t("pop_stopped_title", days=data["days"]), data["subject"], t("pop_stopped_detail"), ICONS[kind],
                    None, [("continue", t("continue_button")), later])
    if kind == "quiet":
        return View(t("pop_quiet_title", subject=data["subject"], days=data["days"]), "", t("pop_quiet_detail"),
                    ICONS[kind], None, [("continue", t("continue_button")), later])
    if kind == "hard":
        return View(t("pop_hard_title"), data["section"], i18n.facts(data["document"], data["subject"]), ICONS[kind], None,
                    [("open_section", t("open_its_section")), later])
    if kind == "update":
        names = data["what"][:3] + (["…"] if len(data["what"]) > 3 else [])
        return View(t("pop_update_title"), i18n.facts(*names[:1], data["subject"]),
                    t("pop_update_detail", what=", ".join(names)), ICONS[kind], data.get("color"),
                    [("download", t("pop_update_download")), later])
    if kind == "login":
        detail = (t("pop_login_never") if data["reason"] == "never" else
                  t("pop_login_new") if data["reason"] == "new" else t("pop_login_days", days=data["days"]))
        return View(t("pop_login_title"), "", detail, ICONS[kind], None, [("login", t("pop_login")), later])
    if kind == "behind":
        return View(t("behind_title"), "", t("pop_behind_detail", count=data["count"]), ICONS[kind], None,
                    [("week", t("pop_week"))])
    if kind == "ai_stop":
        return _ai_stop_view(data, today)
    if kind == "recap":   # M8: a click opens Today
        line, detail = recap.texts(data)
        return View(t("pop_recap_title"), line, detail, ICONS[kind], None, [("week", t("pop_week"))])
    if kind == "screen":   # K20
        return View(t("pop_screen_title"), "", i18n.lines(t("pop_screen_detail"),
                                                          t("pop_screen_login") if data.get("login") else ""),
                    ICONS[kind], None, [("restart", t("settings_restart")), later])
    if kind == "mark":
        return _mark_view(data, item_line)
    if kind == "marks_old":
        return View(t("pop_marks_old_title"), t("pop_marks_old_line", count=data["count"]), t("pop_marks_old_detail"),
                    ICONS[kind], None, [("marks", t("pop_marks_open")), later])
    return View(t("pop_revision_title", title=data["title"]), data["subject"], t("pop_revision_detail"), ICONS[kind],
                data.get("color"), [("revision", t("revision_plan")), later])
