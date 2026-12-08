"""
Prints the study plan of the next days (Stage 12a). It only reads: the database is copied into
memory first, so it works while the app is open and never changes your data or config.json.
C4d: the data are the installed Revi's (`%LOCALAPPDATA%\\Revi`), as tools/checks/hidden_start.py's.

Use (from the project folder):
    .venv\\Scripts\\python -m tools.show_plan                          the next 7 days, from now
    .venv\\Scripts\\python -m tools.show_plan --days 14
    .venv\\Scripts\\python -m tools.show_plan --today 2026-12-01 --now 18:00    a pretend day and time
"""
import argparse
import json
import os
import sys
from datetime import date, datetime, time
from pathlib import Path

from app import db, planner, study_store
from app.paths import home_of

HOME = home_of(True, os.environ)   # C4d: the user's data are the installed Revi's since 2026-12-01
CONFIG_PATH, DB_PATH = HOME / "config.json", HOME / "data" / "study.db"

DAY_KINDS = {"holiday": "public holiday", "study": "study vacation", "rest": "vacation: rest", "off": "day off"}


def read_config(path: Path) -> dict:
    """config.json as it is ({} when it cannot be read). Never written here."""
    try:
        with open(path, encoding="utf-8-sig") as file:
            config = json.load(file)
    except (OSError, ValueError):
        return {}
    return config if isinstance(config, dict) else {}


def day_name(day: date) -> str:
    return f"{day:%a} {day.day} {day:%b}"


def duration(minutes: float) -> str:
    minutes = round(minutes)
    return f"{minutes // 60} h {minutes % 60:02d}" if minutes >= 60 else f"{minutes} min"


def aim_text(work: planner.Work) -> str:
    title = work.aim_title or "keep up"
    return f"{title}, {day_name(work.aim)}"


def block_text(block: planner.Block) -> list[str]:
    """'19:15-20:05  Subject: Document, sections 1-2' and where it aims, one line per document."""
    lines, documents = [], {}
    for work, piece, _ in block.pieces:
        documents.setdefault(id(work), (work, []))[1].append(piece.number)
    for index, (work, numbers) in enumerate(documents.values()):
        first, last = min(numbers), max(numbers)
        where = f"section {first}" if first == last else f"sections {first}-{last}"
        if work.kind == "practice":
            where = f"practise {work.questions} questions"
        elif work.kind == "old_exam":
            where = "old exam"
        start = f"{planner.clock(block.start)}-{planner.clock(block.end)}" if index == 0 else " " * 11
        late = "  LATE" if block.day >= work.aim else ""
        lines.append(f"  {start}  {work.row['subject']}: {study_store.name_of(work.row)}, {where}"
                     f"  (for: {aim_text(work)}){late}")
    return lines


def describe(plan: planner.Plan, today: date, now: time | None) -> list[str]:
    moment = f", now {now:%H:%M}" if now is not None else ""
    lines = [f"Study plan from {today:%A} {today.day} {today:%B %Y}, {len(plan.days)} days{moment}", ""]
    for day in plan.days:
        kind = DAY_KINDS.get(day.kind, "")
        label = f"{kind}: {day.name}" if kind and day.name else kind
        lines.append(day_name(day.day) + (f"  ({label})" if label else ""))
        blocks = [block for block in plan.blocks if block.day == day.day]
        for block in blocks:
            lines += block_text(block)
        if not blocks:
            lines.append("  no block")
    if plan.late:
        lines += ["", "Does not fit before its date:"]
        for work in plan.late:
            lines.append(f"  {work.row['subject']}: {study_store.name_of(work.row)}, {duration(work.minutes)} "
                         f"(for: {aim_text(work)})")
    return lines


def main(argv: list[str] | None = None, config_path: Path = CONFIG_PATH, db_path: Path = DB_PATH) -> int:
    parser = argparse.ArgumentParser(description="Print the study plan of the next days (it changes nothing).")
    parser.add_argument("--days", type=int, default=7, help="how many days to show (default 7)")
    parser.add_argument("--today", type=date.fromisoformat, help="a pretend day, YYYY-MM-DD")
    parser.add_argument("--now", type=time.fromisoformat, help="a pretend time, HH:MM")
    args = parser.parse_args(argv)
    if not Path(db_path).exists():
        print(f"No database at {db_path}.")
        return 1
    current = datetime.now()
    today = args.today or current.date()
    now = args.now if args.now is not None else (None if args.today else current.time().replace(second=0, microsecond=0))
    conn = db.open_copy(db_path)
    try:
        plan = planner.make_plan(conn, read_config(config_path), today, now, max(1, args.days))
        print("\n".join(describe(plan, today, now)))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
