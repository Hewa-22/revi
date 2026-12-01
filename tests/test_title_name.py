"""Checks for R13 (round 2): in Arabic, Qt 6.12 drew a window's name in the title strip at its right end, under the 3
buttons (it follows the application's direction). There the app writes the name itself where Qt writes it in English,
Qt's own name is a space, and Windows keeps the real one. The tests' offscreen platform: no real title strip."""
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout

from app import i18n
from app.ui import widgets
from app.ui.theme import theme
from app.ui.widgets import BLANK_TITLE, integrate_title_bar, strip_buttons
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the windows are deleted after each test)

NAME = "مساعد الدراسة"


@pytest.fixture
def arabic(qapp, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "ar")
    qapp.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    yield
    qapp.setLayoutDirection(Qt.LayoutDirection.LeftToRight)


def make_dialog(title: str, width: int = 600) -> QDialog:
    """A dialog with the integrated title bar, shown with nothing on the screen (its size and its events as when
    shown)."""
    dialog = QDialog()
    MADE.append(dialog)
    QVBoxLayout(dialog).addWidget(QLabel("…"))
    dialog.setWindowTitle(title)
    integrate_title_bar(dialog)
    dialog.resize(width, 300)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    dialog.show()
    return dialog


def name_of(dialog: QDialog) -> QLabel:
    return dialog.findChild(QLabel, "title_strip_name")


def test_in_arabic_the_app_writes_the_name_where_qt_writes_it_in_english(arabic, monkeypatch):
    given = []
    monkeypatch.setattr(widgets, "native_title", lambda window, title: given.append(title))
    dialog = make_dialog(NAME)
    label = name_of(dialog)
    assert dialog.windowTitle() == BLANK_TITLE and dialog.accessibleName() == NAME   # Qt draws a space
    assert label.text() == NAME and label.isVisibleTo(dialog)
    scale = dialog.devicePixelRatioF()
    assert label.x() == round((12 + 28 * scale) / scale)                             # after the icon, as in English
    assert label.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert given and given[-1] == NAME           # the window exists: Windows gets the real name (taskbar, Alt+Tab)
    # A new name later: the same.
    dialog.setWindowTitle("الإعدادات")
    assert dialog.windowTitle() == BLANK_TITLE and label.text() == "الإعدادات" and given[-1] == "الإعدادات"


def test_the_name_has_qt_s_font(arabic, qapp):
    theme.Theme("light").apply(qapp)
    try:
        label = name_of(make_dialog(NAME))
        label.ensurePolished()
        assert label.font().family() == "Segoe UI" and label.font().weight() == QFont.Weight.Thin
        assert label.font().pointSizeF() == 9
    finally:
        qapp.setStyleSheet("")


def test_a_long_name_is_shortened_before_the_buttons(arabic):
    # A file's name in the reader's title (Latin letters: the tests' offscreen platform has no Arabic font to measure).
    dialog = make_dialog("Support de cours - Introduction à la téléinformatique (semaines 1 à 12).pdf", width=220)
    label = name_of(dialog)
    _strip, button = widgets.strip_sizes(dialog)
    buttons_start = dialog.width() - round(strip_buttons(dialog.windowFlags()) * button / dialog.devicePixelRatioF())
    assert label.text().endswith("…") and label.geometry().right() < buttons_start


def test_qt_s_buttons_are_counted_as_qt_draws_them():
    # A window that does not choose its buttons (the app's dialogs too) gets all three.
    assert strip_buttons(Qt.WindowType.Dialog | Qt.WindowType.WindowCloseButtonHint) == 3
    custom = Qt.WindowType.Window | Qt.WindowType.CustomizeWindowHint
    assert strip_buttons(custom) == 0 and strip_buttons(custom | Qt.WindowType.WindowCloseButtonHint) == 1
    assert strip_buttons(custom | Qt.WindowType.WindowMinMaxButtonsHint) == 2


def test_in_english_nothing_changes(qapp):
    dialog = make_dialog("Study Assistant")
    assert dialog.windowTitle() == "Study Assistant" and name_of(dialog) is None
