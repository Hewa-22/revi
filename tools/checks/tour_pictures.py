"""Hidden pictures of V6 (Revi): each page's tour, step by step (the spotlight and its card), and a page's "?" with
"Take the tour again", in one look per run. Made-up data only (the tests' wide_data, in memory); the user's data is
not read, nothing is sent, nothing shows on the screen. Usage, from the project folder:
    .venv/Scripts/python tools/checks/tour_pictures.py <out folder outside the project> [light|dark] [en|fr|ar]
        [page,page,...]"""
import os
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, ".")
from PySide6.QtCore import QEvent, QObject, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from app import db, i18n, popups, progress_store, study_store  # noqa: E402

out = Path(sys.argv[1])
mode = sys.argv[2] if len(sys.argv) > 2 else "light"
language = sys.argv[3] if len(sys.argv) > 3 else "en"
wanted = sys.argv[4].split(",") if len(sys.argv) > 4 else []
app = QApplication(sys.argv)
if language == "ar":
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
from app.ui.theme import theme  # noqa: E402

i18n.set_language(language)
theme.setup(app, mode, language)
from app.ai import connection  # noqa: E402
from app.ui import app_icon, motion, tray  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from tests.test_daily_interface import wide_data  # noqa: E402
from tests.test_tours import openers  # noqa: E402

app.setWindowIcon(app_icon.icon())
motion.set_enabled(False)
tray.TrayIcon.show = lambda self: None
connection.check = lambda program, run=None, **_options: connection.ClaudeState(True, True, True, "pro")   # no claude
out.mkdir(parents=True, exist_ok=True)
prefix = f"{mode}_{language}_tour"


class Hidden(QObject):
    """Every window of the app (the "?" panel, a tooltip) is made hidden before it is shown."""

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Polish and watched.isWidgetType() and watched.isWindow():
            watched.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        return False


hidden = Hidden()
app.installEventFilter(hidden)


def settle() -> None:
    for _ in range(8):
        app.processEvents()


def shoot(widget, name: str) -> None:
    settle()
    widget.grab().save(str(out / f"{prefix}_{name}.png"))


conn = db.connect(":memory:")
lectures = wide_data(conn)["lectures"]
now = datetime.combine(date.today(), datetime.min.time()).replace(hour=9)
popups.save(conn, popups.candidates(conn, now), now)
progress_store.add_time(conn, study_store.sections_of(conn, lectures[0])[0]["id"], 600, "timer")
work = Path(tempfile.mkdtemp(dir=out))
window = MainWindow(conn, work)
window.resize(1463, 866)   # the user's screen at 175 %
window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
window.show()
settle()
print("a tour by itself here:", window.tours.may_start(), "(False: a hidden window never gets one)")
for key, opener in openers(window).items():
    if wanted and key not in wanted:
        continue
    opener()
    settle()
    if not window.tours.replay(key):
        print(key, "no step found")
        continue
    overlay = window.tours.overlay
    names = []
    for number, step in enumerate(overlay.steps, start=1):
        settle()
        card, area = overlay.card.geometry(), overlay.rect()
        shoot(window, f"{key}_{number}_{step.key}")
        names.append(f"{step.key} (card inside: {area.contains(card)})")
        overlay.go_next()
    print(key, "|", ", ".join(names))
# A page's "?": its text and "Take the tour again".
window.show_page("deadlines")
settle()
button = window.pages.currentWidget().findChild(QPushButton, "page_help")
button.click()
panel = next(widget for widget in app.topLevelWidgets() if widget.objectName() == "help_panel" and widget.isVisible())
shoot(panel, "help_panel")
print("the help panel", panel.width(), "x", panel.height())
panel.close()
window.close()
print("pictures in", out)
