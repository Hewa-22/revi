"""
V3 (Revi): the app runs as pythonw.exe, so Windows put its windows under Python's own button: the taskbar showed
Python's icon. A process may give itself an id of its own (an AppUserModelID): Windows then keeps the app's windows
under it and shows their own icon (V2's book). main.py sets it before the first window; no test sets it, as it
belongs to the whole process. V4: the app also holds a named mutex while it runs, so that the installer and its
uninstall ask to quit a running Revi first (Inno Setup's AppMutex), the project's copy too. 41n: the test that runs
main.main() gives both pretend ones, so the tests never take the id or hold the mutex.
"""
import ctypes
import logging
import sys

logger = logging.getLogger(__name__)

# Part 2's installer gives its shortcuts the same id, so the running app and a pinned Revi are one button. Without
# such a shortcut, Windows writes the id itself where it names the app (a notification's top line): hence the name.
APP_ID = "Revi"
MUTEX = "Revi"   # packaging/revi.iss's AppMutex
_held = []   # the mutex's handle, kept while the app runs (Windows frees it when the process ends)


def set_app_id(shell=None) -> bool:
    """True when Windows took the id. `shell`: Windows' shell32 (a test gives a pretend one)."""
    if shell is None:
        if sys.platform != "win32":
            return False
        shell = ctypes.windll.shell32
    try:
        function = shell.SetCurrentProcessExplicitAppUserModelID
        function.argtypes = [ctypes.c_wchar_p]
        function.restype = ctypes.HRESULT   # a refusal raises OSError
        function(APP_ID)
    except (AttributeError, OSError) as error:
        logger.warning("Windows did not take the app's id: %s", error)
        return False
    return True


def hold_mutex(kernel=None) -> bool:
    """V4: say to Windows that Revi runs (a named mutex). `kernel`: Windows' kernel32 (a test gives a pretend one)."""
    if kernel is None:
        if sys.platform != "win32":
            return False
        kernel = ctypes.windll.kernel32
    try:
        function = kernel.CreateMutexW
        function.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        function.restype = ctypes.c_void_p
        handle = function(None, False, MUTEX)
    except (AttributeError, OSError) as error:
        logger.warning("Windows did not make the app's mutex: %s", error)
        return False
    if not handle:
        logger.warning("Windows did not make the app's mutex")
        return False
    _held.append(handle)
    return True
