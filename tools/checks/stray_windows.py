"""R9 (round 1): the windows that are not windows. A part of a page made visible before it has a parent is a window of
its own for a moment (the app's icon and its title bar's buttons, over the screen). This check starts the main window
hidden on an in-memory copy of the user's database (the installed Revi's, read only: C4d), opens the AI page a few
times, every page of the sidebar, a few lectures and every subject, and lists every window shown other than the main
window, with the lines of the app that showed it. Nothing reaches the screen: each such window is made
WA_DontShowOnScreen at its Polish and at its Show, before Qt shows it. Nothing is sent to the AI; config.json is a
fresh one in the out folder. Usage, from the project folder:
    .venv/Scripts/python tools/checks/stray_windows.py <out folder outside the project>"""
import os
import sys
import tempfile
import traceback
from pathlib import Path

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, ".")
from PySide6.QtCore import QEvent, QObject, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMainWindow  # noqa: E402

app = QApplication(sys.argv)
seen: list[str] = []
phase = "start"


class Catch(QObject):
    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if (kind in (QEvent.Type.Polish, QEvent.Type.Show) and watched.isWidgetType() and watched.isWindow()
                and not isinstance(watched, QMainWindow)):
            watched.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            if kind == QEvent.Type.Show:
                lines = "".join(line for line in traceback.format_stack()[:-1] if "study-app" in line)
                seen.append(f"{phase}: {watched.metaObject().className()} {watched.objectName()!r} "
                            f"{watched.width()}x{watched.height()}\n{lines}")
        return False


catcher = Catch()
app.installEventFilter(catcher)
from app import db, i18n  # noqa: E402
from app.config import load_config  # noqa: E402
from app.paths import home_of  # noqa: E402

i18n.set_language("en")
from app.ui.theme import theme  # noqa: E402

theme.setup(app, "light", "en")
from app.ai import connection  # noqa: E402
from app.ui import main_window, motion, tray  # noqa: E402

motion.set_enabled(True)
tray.TrayIcon.show = lambda self: None
connection.check = lambda program, run=None, **_options: connection.ClaudeState(True, True, True, "pro")
out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
conn = db.open_copy(home_of(True, os.environ) / "data" / "study.db")   # C4d: the installed Revi's, read only
work = Path(tempfile.mkdtemp(dir=out))
(work / "Etudes").mkdir()
window = main_window.MainWindow(conn, work / "Etudes", config=load_config(work / "config.json"),
                                config_path=work / "config.json")
for name in ("extract", "extract_images"):
    setattr(window.analysis.provider, name, lambda *_args, **_options: (_ for _ in ()).throw(RuntimeError("no AI")))
window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
window.resize(1463, 866)
window.show()


def settle() -> None:
    for _ in range(10):
        app.processEvents()


settle()
for attempt in range(3):
    phase = "practice"
    window.show_page(main_window.PAGE_PRACTICE)
    settle()
    phase = f"the AI page, opening {attempt + 1}"
    window.show_page(main_window.PAGE_AI)
    settle()
for key in main_window.PAGES:
    if key not in (main_window.PAGE_SUBJECT, main_window.PAGE_LECTURE, main_window.PAGE_EXAM, main_window.PAGE_MOCK):
        phase = f"page {key}"
        window.show_page(key)
        settle()
for (file_id,) in conn.execute("SELECT id FROM files WHERE document_type = 'cours' AND deleted_at IS NULL"
                               " ORDER BY id LIMIT 3").fetchall():
    phase = f"lecture {file_id}"
    window.show_lecture(file_id)
    settle()
for (name,) in conn.execute("SELECT name FROM subjects WHERE active = 1 AND deleted_at IS NULL").fetchall():
    phase = f"subject {name}"
    window.show_subject(name)
    settle()
print("\n".join(seen) or "no other window was shown")
window.close()
