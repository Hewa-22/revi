"""
R11 (round 1): "Maximize" did nothing while the window's top was at the screen's top. With the integrated title bar
(`widgets.integrate_title_bar()`, Qt's ExpandedClientAreaHint) Qt 6.12 draws the 3 buttons itself and acts inside its
answer to Windows' hit test (WM_NCHITTEST), at every one that comes while the left button is down: one more during the
same click (the window changed under a still mouse) undid it, and Windows' own handling of the press could restore it
too. So the app takes the 3 buttons' clicks itself: while the button is down over one of them, the hit test is
answered here (Qt does nothing), the press is kept, and the release over the same button does what Qt did (minimize,
maximize or restore, close), once, as Windows' own buttons do. The buttons are where Qt draws them (its strip's height
and button width at the window's DPI, from Qt's own rule). main.py installs it on the application, on Windows only.
"""
import ctypes
import sys
import warnings
from ctypes import wintypes
from dataclasses import dataclass

from PySide6.QtCore import QAbstractNativeEventFilter, Qt, QTimer
from PySide6.QtWidgets import QWidget

with warnings.catch_warnings():
    # PySide warns about an old name that shares this flag's value.
    warnings.simplefilter("ignore", DeprecationWarning)
    EXPANDED = Qt.WindowType.ExpandedClientAreaHint

WM_NCHITTEST = 0x0084
WM_NCLBUTTONDOWN, WM_NCLBUTTONUP, WM_NCLBUTTONDBLCLK = 0x00A1, 0x00A2, 0x00A3
WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK = 0x0201, 0x0202, 0x0203
# Any other press (the other buttons too, inside or on the frame) ends the one kept here.
PRESSES = (WM_NCLBUTTONDOWN, WM_NCLBUTTONDBLCLK, WM_LBUTTONDOWN, WM_LBUTTONDBLCLK, 0x0204, 0x0206, 0x0207, 0x0209,
           0x00A4, 0x00A6, 0x00A7, 0x00A9)
HTMINBUTTON, HTMAXBUTTON, HTCLOSE = 8, 9, 20
# Qt's buttons from the window's right end, each with the flag that keeps it on a window that chooses its buttons.
BUTTONS = ((HTCLOSE, Qt.WindowType.WindowCloseButtonHint), (HTMAXBUTTON, Qt.WindowType.WindowMaximizeButtonHint),
           (HTMINBUTTON, Qt.WindowType.WindowMinimizeButtonHint))
TITLE_HINTS = (Qt.WindowType.WindowTitleHint | Qt.WindowType.WindowMinimizeButtonHint
               | Qt.WindowType.WindowMaximizeButtonHint | Qt.WindowType.WindowCloseButtonHint)
SM_CYCAPTION, SM_CXSIZEFRAME, SM_SWAPBUTTON, SM_CXPADDEDBORDER = 4, 32, 23, 92
VK_LBUTTON, VK_RBUTTON = 0x01, 0x02


@dataclass
class Strip:
    """A window's title strip in the screen's pixels: its client area (Qt's geometry; `right` and `bottom` are its last
    pixels), the resize bands' width (0 when maximized), the strip's height and one button's width."""

    left: int
    top: int
    right: int
    bottom: int
    border: int
    height: int
    button: int
    zoomed: bool = False


def button_at(strip: Strip, x: int, y: int, flags) -> int | None:
    """Qt's own rule (QWindowsWindow::handleNonClientHitTest, 6.12): the button under this point of the screen, or None
    (a resize band, which Qt puts above a button; the rest of the strip; elsewhere)."""
    border = strip.border
    if border and (strip.left <= x < strip.left + border or strip.right - border < x <= strip.right
                   or strip.top <= y < strip.top + border or strip.bottom - border < y <= strip.bottom):
        return None
    if y >= strip.top + strip.height:
        return None
    default = not flags & Qt.WindowType.CustomizeWindowHint
    if not default and not flags & TITLE_HINTS:
        return None   # a window without a title bar's buttons
    number = 1
    for code, hint in BUTTONS:
        if default or flags & hint:
            if strip.right - strip.button * number < x <= strip.right - strip.button * (number - 1):
                return code
            number += 1
    return None


def _user32():
    user32 = ctypes.windll.user32
    user32.GetDpiForWindow.argtypes = [wintypes.HWND]
    user32.GetSystemMetricsForDpi.argtypes = [ctypes.c_int, wintypes.UINT]
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    user32.IsZoomed.argtypes = [wintypes.HWND]
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    return user32


def strip_of(window: int) -> Strip:
    """What Windows says about this window, measured as Qt does (its DPI's resize band and caption)."""
    user32 = _user32()
    dpi = user32.GetDpiForWindow(window)
    thickness = user32.GetSystemMetricsForDpi(SM_CXSIZEFRAME, dpi) + user32.GetSystemMetricsForDpi(SM_CXPADDEDBORDER,
                                                                                                   dpi)
    height = thickness + user32.GetSystemMetricsForDpi(SM_CYCAPTION, dpi)
    rect, origin = wintypes.RECT(), wintypes.POINT(0, 0)
    user32.GetClientRect(window, ctypes.byref(rect))
    user32.ClientToScreen(window, ctypes.byref(origin))
    zoomed = bool(user32.IsZoomed(window))
    return Strip(origin.x, origin.y, origin.x + rect.right - 1, origin.y + rect.bottom - 1, 0 if zoomed else thickness,
                 height, int(height * 1.5), zoomed)


def client_to_screen(window: int, x: int, y: int) -> tuple[int, int]:
    point = wintypes.POINT(x, y)
    _user32().ClientToScreen(window, ctypes.byref(point))
    return point.x, point.y


def primary_down() -> bool:
    """Whether the main mouse button is down now, read as Qt reads it (the other one when the buttons are swapped)."""
    user32 = _user32()
    return user32.GetAsyncKeyState(VK_RBUTTON if user32.GetSystemMetrics(SM_SWAPBUTTON) else VK_LBUTTON) != 0


def point_of(lparam: int) -> tuple[int, int]:
    """The point a mouse message carries (signed, as GET_X_LPARAM and GET_Y_LPARAM)."""
    return ctypes.c_short(lparam & 0xFFFF).value, ctypes.c_short((lparam >> 16) & 0xFFFF).value


class TitleButtons(QAbstractNativeEventFilter):
    """See the top of this file. `window_of`, `strip_of`, `primary_down`, `to_screen` and `later` are replaced in the
    tests."""

    def __init__(self):
        super().__init__()
        self.pressed: tuple[int, int] | None = None   # (window, button) of the press made on a button
        self.window_of = QWidget.find
        self.strip_of = strip_of
        self.primary_down = primary_down
        self.to_screen = client_to_screen
        self.later = lambda action: QTimer.singleShot(0, action)   # after the message: never inside Windows' own

    def nativeEventFilter(self, event_type, message) -> tuple[bool, int]:
        # `message` is shiboken's VoidPtr: its length is 0, so it must be read as a number, never as true or false.
        address = int(message) if message is not None else 0
        if bytes(event_type.data()) != b"windows_generic_MSG" or not address:
            return False, 0
        msg = wintypes.MSG.from_address(address)
        kind, window = msg.message, int(msg.hWnd or 0)
        if kind == WM_NCHITTEST:
            return self._hit(window, msg.lParam)
        if kind in (WM_NCLBUTTONDOWN, WM_NCLBUTTONDBLCLK) and msg.wParam in (HTMINBUTTON, HTMAXBUTTON, HTCLOSE) \
                and self._ours(window) is not None:
            # Kept, and never Windows' own (it would act on its own and draw its old buttons).
            self.pressed = (window, msg.wParam)
            return True, 0
        if kind in PRESSES:
            self.pressed = None
        elif kind in (WM_NCLBUTTONUP, WM_LBUTTONUP) and self.pressed is not None and self.pressed[0] == window:
            return self._released(window, kind, msg.lParam)
        return False, 0

    def _ours(self, window: int) -> QWidget | None:
        """The app's window with the integrated title bar that has this handle, else None."""
        widget = self.window_of(window) if window else None
        if widget is None or not widget.isWindow() or not widget.windowFlags() & EXPANDED:
            return None
        return widget

    def _hit(self, window: int, lparam: int) -> tuple[bool, int]:
        """While the button is down over one of Qt's buttons, the answer is that button and Qt does nothing; else
        Qt's own answer (it paints its buttons under the mouse, and gives the strip and the edges)."""
        if not self.primary_down():
            return False, 0
        widget = self._ours(window)
        if widget is None:
            return False, 0
        x, y = point_of(lparam)
        button = button_at(self.strip_of(window), x, y, widget.windowFlags())
        return (True, button) if button is not None else (False, 0)

    def _released(self, window: int, kind: int, lparam: int) -> tuple[bool, int]:
        """Released over the button that was pressed: what Qt did, once (elsewhere: nothing, as Windows does)."""
        pressed, self.pressed = self.pressed[1], None
        widget = self._ours(window)
        if widget is None or widget.windowHandle() is None:
            return False, 0
        x, y = point_of(lparam)
        if kind == WM_LBUTTONUP:   # its point is in the window's own pixels
            x, y = self.to_screen(window, x, y)
        strip = self.strip_of(window)
        if button_at(strip, x, y, widget.windowFlags()) != pressed:
            return False, 0
        handle = widget.windowHandle()
        if pressed == HTCLOSE:
            self.later(handle.close)
        elif pressed == HTMINBUTTON:
            self.later(handle.showMinimized)
        else:
            self.later(handle.showNormal if strip.zoomed else handle.showMaximized)
        return True, 0


def install(app) -> "TitleButtons | None":
    """On Windows only (the tests' offscreen platform has no Windows messages). Keep what it returns."""
    if sys.platform != "win32" or app.platformName() != "windows":
        return None
    buttons = TitleButtons()
    app.installNativeEventFilter(buttons)
    return buttons
