"""
A copy of your data once a day (Stage 16): study.db and config.json are copied into data\\backups; the copies of
the last 7 days stay. The first start of a day makes it before the database is opened, so it also keeps the state
from before a new database step; P2: an app that keeps running makes it with the first search for files of a new day.
M7 (2026-11-21): the same copies also in a second folder you choose (OneDrive, a USB stick), whenever it can be
reached; the last 7 days there too. Your course files (Etudes) are never copied.
P1: config.json is copied without the Cyberlearn calendar's address, which holds a key.
41d: the copy of a damaged database is kept apart ("damaged-study-<day>.db"): it never pushes a good copy out.
"""
import json
import logging
import shutil
import sqlite3
from datetime import date, datetime
from pathlib import Path

logger = logging.getLogger(__name__)

KEEP = 7
DAMAGED = "damaged-"


def daily_backup(db_path: Path, config_path: Path, folder: Path, today: date) -> Path | None:
    """Copy the database (and config.json) once a day; returns the new copy, or None when today's
    copy exists already (or there is no database yet)."""
    if not db_path.exists():
        return None
    target = folder / f"study-{today.isoformat()}.db"
    if target.exists():
        return None
    folder.mkdir(parents=True, exist_ok=True)
    # P2: first a ".part" file, renamed when it is whole: a copy that fails halfway leaves no copy of the day.
    part = target.with_name(target.name + ".part")
    part.unlink(missing_ok=True)
    # SQLite's own backup: a correct copy even while the app has the file open. Not read-only: after a crash SQLite
    # must first undo the unfinished change it left (its "journal"), which a read-only connection cannot do (P2).
    source = sqlite3.connect(db_path)
    try:
        copy = sqlite3.connect(part)
        try:
            source.backup(copy)
            whole = _whole(copy)
        finally:
            copy.close()
        if not whole:
            # 41d: under another name, it is never one of the 7 days' copies nor the newest one (the second
            # folder takes only good copies); a later start of the same day replaces it.
            target = folder / f"{DAMAGED}{target.name}"
        part.replace(target)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    finally:
        source.close()
    if config_path.exists():
        copy_settings(config_path, folder / f"config-{today.isoformat()}.json")
    if not whole:
        for old in sorted(folder.glob(f"{DAMAGED}study-*.db"))[:-KEEP]:
            old.unlink()
        logger.warning("The database failed SQLite's check: its copy is kept apart as %s", target.name)
        return target
    _keep_last(folder, KEEP)
    logger.info("Backup made: %s", target.name)
    return target


def _whole(conn: sqlite3.Connection) -> bool:
    try:
        return conn.execute("PRAGMA quick_check").fetchall() == [("ok",)]
    except sqlite3.DatabaseError:   # too damaged to be checked
        return False


def copy_settings(source: Path, target: Path) -> bool:
    """P1: config.json without the Cyberlearn calendar's address (it holds a key). A file that cannot be read is not
    copied: the key could be in it in a form that cannot be found."""
    try:
        settings = json.loads(source.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:   # ValueError: not JSON, or not UTF-8 text
        logger.warning("%s was not copied: %s", source.name, error)
        return False
    if not isinstance(settings, dict):
        logger.warning("%s was not copied: it is not a group of settings", source.name)
        return False
    group = settings.get("cyberlearn")
    if isinstance(group, dict) and group.get("calendar_url"):
        group["calendar_url"] = ""
    part = target.with_name(target.name + ".part")
    part.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    part.replace(target)
    return True


def _keep_last(folder: Path, keep: int) -> None:
    """The copies of the last `keep` days stay, with their settings; 41d: the newest copy of the settings always
    stays (config.json may have been unreadable for days), until a newer one is made."""
    copies = sorted(folder.glob("study-*.db"))
    if len(copies) <= keep:
        return
    for old in copies[:-keep]:
        old.unlink()
    oldest = copies[-keep].name.replace("study-", "config-").replace(".db", ".json")
    newest = newest_settings(folder)
    for settings in folder.glob("config-*.json"):
        if settings.name < oldest and (newest is None or settings != newest[0]):
            settings.unlink()


def second_copy(backups: Path, folder: Path) -> str:
    """M7: the newest daily copy also in the folder you chose. "done", "had" (it is there already), "missing" (the
    folder cannot be reached now: a USB stick that is out), "none" (no daily copy yet) or "failed"."""
    if not folder.is_dir():
        return "missing"
    copies = sorted(backups.glob("study-*.db"))
    if not copies:
        return "none"
    source = copies[-1]
    target = folder / source.name
    if target.exists():
        return "had"
    try:
        part = target.with_name(target.name + ".part")   # a stick pulled out halfway leaves no broken copy
        shutil.copy2(source, part)
        part.replace(target)
        settings = source.with_name(source.name.replace("study-", "config-").replace(".db", ".json"))
        if settings.exists():
            # P1: also a copy made before the key was left out loses it here.
            copy_settings(settings, folder / settings.name)
        _keep_last(folder, KEEP)
    except OSError as error:
        logger.warning("The second backup copy failed: %s", error)
        return "failed"
    logger.info("Second backup copy made: %s", target.name)
    return "done"


def last_copy(folder: Path) -> date | None:
    """M7: the day of the newest copy in that folder (None: none yet)."""
    copies = sorted(folder.glob("study-*.db")) if folder.is_dir() else []
    try:
        return date.fromisoformat(copies[-1].stem.removeprefix("study-")) if copies else None
    except ValueError:
        return None


def newest_settings(folder: Path) -> tuple[Path, date] | None:
    """P4: the newest daily copy of config.json and its day (None: none)."""
    found = []
    for path in folder.glob("config-*.json") if folder.is_dir() else []:
        try:
            found.append((date.fromisoformat(path.stem.removeprefix("config-")), path))
        except ValueError:
            continue
    if not found:
        return None
    day, path = max(found)
    return path, day


def restore_settings(copy: Path, config_path: Path, now: datetime) -> Path:
    """P4: "Use the copy of <day>": the unreadable config.json is kept beside it under a new name (never deleted),
    then the copy takes its place. Returns where the unreadable file went."""
    kept = config_path.with_name(f"config.broken-{now:%Y%m%d-%H%M%S}.json")
    config_path.replace(kept)
    shutil.copyfile(copy, config_path)
    logger.info("config.json was unreadable: kept as %s, the copy %s used instead", kept.name, copy.name)
    return kept
