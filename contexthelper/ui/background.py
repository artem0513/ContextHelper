import threading
from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, Signal


class Background(QObject):
    ready = Signal(object, object)

    def __init__(self, parent: QObject, work: Callable[[], Any], done: Callable[[Any, Exception | None], None]):
        super().__init__(parent)
        self.work = work
        self.done = done
        self.ready.connect(self.deliver, Qt.ConnectionType.QueuedConnection)
        threading.Thread(target=self.run, name="ui-background", daemon=True).start()

    def run(self) -> None:
        try:
            result, error = self.work(), None
        except Exception as caught:
            result, error = None, caught
        try:
            self.ready.emit(result, error)
        except RuntimeError:
            return

    def deliver(self, result, error) -> None:
        try:
            self.done(result, error)
        finally:
            self.deleteLater()
