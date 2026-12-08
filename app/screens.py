"""
K20 (the sixth round): each screen's scale as Qt draws it and as Windows has it, through Windows' own functions
(user32, shcore; no window). After a sleep or a new display driver, Qt (6.12) did not always follow a change of
Windows' scale: the app was drawn at 100 % on a 175 % screen. app/ui/screen_watch.py compares the two.
"""
import ctypes
import logging
import os
import sys

logger = logging.getLogger(__name__)

# Set by hand, these change Qt's scale on purpose: then the two cannot be compared.
QT_SCALE_VARIABLES = ("QT_SCALE_FACTOR", "QT_SCREEN_SCALE_FACTORS", "QT_ENABLE_HIGHDPI_SCALING",
                      "QT_SCALE_FACTOR_ROUNDING_POLICY", "QT_FONT_DPI")
WM_DISPLAYCHANGE = 0x007E
OBSERVER = "ScreenChangeObserverWindow"   # the end of the class name of Qt's own hidden screen watcher


def can_compare() -> bool:
    """Only on Windows, drawn by Qt's Windows platform (not the tests' offscreen one), with no scale set by hand."""
    from PySide6.QtGui import QGuiApplication

    return (sys.platform == "win32" and QGuiApplication.platformName() == "windows"
            and not any(os.environ.get(name) for name in QT_SCALE_VARIABLES))


def qt_scales() -> dict[str, float]:
    """Each screen Qt knows ("\\\\.\\DISPLAY1"), and the scale it draws with there (1.75 at 175 %)."""
    from PySide6.QtGui import QGuiApplication

    return {screen.name(): round(screen.devicePixelRatio(), 2) for screen in QGuiApplication.screens()}


def windows_scales() -> dict[str, float]:
    """Each monitor Windows has now, and Windows' own scale for it (its DPI / 96)."""
    from ctypes import wintypes

    class MonitorInfo(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32)]

    user32, shcore = ctypes.windll.user32, ctypes.windll.shcore
    found: dict[str, float] = {}
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                                       wintypes.LPARAM)

    def one(monitor, _hdc, _rect, _data) -> bool:
        info = MonitorInfo()
        info.cbSize = ctypes.sizeof(MonitorInfo)
        dpi_x, dpi_y = wintypes.UINT(), wintypes.UINT()
        if user32.GetMonitorInfoW(monitor, ctypes.byref(info)) and \
                shcore.GetDpiForMonitor(monitor, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) == 0:
            found[info.szDevice] = round(dpi_x.value / 96, 2)   # 0: the effective DPI, the scale you chose
        return True

    user32.EnumDisplayMonitors(None, None, callback_type(one), 0)
    return found


def differences(qt: dict[str, float], windows: dict[str, float]) -> list[str]:
    """The screens whose scale differs, or that only one of the two knows."""
    return [name for name in sorted(set(qt) | set(windows))
            if name not in qt or name not in windows or abs(qt[name] - windows[name]) > 0.01]


def describe(qt: dict[str, float], windows: dict[str, float]) -> str:
    """For the log: "DISPLAY1: Qt 1.0, Windows 1.75"."""
    return "; ".join(f"{name.lstrip(chr(92) + '.')}: Qt {qt.get(name, '-')}, Windows {windows.get(name, '-')}"
                     for name in sorted(set(qt) | set(windows))) or "no screen"


def ask_qt_to_read_again() -> bool:
    """Qt's own hidden window that watches the screens gets Windows' message "the screens changed" once more, so
    Qt reads every screen again (as after a new screen). False when that window was not found."""
    from ctypes import wintypes

    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    windows: list[int] = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def one(hwnd, _data) -> bool:
        name = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, name, 256)
        if name.value.endswith(OBSERVER):
            windows.append(hwnd)
        return True

    user32.EnumThreadWindows(kernel32.GetCurrentThreadId(), callback_type(one), 0)
    if not windows:
        logger.warning("Qt's screen watcher window was not found")
        return False
    size = (user32.GetSystemMetrics(1) << 16) | (user32.GetSystemMetrics(0) & 0xFFFF)   # height, width
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    for hwnd in windows:
        user32.PostMessageW(hwnd, WM_DISPLAYCHANGE, 32, size)
    return True
