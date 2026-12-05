import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable


@dataclass
class Event:
    meeting_id: str
    kind: str
    data: dict[str, Any] = field(default_factory=dict)
    at: datetime = field(default_factory=datetime.now)


class EventBus:
    def __init__(self):
        self.lock = threading.Lock()
        self.handlers: list[Callable[[Event], None]] = []

    def subscribe(self, handler: Callable[[Event], None]) -> None:
        with self.lock:
            self.handlers.append(handler)

    def publish(self, event: Event) -> None:
        with self.lock:
            handlers = list(self.handlers)
        for handler in handlers:
            handler(event)
