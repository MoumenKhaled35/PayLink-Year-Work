"""Observer pattern: publishers do not know their subscribers (ADR-002, Phase 2 step 1).

Same `publish(name, payload)` signature as EventBusPort, so it can replace the fake bus in the
payment container today and be swapped for Redis Streams without touching the publisher."""
import logging
from collections import defaultdict

from broker.events import Event, EventHandler

log = logging.getLogger("paylink.broker")


class InProcessEventBus:
    def __init__(self):
        self._subscribers: dict[str, list[EventHandler]] = defaultdict(list)
        # What a real broker keeps in its dead-letter stream.
        self.failures: list[tuple[Event, str, Exception]] = []

    def subscribe(self, name: str, handler: EventHandler) -> None:
        self._subscribers[name].append(handler)

    def publish(self, name: str, payload: dict) -> None:
        event = Event(name, payload)
        for handler in list(self._subscribers.get(name, ())):
            try:
                handler(event)
            except Exception as exc:   # a subscriber must never break the publisher (hard case 5)
                handler_name = getattr(handler, "__qualname__", repr(handler))
                log.exception("subscriber %s failed on %s", handler_name, name)
                self.failures.append((event, handler_name, exc))
