"""
Start with Windows, and the Start menu (Stage 16): a shortcut that starts the app with pythonw.exe,
so no black window opens (V4: an installed copy's own Revi.exe; app/program.py). The shortcut in Windows' Startup
folder adds "--autostart": the app then stays in the tray. The shortcuts are made by Windows' own shortcut maker
(WScript.Shell, through PowerShell): nothing to install. Both are off until you switch them on in Settings (an
installed copy's Start menu shortcut is the installer's).
"""
import logging
import os
import subprocess
from pathlib import Path

from app import program

logger = logging.getLogger(__name__)

NAME = "Revi.lnk"
# V1 (Revi): the shortcuts' names of before. Left behind, an old one would start the app twice: a start makes it again
# as Revi's (rename_old), and until then it counts as on.
OLD_NAMES = ("Study Assistant.lnk",)
AUTOSTART = "--autostart"
# The values travel as environment variables: a path with spaces or quotes cannot break the command.
SCRIPT = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:SA_LINK); "
          "$s.TargetPath = $env:SA_TARGET; $s.Arguments = $env:SA_ARGUMENTS; "
          "$s.WorkingDirectory = $env:SA_FOLDER; if ($env:SA_ICON) { $s.IconLocation = $env:SA_ICON }; $s.Save()")


def _programs() -> Path:
    return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Microsoft" / "Windows" / \
        "Start Menu" / "Programs"


def startup_folder() -> Path:
    return _programs() / "Startup"


def start_menu_folder() -> Path:
    return _programs()


def is_on(folder: Path) -> bool:
    return any((folder / name).exists() for name in (NAME, *OLD_NAMES))


def switch(folder: Path, on: bool, autostart: bool) -> None:
    """Make or remove the shortcut in this folder. A failure raises an error (OSError or
    subprocess's), which the Settings page shows."""
    link = folder / NAME
    if not on:
        for name in (NAME, *OLD_NAMES):
            (folder / name).unlink(missing_ok=True)
        return
    folder.mkdir(parents=True, exist_ok=True)
    target, values, working = program.start_command((AUTOSTART,) if autostart else ())
    icon = program.icon_location() if program.frozen() else str(icon_file() or "")
    environment = {**os.environ, "SA_LINK": str(link), "SA_TARGET": str(target), "SA_ARGUMENTS": command_line(values),
                   "SA_FOLDER": str(working), "SA_ICON": icon}
    run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", SCRIPT], environment)
    for name in OLD_NAMES:
        (folder / name).unlink(missing_ok=True)
    logger.info("Shortcut made: %s", link)


def rename_old() -> None:
    """V1: a shortcut of an old name (Start with Windows, the Start menu) is made again as Revi's, then the old one
    leaves. A failure keeps the old one, which still starts the app, until the next start tries again."""
    for folder, autostart in ((startup_folder(), True), (start_menu_folder(), False)):
        if not any((folder / name).exists() for name in OLD_NAMES):
            continue
        try:
            switch(folder, True, autostart)
        except Exception:
            logger.exception("The old shortcut in %s could not be made again as Revi's", folder)


def run(command: list[str], environment: dict) -> None:
    """Run PowerShell without a window. (The tests replace this function.)"""
    subprocess.run(command, env=environment, check=True, timeout=60, capture_output=True,
                   creationflags=program.NO_WINDOW)


def command_line(values: list[str]) -> str:
    """A shortcut's arguments: a path in quotes (it may hold spaces), an option ("--autostart") as it is."""
    return " ".join(value if value.startswith("--") else f'"{value}"' for value in values)


def icon_file() -> Path | None:
    """V2: the app's icon for the shortcut, the project's revi.ico (every size: Windows picks the one it shows)."""
    from app.ui.app_icon import ICO_PATH
    return ICO_PATH if ICO_PATH.exists() else None
