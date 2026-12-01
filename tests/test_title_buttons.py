"""Checks for round 1 of fixes (2026-11-30): R11, "Maximize" did nothing while the window's top was at the screen's top.
Qt 6.12 acted on its title bar's buttons inside every hit test that came while the left button was down; the app now
takes the 3 buttons' clicks itself and acts once, on the release over the same button. Pretend Windows messages (the
tests' offscreen platform has no real ones): no real window, mouse or screen."""
import ctypes
from ctypes import wintypes

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

from app.ui import title_buttons
from app.ui.title_buttons import HTCLOSE, HTMAXBUTTON, HTMINBUTTON, Strip, TitleButtons, button_at
from app.ui.widgets import integrate_title_bar
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the windows are deleted after each test)

# A window 1000 x 600 pixels at the screen's top left, as Windows measures one at 175 % (Qt's strip of 52 pixels, its
# resize band of 12, its buttons of 78): the close button from x 922, Maximize from 844, Minimize from 766.
STRIP = Strip(0, 0, 999, 599, 12, 52, 78)
WINDOW = 7
KIND = QByteArray(b"windows_generic_MSG")


def test_qt_s_buttons_are_where_qt_draws_them():
    plain = Qt.WindowType.Window
    assert button_at(STRIP, 960, 25, plain) == HTCLOSE
    assert button_at(STRIP, 900, 25, plain) == HTMAXBUTTON
    assert button_at(STRIP, 800, 25, plain) == HTMINBUTTON
    assert button_at(STRIP, 700, 25, plain) is None    # the rest of the strip: Qt's (the window moves)
    assert button_at(STRIP, 960, 5, plain) is None     # the top edge: Windows' resize, above a button (Qt's rule)
    assert button_at(STRIP, 995, 25, plain) is None    # the right edge
    assert button_at(STRIP, 960, 60, plain) is None    # under the strip
    zoomed = Strip(0, 0, 999, 599, 0, 52, 78, zoomed=True)
    assert button_at(zoomed, 960, 2, plain) == HTCLOSE and button_at(zoomed, 998, 25, plain) == HTCLOSE
    # A window that chooses its buttons has only those, in Qt's order from the right end.
    custom = Qt.WindowType.Window | Qt.WindowType.CustomizeWindowHint
    assert button_at(STRIP, 960, 25, custom | Qt.WindowType.WindowCloseButtonHint) == HTCLOSE
    assert button_at(STRIP, 900, 25, custom | Qt.WindowType.WindowCloseButtonHint) is None
    assert button_at(STRIP, 900, 25, custom | Qt.WindowType.WindowCloseButtonHint
                     | Qt.WindowType.WindowMinimizeButtonHint) == HTMINBUTTON
    assert button_at(STRIP, 960, 25, custom) is None   # no title bar's buttons at all


def message(kind: int, x: int = 0, y: int = 0, wparam: int = 0, window: int = WINDOW):
    msg = wintypes.MSG()
    msg.hWnd, msg.message, msg.wParam, msg.lParam = window, kind, wparam, (y & 0xFFFF) << 16 | (x & 0xFFFF)
    return msg, ctypes.addressof(msg)


def pretend_windows(strip: Strip = STRIP) -> tuple[TitleButtons, QWidget, list, list]:
    """The filter with a window of the app (the integrated title bar), a pretend mouse button and screen; what it
    does is noted, not done."""
    window = QWidget()
    MADE.append(window)
    QVBoxLayout(window)
    integrate_title_bar(window)
    window.winId()   # its window handle exists, as on the screen
    buttons = TitleButtons()
    down, done = [False], []
    buttons.window_of = lambda handle: window if handle == WINDOW else None
    buttons.strip_of = lambda _handle: strip
    buttons.primary_down = lambda: down[0]
    buttons.to_screen = lambda _handle, x, y: (x + 100, y)   # the window's own pixels -> the screen's
    buttons.later = lambda action: done.append(action.__name__)
    return buttons, window, down, done


def send(buttons: TitleButtons, kind: int, x: int = 0, y: int = 0, wparam: int = 0, window: int = WINDOW) -> tuple:
    _msg, address = message(kind, x, y, wparam, window)
    return buttons.nativeEventFilter(KIND, address)


def test_maximize_happens_once_on_the_release_however_many_hit_tests_come(qapp):
    buttons, _window, down, done = pretend_windows()
    hit, press, release = title_buttons.WM_NCHITTEST, title_buttons.WM_NCLBUTTONDOWN, title_buttons.WM_LBUTTONUP
    assert send(buttons, hit, 900, 25) == (False, 0)                   # hovering: Qt paints its button
    down[0] = True
    assert send(buttons, hit, 900, 25) == (True, HTMAXBUTTON)         # pressed: answered here, Qt does nothing
    assert send(buttons, hit, 700, 25) == (False, 0) and send(buttons, hit, 900, 5) == (False, 0)   # Qt's own
    assert send(buttons, press, 900, 25, HTMAXBUTTON) == (True, 0)    # kept, never Windows' own
    for _ in range(3):                                                # the window changed under a still mouse
        assert send(buttons, hit, 900, 25) == (True, HTMAXBUTTON)
    assert done == []
    down[0] = False
    assert send(buttons, release, 800, 25) == (True, 0)               # the window's pixels: 900 on the screen
    assert done == ["showMaximized"]
    assert send(buttons, release, 800, 25) == (False, 0) and done == ["showMaximized"]   # once


def test_maximized_it_restores_and_the_other_buttons_do_what_qt_did(qapp):
    buttons, _window, down, done = pretend_windows(Strip(0, 0, 999, 599, 0, 52, 78, zoomed=True))
    for button, x in ((HTMAXBUTTON, 900), (HTMINBUTTON, 800), (HTCLOSE, 960)):
        down[0] = True
        assert send(buttons, title_buttons.WM_NCHITTEST, x, 25) == (True, button)
        send(buttons, title_buttons.WM_NCLBUTTONDOWN, x, 25, button)
        down[0] = False
        assert send(buttons, title_buttons.WM_NCLBUTTONUP, x, 25, 2) == (True, 0)   # the screen's pixels
    assert done == ["showNormal", "showMinimized", "close"]


def test_released_elsewhere_or_another_press_does_nothing(qapp):
    buttons, _window, down, done = pretend_windows()
    down[0] = True
    send(buttons, title_buttons.WM_NCLBUTTONDOWN, 900, 25, HTMAXBUTTON)
    down[0] = False
    assert send(buttons, title_buttons.WM_NCLBUTTONUP, 960, 25, 2) == (False, 0)   # over Close: nothing, as Windows
    assert send(buttons, title_buttons.WM_NCLBUTTONUP, 900, 25, 2) == (False, 0)   # the press was used up
    send(buttons, title_buttons.WM_NCLBUTTONDOWN, 900, 25, HTMAXBUTTON)
    send(buttons, title_buttons.WM_LBUTTONDOWN, 10, 300)                          # another press, inside
    assert send(buttons, title_buttons.WM_NCLBUTTONUP, 900, 25, 2) == (False, 0)
    assert done == []


def test_only_the_windows_with_the_integrated_title_bar(qapp):
    buttons, _window, down, done = pretend_windows()
    other = QWidget()
    MADE.append(other)
    buttons.window_of = lambda handle: other
    down[0] = True
    assert send(buttons, title_buttons.WM_NCHITTEST, 900, 25) == (False, 0)
    assert send(buttons, title_buttons.WM_NCLBUTTONDOWN, 900, 25, HTMAXBUTTON) == (False, 0)
    assert title_buttons.install(qapp) is None   # only on Windows' own platform, not the tests' offscreen one
