"""
M8 (the eighth round): the week's recap, one message of the Inbox with a quiet card, at the day and time of the
Settings (Sunday 18:00 by default): the study time of the 7 days before it, per subject; the sections studied and
the questions practised; what is late; the dates of the next 7 days. Its numbers are kept in the message (a recap
read later says what that week was). No window here: app/popups.py makes the message and its texts.
"""
import sqlite3
from datetime import date, datetime, time, timedelta

from PySide6.QtCore import QDate, QLocale

from app import dates_store, i18n
from app.i18n import t

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
OFF = "off"
LATE = timedelta(hours=48)   # a recap the app could not show at its time (the PC was off) still comes this long after
NAMED = 3                    # the subjects, late works and next dates the card names (the rest are counted)
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def moment(now: datetime, day: str, clock: str) -> datetime | None:
    """The last recap moment at or before `now` (None: the recap is off)."""
    if day not in DAYS:
        return None
    when = datetime.combine(now.date() - timedelta(days=(now.weekday() - DAYS.index(day)) % 7),
                            time.fromisoformat(clock))
    return when if when <= now else when - timedelta(days=7)


def next_week(when: datetime) -> date:
    """The first day of the week to come: the next day for an evening recap, the same day for a morning one."""
    return when.date() + timedelta(days=1 if when.hour >= 12 else 0)


def make(conn: sqlite3.Connection, when: datetime) -> dict:
    """The recap's numbers: P39, from the recap before it to this one (Sunday evening's study was in none when a
    week ran from Monday), and the week to come's dates."""
    start = next_week(when)
    since, until = (when - timedelta(days=7)).isoformat(timespec="seconds"), when.isoformat(timespec="seconds")
    subjects = [[row["name"], row["color"], round(row["seconds"] / 60)] for row in conn.execute(
        "SELECT subjects.name, COALESCE(subjects.color, 0) AS color, SUM(study_log.seconds) AS seconds"
        " FROM study_log JOIN sections ON sections.id = study_log.section_id"
        " JOIN files ON files.id = sections.file_id JOIN subjects ON subjects.id = files.subject_id"
        " WHERE study_log.logged_at >= ? AND study_log.logged_at < ?"
        " GROUP BY subjects.id ORDER BY seconds DESC, subjects.name", (since, until))]
    # Sections ticked as studied before the app (F3) are not this week's work.
    sections = conn.execute(
        "SELECT COUNT(*) FROM sections JOIN files ON files.id = sections.file_id"
        " WHERE sections.status = 'ok' AND sections.studied_at >= ? AND sections.studied_at < ?"
        " AND (files.studied_before IS NULL OR sections.studied_at != files.studied_before)", (since, until)
    ).fetchone()[0]
    answers, knew = conn.execute("SELECT COUNT(*), COALESCE(SUM(result = 'knew'), 0) FROM reviews"
                                 " WHERE answered_at >= ? AND answered_at < ?", (since, until)).fetchone()
    items = dates_store.deadline_items(conn)
    late = [[item.title, item.subject, item.due_date] for item in items
            if dates_store.status(item, when.date())[0] == "late"
            and dates_store.status(item, when.date())[1] <= dates_store.RECENT_DAYS]
    last = (start + timedelta(days=6)).isoformat()
    coming = [[item.title, item.subject, item.due_date, item.due_time, item.kind] for item in items
              if not item.done and start.isoformat() <= item.due_date <= last]
    return {"since": since[:10], "until": (start - timedelta(days=1)).isoformat(), "subjects": subjects,
            "minutes": sum(minutes for _name, _color, minutes in subjects), "sections": sections,
            "answers": answers, "knew": knew, "late": late, "next": coming}


def day_label(iso_day: str, pattern: str = "ddd d") -> str:
    """'Mon 23' in the interface language, digits 0-9 (O15: "ddd d MMM", 'Fri 6 Nov')."""
    day = date.fromisoformat(iso_day)
    text = QLocale(i18n.LANGUAGE).toString(QDate(day.year, day.month, day.day), pattern).translate(_DIGITS)
    return text[:1].upper() + text[1:]


def texts(data: dict) -> tuple[str, str]:
    """The card's line (the week in numbers) and its detail (by subject, what is late, the next dates)."""
    line = i18n.facts(t("pop_recap_studied", time=i18n.duration(data["minutes"])) if data["minutes"]
                      else t("pop_recap_no_study"),
                      t("pop_recap_sections", count=data["sections"]) if data["sections"] else "",
                      t("pop_recap_answers", count=data["answers"], knew=data["knew"]) if data["answers"] else "")
    subjects = [t("pop_recap_subject", subject=name, time=i18n.duration(minutes))
                for name, _color, minutes in data["subjects"][:NAMED] if minutes]
    late = [title for title, _subject, _due in data["late"]]
    coming = [f"{day_label(due)} {title}" for title, _subject, due, _time, _kind in data["next"]]
    more = lambda names: names[:NAMED] + (["…"] if len(names) > NAMED else [])  # noqa: E731
    detail = i18n.lines(
        i18n.facts(*subjects),
        t("pop_recap_late", count=len(late), titles=i18n.facts(*more(late))) if late else "",
        t("pop_recap_next", dates=i18n.facts(*more(coming))) if coming else t("pop_recap_next_none"))
    return line, detail
