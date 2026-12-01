"""
P43: only one copy of the app runs (it holds data/app.lock). A second start asks the first copy to open its window,
then quits quietly (it only said "already running" before). They talk through a local pipe of this PC whose name
comes from the lock file's path: a check's copy of the app (with its own lock) never talks to yours, and the only
thing a message can do is open the window.
"""
import hashlib
from functools import partial
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

OPEN = b"open\n"
WAIT_MS = 2000


def pipe_name(lock_path: Path | str) -> str:
    """One name per lock file."""
    digest = hashlib.sha256(str(Path(lock_path).resolve()).lower().encode("utf-8")).hexdigest()[:16]
    return f"StudyAssistant-{digest}"


def ask_first_copy(lock_path: Path | str) -> bool:
    """The second copy: ask the first one to open its window. False when it cannot be reached (a copy of before
    P43, or one that is closing): then the second copy says that the app is running."""
    socket = QLocalSocket()
    socket.connectToServer(pipe_name(lock_path))
    if not socket.waitForConnected(WAIT_MS):
        return False
    written = socket.write(OPEN)
    # Closing sends what waits first (waitForBytesWritten said False on Windows' pipes although it was sent).
    socket.disconnectFromServer()
    if socket.state() != QLocalSocket.LocalSocketState.UnconnectedState:
        socket.waitForDisconnected(WAIT_MS)
    return written == len(OPEN) and socket.state() == QLocalSocket.LocalSocketState.UnconnectedState


class FirstCopy(QObject):
    """The copy that holds the lock listens; each "open" of a second start rings `open_requested`."""

    open_requested = Signal()

    def __init__(self, lock_path: Path | str, parent=None):
        super().__init__(parent)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)   # your Windows account only
        name = pipe_name(lock_path)
        QLocalServer.removeServer(name)   # a name a crashed copy left (we hold the lock: no copy listens on it)
        self.listening = self.server.listen(name)
        self.server.newConnection.connect(self._connected)

    def _connected(self) -> None:
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            socket.readyRead.connect(partial(self._read, socket))
            socket.disconnected.connect(socket.deleteLater)
            if socket.bytesAvailable():
                self._read(socket)

    def _read(self, socket: QLocalSocket) -> None:
        if OPEN.strip() in bytes(socket.readAll().data()):
            self.open_requested.emit()
