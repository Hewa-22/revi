"""P7: the hidden check (hidden_start.py) empties its work folder first, so only a safe folder is taken: a full
path, not the project, not the course folder, not a folder that holds one of them or the user's home, and either
empty or made by an earlier run of the check (it holds the mark)."""
from pathlib import Path

MARK = ".hidden-start-work"


def refused(work: Path, project: Path, etudes: Path, home: Path) -> str:
    """Why this work folder must not be used ("" when it may)."""
    if not work.is_absolute():
        return "give a full path outside the project, for example in the temp folder"
    work = work.resolve()
    for place in (project.resolve(), etudes.resolve()):
        if work == place or place in work.parents or work in place.parents:
            return f"it is, holds or is inside {place}"
    home = home.resolve()
    if work == home or work in home.parents:
        return f"it is or holds the home folder {home}"
    if work.is_file():
        return "it is a file"
    if work.exists() and any(work.iterdir()) and not (work / MARK).exists():
        return "it holds files that no earlier run of the check made"
    return ""
