"""监听屏幕增删、主屏切换与几何/DPI 变化，供悬浮窗与位置对话框重排。

连接集中管理，stop() 会显式断开所有信号，避免热插拔反复重连造成泄露。
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

_TOPOLOGY_SIGNALS = ("screenAdded", "screenRemoved", "primaryScreenChanged")
_SCREEN_SIGNALS = (
    "geometryChanged",
    "availableGeometryChanged",
    "logicalDotsPerInchChanged",
    "physicalDotsPerInchChanged",
    "orientationChanged",
)


class OverlayScreenWatcher(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._app_connections: list[object] = []
        self._screen_connections: list[object] = []
        self._running = False

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> None:
        if self._running:
            return
        app = QApplication.instance()
        if app is None:
            return
        for name in _TOPOLOGY_SIGNALS:
            signal = getattr(app, name, None)
            if signal is not None:
                self._app_connections.append(signal.connect(self._on_topology_changed))
        self._running = True
        self._connect_screens()

    def _connect_screens(self) -> None:
        self._disconnect_screens()
        for screen in QApplication.screens():
            for name in _SCREEN_SIGNALS:
                signal = getattr(screen, name, None)
                if signal is not None:
                    self._screen_connections.append(signal.connect(self._on_screen_changed))

    def _disconnect_screens(self) -> None:
        for connection in self._screen_connections:
            QObject.disconnect(connection)
        self._screen_connections.clear()

    def _on_topology_changed(self, *_args) -> None:
        if not self._running:
            return
        self._connect_screens()
        self.changed.emit()

    def _on_screen_changed(self, *_args) -> None:
        if self._running:
            self.changed.emit()

    def stop(self) -> None:
        self._running = False
        self._disconnect_screens()
        for connection in self._app_connections:
            QObject.disconnect(connection)
        self._app_connections.clear()
