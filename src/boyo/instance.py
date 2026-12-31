"""One GUI per local runtime. Duplicate launches activate the existing window."""
import hashlib

from PySide6.QtCore import QObject, QLockFile, QSysInfo, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket


class SingleInstance(QObject):
    activationRequested = Signal()

    def __init__(self, runtime):
        super().__init__()
        key = hashlib.sha256(str(runtime.home.resolve()).casefold().encode()).hexdigest()[:24]
        self.name = "boyo-" + key
        self.previous_name = "liuji-" + key  # Activate an instance opened before the upgrade.
        self.lock = QLockFile(str(runtime.home / "tmp" / "gui.lock"))
        self.lock.setStaleLockTime(0)
        self.server = QLocalServer(self)
        self.server.newConnection.connect(self.activate)
        self.acquired = False

    def _activate_existing(self):
        for name in (self.name, self.previous_name):
            socket = QLocalSocket()
            socket.connectToServer(name)
            if socket.waitForConnected(150):
                socket.write(b"activate\n")
                socket.waitForBytesWritten(100)
                socket.disconnectFromServer()
                return True
        return False

    def claim(self, confirm_recovery=None):
        if not self.lock.tryLock(0):
            if self.lock.error() != QLockFile.LockError.LockFailedError:
                raise OSError("无法创建本机启动锁，请检查 local/tmp 的访问权限：" + str(self.lock.error()))
            if self._activate_existing():
                return False
            owner = self.lock.getLockInfo()
            pid, host, app = owner
            if not pid or not host:
                raise OSError("启动锁存在但无法识别所有者，请检查 local/tmp/gui.lock。")
            # Qt detects ordinary local stale locks itself. Do not remove a
            # lock on this host when a process may still be starting.
            if host.casefold() == QSysInfo.machineHostName().casefold():
                raise OSError("已有本机启动锁，但窗口尚未响应。请等待正在启动的程序或正常退出后重试。")
            # A copied portable runtime may contain a foreign machine's
            # lock. Only the user can confirm that the other machine is
            # no longer using a potentially shared library.
            if confirm_recovery is None:
                raise OSError("检测到另一台电脑的启动锁：" + host)
            if not confirm_recovery(pid, host, app):
                return False
            if self._activate_existing():
                return False
            if not self.lock.tryLock(0):
                if self.lock.getLockInfo() != owner:
                    raise OSError("启动锁的所有者已变化，请重新启动。")
                if not self.lock.removeStaleLockFile() or not self.lock.tryLock(0):
                    raise OSError("无法安全恢复原启动锁，请确认其他电脑已退出并重试。")
        self.acquired = True
        if not self.server.listen(self.name):
            QLocalServer.removeServer(self.name)
            if not self.server.listen(self.name):
                self.close(); raise OSError("无法建立本机启动通信：" + self.server.errorString())
        return True

    def activate(self):
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            socket.close(); socket.deleteLater()
            self.activationRequested.emit()

    def close(self):
        if self.acquired:
            self.server.close(); self.lock.unlock(); self.acquired = False
