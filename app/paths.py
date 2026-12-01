"""
Where the app keeps its files. V4 (Revi): run from the project (as now), the settings and the data stay in the project
folder. An installed copy (made by round 4, part 2's installer: Python "frozen" into a program) keeps them in your own
folder of this PC, %LOCALAPPDATA%\\Revi, never beside the program: the program's folder is replaced by each update,
and Windows may not let it be written.
"""
import os
import sys
from pathlib import Path

# The project folder (the folder that contains main.py); for an installed copy, the program's own files.
PROJECT_DIR = Path(__file__).resolve().parent.parent
FROZEN = bool(getattr(sys, "frozen", False))
FOLDER_NAME = "Revi"


def home_of(frozen: bool, environment) -> Path:
    """The folder of config.json and data\\: the project's, or %LOCALAPPDATA%\\Revi for an installed copy (local, not
    roaming: a profile that follows you to other PCs would carry the database and its daily copies along)."""
    if not frozen:
        return PROJECT_DIR
    local = environment.get("LOCALAPPDATA")
    return (Path(local) if local else Path.home() / "AppData" / "Local") / FOLDER_NAME


HOME_DIR = home_of(FROZEN, os.environ)

# Your settings. You may edit this file by hand (close the app first).
CONFIG_PATH = HOME_DIR / "config.json"

# Personal data, ignored by git.
DATA_DIR = HOME_DIR / "data"
DB_PATH = DATA_DIR / "study.db"
LOG_PATH = DATA_DIR / "app.log"
LOCK_PATH = DATA_DIR / "app.lock"

# An empty folder where Claude runs, so it never sees your other files (Stage 4).
CLAUDE_WORK_DIR = DATA_DIR / "claude_cwd"
CODEX_WORK_DIR = DATA_DIR / "codex_cwd"   # R4: the empty folder ChatGPT's tool (Codex CLI) runs in
