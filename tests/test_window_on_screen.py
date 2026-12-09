"""The window's top strip (its 3 buttons) stays on the screen (2026-11-19: it was found above the screen's
top, and could no longer be moved, minimized or closed)."""
from PySide6.QtWidgets import QApplication

from app import db
from app.ui.main_window import MainWindow
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)


def reachable(window, area) -> bool:
    """Its top on the screen, and its right end (where Windows draws the 3 buttons) too."""
    frame = window.frameGeometry()
    return frame.top() >= area.top() and frame.left() + frame.width() <= area.left() + area.width()


def test_the_window_comes_back_on_the_screen(qapp, tmp_path):
    window = MainWindow(db.connect(":memory:"), tmp_path)
    MADE.append(window)
    window.show()
    area = window.screen().availableGeometry()
    window.move(area.left() + 40, area.top() - 150)          # its top above the screen
    QApplication.processEvents()
    assert not reachable(window, area)
    window.keep_on_screen()
    assert reachable(window, area)
    window.resize(area.width() + 400, area.height() + 400)   # bigger than the screen: smaller first
    window.keep_on_screen()
    assert reachable(window, area) and window.frameGeometry().height() <= area.height()
    window.close()
