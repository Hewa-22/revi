"""
R4 (L2): an AI's key (Gemini's), kept in Windows' Credential Manager, as "StudyAssistant/<the AI's name>": never in
config.json, the database, the log or a message, and never shown again once saved. Only the app's own entries are
read, written or removed. The tests never reach the real Credential Manager (tests/conftest.py replaces `STORE`).
"""
import ctypes
import sys
from ctypes import wintypes

PREFIX = "StudyAssistant/"
CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2   # this Windows account on this PC only
ERROR_NOT_FOUND = 1168


class _Credential(ctypes.Structure):
    _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]


class StoreError(Exception):
    """Windows' Credential Manager refused (its error number, never the key)."""


class WindowsStore:
    """Windows' Credential Manager (advapi32), through ctypes: no library to install."""

    def __init__(self):
        self.api = ctypes.WinDLL("advapi32", use_last_error=True) if sys.platform == "win32" else None
        if self.api is not None:
            self.api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                           ctypes.POINTER(ctypes.POINTER(_Credential))]
            self.api.CredReadW.restype = wintypes.BOOL
            self.api.CredWriteW.argtypes = [ctypes.POINTER(_Credential), wintypes.DWORD]
            self.api.CredWriteW.restype = wintypes.BOOL
            self.api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
            self.api.CredDeleteW.restype = wintypes.BOOL
            self.api.CredFree.argtypes = [ctypes.c_void_p]
            self.api.CredFree.restype = None

    def read(self, target: str) -> str:
        if self.api is None:
            return ""
        found = ctypes.POINTER(_Credential)()
        if not self.api.CredReadW(target, CRED_TYPE_GENERIC, 0, ctypes.byref(found)):
            error = ctypes.get_last_error()
            if error == ERROR_NOT_FOUND:
                return ""
            raise StoreError(f"CredReadW failed ({error})")
        try:
            size = found.contents.CredentialBlobSize
            data = ctypes.string_at(found.contents.CredentialBlob, size) if size else b""
            return data.decode("utf-16-le", errors="replace")
        finally:
            self.api.CredFree(found)

    def write(self, target: str, secret: str) -> None:
        if self.api is None:
            raise StoreError("no Credential Manager on this system")
        data = secret.encode("utf-16-le")
        blob = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        credential = _Credential()
        credential.Type = CRED_TYPE_GENERIC
        credential.TargetName = target
        credential.CredentialBlobSize = len(data)
        credential.CredentialBlob = ctypes.cast(blob, ctypes.POINTER(ctypes.c_ubyte))
        credential.Persist = CRED_PERSIST_LOCAL_MACHINE
        credential.UserName = "Study Assistant"
        if not self.api.CredWriteW(ctypes.byref(credential), 0):
            raise StoreError(f"CredWriteW failed ({ctypes.get_last_error()})")

    def delete(self, target: str) -> None:
        if self.api is None:
            return
        if not self.api.CredDeleteW(target, CRED_TYPE_GENERIC, 0):
            error = ctypes.get_last_error()
            if error != ERROR_NOT_FOUND:
                raise StoreError(f"CredDeleteW failed ({error})")


STORE = WindowsStore()


def save(name: str, key: str) -> None:
    STORE.write(PREFIX + name, key)


def load(name: str) -> str:
    """The AI's key ("": none saved)."""
    return STORE.read(PREFIX + name)


def has(name: str) -> bool:
    return bool(load(name))


def forget(name: str) -> None:
    STORE.delete(PREFIX + name)
