"""Run blocking work (UI automation, file IO, analysis) off the GUI thread."""
from __future__ import annotations

import logging
import traceback
from typing import Any, Callable

from PySide6.QtCore import QCoreApplication, QObject, QRunnable, QTimer, Signal, Slot

log = logging.getLogger(__name__)


# Qt drops queued messages whose sender is destroyed, and the thread pool destroys a worker as soon as
# run() returns. Holding the sender here until the GUI thread has handled its result keeps every result.
_live: set["WorkerSignals"] = set()


class WorkerSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)
    progress = Signal(float, str)  # 0..1, message

    def __init__(self) -> None:
        super().__init__()
        self.finished.connect(self._release)
        self.failed.connect(self._release)

    @Slot()
    def _release(self) -> None:
        # Runs in the GUI thread; the delay lets the other slots of the same message run first.
        QTimer.singleShot(1000, lambda: _live.discard(self))


class Worker(QRunnable):
    """``with_progress=True`` passes ``progress=<callable(fraction, message)>`` to ``fn``."""

    def __init__(self, fn: Callable[..., Any], *args: Any, with_progress: bool = False, **kwargs: Any) -> None:
        super().__init__()
        self.fn, self.args, self.kwargs = fn, args, kwargs
        self.signals = WorkerSignals()
        if with_progress:
            self.kwargs["progress"] = self.signals.progress.emit

    @Slot()
    def run(self) -> None:
        _live.add(self.signals)
        try:
            result = self.fn(*self.args, **self.kwargs)
        except Exception:  # noqa: BLE001
            tb = traceback.format_exc(limit=5)
            log.error("Background task failed: %s", tb)
            self._emit(self.signals.failed, tb)
        else:
            self._emit(self.signals.finished, result)

    def _emit(self, signal: Any, *args: Any) -> None:
        """Deliver a result unless the window (and Qt's signal objects) went away while we worked."""
        try:
            signal.emit(*args)
        except RuntimeError:
            if QCoreApplication.instance() is not None and not QCoreApplication.closingDown():
                raise
            log.info("App closed before a background task could report its result")
