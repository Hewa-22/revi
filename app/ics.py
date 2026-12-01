"""
M6 (the eighth round): the dates still to come as one calendar file (.ics, RFC 5545), to import into Google Calendar
or a phone's calendar. Made on this PC: no account, no internet. A date keeps its UID from one export to the next,
so a calendar that knows it updates it instead of adding it twice. No window here (app/ui/deadlines_page.py).
"""
import hashlib
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from app import dates_store
from app.analysis import FRENCH_TERMS

HOUR = timedelta(hours=1)   # a date with a time lasts an hour in the calendar (a hand-in: a moment)
MOMENTS = {"rendu"}
LINE_OCTETS = 75


def coming(items: list, today: date) -> list:
    """The dates to put in the file: today or later, not ticked done."""
    return [item for item in items if item.due_date and item.due_date >= today.isoformat() and not item.done]


def calendar(items: list, now: datetime, name: str = "Revi") -> str:
    """The calendar file's text: one event per date (times in UTC, from this PC's time zone)."""
    stamp = _utc(now)
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Revi//Dates//EN", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", f"X-WR-CALNAME:{_escape(name)}"]
    for item in items:
        day = date.fromisoformat(item.due_date)
        lines += ["BEGIN:VEVENT", f"UID:{uid(item)}", f"DTSTAMP:{stamp}"]
        if item.due_time:
            start = datetime.combine(day, time.fromisoformat(item.due_time))
            lines.append(f"DTSTART:{_utc(start)}")
            if item.kind not in MOMENTS:
                lines.append(f"DTEND:{_utc(start + HOUR)}")
        else:
            lines += [f"DTSTART;VALUE=DATE:{day:%Y%m%d}", f"DTEND;VALUE=DATE:{day + timedelta(days=1):%Y%m%d}"]
        lines.append(f"SUMMARY:{_escape(f'{item.title} · {item.subject}')}")
        details = [FRENCH_TERMS.get(item.kind, item.kind), item.subject]
        if item.translated:
            details.append(item.translated)
        lines.append(f"DESCRIPTION:{_escape(' · '.join(details))}")
        lines.append(f"CATEGORIES:{_escape(item.subject)}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "".join(_fold(line) + "\r\n" for line in lines)


def write(path: Path, text: str) -> None:
    """Written as ".part" first, then renamed: never half a file."""
    temporary = path.with_name(path.name + ".part")
    temporary.write_bytes(text.encode("utf-8"))
    temporary.replace(path)


def uid(item) -> str:
    """The same date keeps it: made of its key (P18: its subject, day, kind and work, also when a new file or the
    Cyberlearn calendar gives it again; yours: your row)."""
    digest = hashlib.sha1(f"{item.subject_id}:{item.key}".encode("utf-8")).hexdigest()[:16]
    # The app's old name stays here (V1): a calendar that imported the file before knows each date by it, once.
    return f"{digest}@study-assistant"


def _utc(moment: datetime) -> str:
    # A time without a zone is this PC's local time (Windows knows when summer time starts).
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n"))


def _fold(line: str) -> str:
    """Lines of at most 75 bytes; the next ones start with a space. Never inside a letter's bytes."""
    parts, current, size = [], "", 0
    for character in line:
        length = len(character.encode("utf-8"))
        if size + length > (LINE_OCTETS if not parts else LINE_OCTETS - 1):
            parts.append(current)
            current, size = "", 0
        current += character
        size += length
    parts.append(current)
    return "\r\n ".join(parts)


def export(conn, path: Path, today: date, now: datetime, subject_id: int | None = None) -> int:
    """Write the dates still to come (of one subject, or of all) into `path`. Returns how many."""
    items = coming(dates_store.deadline_items(conn, subject_id), today)
    write(path, calendar(items, now))
    return len(items)
