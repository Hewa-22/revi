"""
O25: the mouse stayed in the shape of the window's resize arrows inside the window. Windows draws that arrow over the
window's edges (they are Windows' own, also with the integrated title bar), and Qt's windows have no cursor of their
own for Windows to put back when the mouse comes inside again: Qt sets one only when the widget under the mouse
changes. So when Windows says the mouse is inside again (WM_SETCURSOR with HTCLIENT, right after an edge or the
title strip), the cursor of the widget under the mouse is set again. main.py installs it on the application.
"""
import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication

WM_SETCURSOR = 0x0020
HTCLIENT = 1
# Qt's shapes and Windows' own cursors for them (the ones Qt itself loads); a shape not here is left to Qt.
WINDOWS_CURSORS = {
    Qt.CursorShape.ArrowCursor: 32512, Qt.CursorShape.IBeamCursor: 32513, Qt.CursorShape.WaitCursor: 32514,
    Qt.CursorShape.CrossCursor: 32515, Qt.CursorShape.UpArrowCursor: 32516, Qt.CursorShape.SizeFDiagCursor: 32642,
    Qt.CursorShape.SizeBDiagCursor: 32643, Qt.CursorShape.SizeHorCursor: 32644, Qt.CursorShape.SizeVerCursor: 32645,
    Qt.CursorShape.SizeAllCursor: 32646, Qt.CursorShape.ForbiddenCursor: 32648, Qt.CursorShape.PointingHandCursor: 32649,
    Qt.CursorShape.BusyCursor: 32650, Qt.CursorShape.WhatsThisCursor: 32651,
}


def shape_under_mouse(widget) -> Qt.CursorShape:
    """The cursor Qt shows over this widget: its own, or the first one set on a widget around it (a disabled widget
    shows its parent's, as Qt does)."""
    while widget is not None:
        if widget.isEnabled() and widget.testAttribute(Qt.WidgetAttribute.WA_SetCursor):
            return widget.cursor().shape()
        widget = widget.parentWidget()
    return Qt.CursorShape.ArrowCursor


def set_windows_cursor(number: int) -> None:
    user32 = ctypes.windll.user32
    user32.LoadCursorW.restype = wintypes.HANDLE
    user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, wintypes.LPVOID]
    user32.SetCursor.argtypes = [wintypes.HANDLE]
    user32.SetCursor(user32.LoadCursorW(None, number))


class CursorKeeper(QAbstractNativeEventFilter):
    """See the top of this file. `widget_at` and `set_cursor` are replaced in the tests."""

    def __init__(self):
        super().__init__()
        self.last_hit: dict[int, int] = {}   # each window's last place under the mouse (Windows' hit-test code)
        self.widget_at = lambda: QApplication.widgetAt(QCursor.pos())
        self.set_cursor = set_windows_cursor

    def nativeEventFilter(self, event_type, message) -> tuple[bool, int]:
        # `message` is shiboken's VoidPtr: its length is 0, so it must be read as a number, never as true or false.
        address = int(message) if message is not None else 0
        if bytes(event_type.data()) != b"windows_generic_MSG" or not address:
            return False, 0
        msg = wintypes.MSG.from_address(address)
        if msg.message != WM_SETCURSOR:
            return False, 0
        hit = ctypes.c_short(msg.lParam & 0xFFFF).value
        window = int(msg.hWnd or 0)
        came_back = hit == HTCLIENT and self.last_hit.get(window, HTCLIENT) != HTCLIENT
        self.last_hit[window] = hit
        if not came_back or QApplication.overrideCursor() is not None:
            return False, 0
        number = WINDOWS_CURSORS.get(shape_under_mouse(self.widget_at()))
        if number is None:
            return False, 0
        self.set_cursor(number)
        return True, 1


def install(app) -> "CursorKeeper | None":
    """On Windows only (the tests' offscreen platform has no Windows messages). Keep what it returns."""
    if sys.platform != "win32" or app.platformName() != "windows":
        return None
    keeper = CursorKeeper()
    app.installNativeEventFilter(keeper)
    return keeper
