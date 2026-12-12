import logging
import os
from collections import deque
from typing import Callable, Optional

from broker.in_process import InProcessEventBus
from broker.redis_streams import RedisStreamsPublisher, redis_client

log = logging.getLogger("paylink.broker")


class ResilientPublisher:
    """Wraps a publisher so that a broker outage can never fail a payment (hard case 5 idea,
    applied to the transport). Events that cannot be sent are kept in a bounded buffer and re-sent
    in order on the next publish/flush. Limit: the buffer lives in memory, so a process crash
    during an outage loses it; ADR-004 plans a transactional outbox for that."""

    def __init__(self, inner, max_pending: int = 1000):
        self.inner, self.max_pending = inner, max_pending
        self.pending: deque = deque()
        self.dropped = 0

    def publish(self, name: str, payload: dict) -> None:
        if len(self.pending) >= self.max_pending:
            self.pending.popleft()
            self.dropped += 1
            log.error("event buffer full, dropped oldest event (total dropped: %s)",
                      self.dropped)
        self.pending.append((name, payload))
        self.flush()

    def flush(self) -> int:
        sent = 0
        while self.pending:
            name, payload = self.pending[0]
            try:
                self.inner.publish(name, payload)
            except Exception as exc:
                log.warning("broker unavailable, %s event(s) buffered: %r", len(self.pending), exc)
                break
            self.pending.popleft()
            sent += 1
        return sent


def build_publisher(env: Optional[dict] = None, client_factory: Optional[Callable] = None):
    """Composition helper for payments/container.py. No REDIS_URL => in-process bus (tests, dev)."""
    env = os.environ if env is None else env
    url = env.get("REDIS_URL")
    if not url:
        return InProcessEventBus()
    client = (client_factory or redis_client)(url)
    return ResilientPublisher(RedisStreamsPublisher(client))
