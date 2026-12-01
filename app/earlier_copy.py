"""
V4 (Revi, the user's answer of 2026-11-30): an installed copy's first start offers the data of the copy that ran from
the project folder, before the welcome. The installer notes that copy's folder (NOTE, in the installed copy's own
folder), read from its Start menu or Startup shortcut before the installer's shortcuts took their place
(packaging/revi.iss). Brought: config.json, the database and its daily copies are copied into the installed copy's
folder; the project folder keeps its own as they are. The study folder is not moved (config.json names it). No window
here: main.py asks.
"""
import logging
import os
import shutil
import sqlite3
from pathlib import Path
from urllib.parse import quote

from PySide6.QtCore import QLockFile

logger = logging.getLogger(__name__)

NOTE = "earlier copy.txt"


def found(home: Path) -> Path | None:
    """The folder the installer noted, while it still holds that copy's settings and database."""
    try:
        raw = (home / NOTE).read_bytes()
    except OSError:
        return None
    for encoding in ("utf-8-sig", "mbcs"):
        try:
            text = raw.decode(encoding).strip()
            break
        except (UnicodeDecodeError, LookupError):
            continue
    else:
        return None
    if not text:
        return None
    folder = Path(text)
    if not ((folder / "config.json").is_file() and (folder / "data" / "study.db").is_file()):
        return None
    return None if folder.resolve() == home.resolve() else folder


def forget(home: Path) -> None:
    """The note is answered: the question never comes again."""
    (home / NOTE).unlink(missing_ok=True)


def running(folder: Path) -> bool:
    """That copy runs now: it holds its lock (a lock left by a crash is not one)."""
    path = folder / "data" / "app.lock"
    if not path.exists():
        return False
    lock = QLockFile(str(path))
    lock.setStaleLockTime(0)
    if lock.tryLock(0):
        lock.unlock()
        return False
    return True


def bring(folder: Path, home: Path) -> None:
    """Copy that copy's settings, database and daily copies into this one's folder; nothing of it changes. The database
    goes through SQLite's own backup, read-only; config.json comes last, as it makes the next start a normal one."""
    data = home / "data"
    data.mkdir(parents=True, exist_ok=True)
    part = data / "study.db.part"
    part.unlink(missing_ok=True)
    source = sqlite3.connect(f"file:{quote((folder / 'data' / 'study.db').as_posix(), safe='/:')}?mode=ro", uri=True)
    try:
        target = sqlite3.connect(part)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()
    os.replace(part, data / "study.db")
    backups = folder / "data" / "backups"
    if backups.is_dir():
        shutil.copytree(backups, data / "backups", dirs_exist_ok=True)
    shutil.copy2(folder / "config.json", home / "config.json")
    logger.info("The earlier copy's settings, database and daily copies were brought into this copy")
