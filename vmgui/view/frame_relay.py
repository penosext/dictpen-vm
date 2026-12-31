"""Keep at most one unpainted frame in the Qt event queue."""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Signal, Slot

from ..backends.base import Frame


class FrameRelay(QObject):
    """Only the notification crosses threads. Slow widgets always get the latest pixels."""

    _ready = Signal()

    def __init__(self, bridge: QObject) -> None:
        super().__init__(bridge)
        self._lock = threading.Lock()
        self._pending: Frame | None = None
        self._ready.connect(self._deliver)

    def submit(self, frame: Frame) -> None:
        with self._lock:
            notify = self._pending is None
            self._pending = frame
        if notify:
            self._ready.emit()

    def clear(self) -> None:
        """Discard pixels already queued for the previous device."""
        with self._lock:
            self._pending = None

    @Slot()
    def _deliver(self) -> None:
        with self._lock:
            frame, self._pending = self._pending, None
        if frame is not None:
            self.parent().frame.emit(frame)
