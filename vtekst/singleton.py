"""One window for all: a second start hands its files to the first one and ends.

The right-click menu needs this: Explorer starts the program anew for every chosen
file, and the files have to come together in one window.
"""

from __future__ import annotations

import getpass
import hashlib
import json
import time

from PySide6.QtCore import QLockFile, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from .paths import app_dir, custom_data


class SingleInstance(QObject):
    received = Signal(list)  # the paths sent by another start

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._name = f"vtekst-{getpass.getuser()}"
        if custom_data():  # a copy for checks must not take the files of the normal one
            self._name += "-" + hashlib.sha256(str(app_dir()).lower().encode("utf-8")).hexdigest()[:12]
        self._lock = QLockFile(str(app_dir() / "instance.lock"))
        self._lock.setStaleLockTime(0)  # the lock is released only when the process is dead
        self._server: QLocalServer | None = None

    def acquire(self) -> bool:
        """True: we are the first and the main one. False: the program is already open."""
        if not self._lock.tryLock(0):
            return False
        QLocalServer.removeServer(self._name)
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._accept)
        self._server.listen(self._name)
        return True

    def send(self, paths: list[str], timeout: float = 10.0) -> bool:
        """Hands the paths to the main window. It may still be starting, so this waits."""
        payload = json.dumps(paths, ensure_ascii=False).encode("utf-8")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            socket = QLocalSocket()
            socket.connectToServer(self._name)
            if socket.waitForConnected(300):
                socket.write(payload)
                socket.waitForBytesWritten(2000)
                socket.disconnectFromServer()
                if socket.state() != QLocalSocket.LocalSocketState.UnconnectedState:
                    socket.waitForDisconnected(1000)
                return True
            time.sleep(0.15)
        return False

    def _accept(self) -> None:
        assert self._server is not None
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            chunks: list[bytes] = []
            socket.readyRead.connect(lambda s=socket, c=chunks: c.append(bytes(s.readAll())))
            socket.disconnected.connect(lambda s=socket, c=chunks: self._finish(s, c))

    def _finish(self, socket: QLocalSocket, chunks: list[bytes]) -> None:
        chunks.append(bytes(socket.readAll()))
        socket.deleteLater()
        try:
            paths = json.loads(b"".join(chunks).decode("utf-8"))
        except ValueError:
            return
        if isinstance(paths, list):
            self.received.emit([str(p) for p in paths])
