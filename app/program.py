"""
V4 (Revi): how the app starts itself and its small programs. Run from the project: Python with main.py (pythonw.exe,
so no black window opens) and `python -m app.read` or `-m app.ocr`. An installed copy (Python frozen into Revi.exe by
PyInstaller: `paths.FROZEN`) is one program: it starts itself, and a small program is Revi.exe with an argument first,
which packaging/revi.py reads before anything else.
"""
import subprocess
import sys
from pathlib import Path

from app.paths import FROZEN, PROJECT_DIR

# No black console window for a program the app starts (the app itself has no console).
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

READ = "--read"   # the text of course files (app/read.py, O16)
OCR = "--ocr"     # Windows OCR of one scan or photo (app/ocr.py)
MODULES = {READ: "app.read", OCR: "app.ocr"}


def frozen() -> bool:
    """True in an installed copy. (The tests replace it.)"""
    return FROZEN


def windowless_python() -> Path:
    """pythonw.exe beside the Python that runs the app (python.exe would open a black window)."""
    found = Path(sys.executable).with_name("pythonw.exe")
    return found if found.exists() else Path(sys.executable)


def start_command(arguments=()) -> tuple[Path, list[str], Path]:
    """(the program, its arguments, its working folder) that start the app: a shortcut's, "Restart now"'s."""
    if frozen():
        program = Path(sys.executable)
        return program, [*arguments], program.parent
    return windowless_python(), [str(PROJECT_DIR / "main.py"), *arguments], PROJECT_DIR


def helper_command(argument: str, *values: str) -> tuple[list[str], Path]:
    """The command of a small program (READ or OCR) and its working folder, with the same Python as the app (also
    pythonw.exe, which has no window) or the installed program."""
    if frozen():
        program = Path(sys.executable)
        return [str(program), argument, *values], program.parent
    return [sys.executable, "-m", MODULES[argument], *values], PROJECT_DIR


def icon_location() -> str:
    """The icon of a shortcut: the installed program's own (it holds revi.ico), else revi.ico in the project."""
    if frozen():
        return f"{sys.executable},0"
    from app.ui.app_icon import ICO_PATH

    return str(ICO_PATH) if ICO_PATH.exists() else ""
