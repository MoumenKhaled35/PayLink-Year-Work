"""Redis Streams transport (ADR-004). One stream, one consumer group per module, so every module
gets its own copy of every event (Observer across processes).

Delivery is at-least-once: a message is acknowledged only after its handler succeeds, a failed
one stays pending and is re-claimed after `min_idle_ms`, and after `max_deliveries` failures it
is parked in the dead-letter stream. Handlers must therefore be idempotent."""
import logging
from typing import Callable, Optional

import redis

from broker.events import Event

log = logging.getLogger("paylink.broker")

STREAM = "paylink.events"
DLQ = "paylink.events.dlq"


class RedisStreamsPublisher:
    """Same `publish(name, payload)` signature as EventBusPort. `client` must be created with
    decode_responses=True and short socket timeouts so a slow Redis cannot stall a payment."""

    def __init__(self, client, stream: str = STREAM, maxlen: int = 100_000):
        self.client, self.stream, self.maxlen = client, stream, maxlen

    def publish(self, name: str, payload: dict) -> str:
        event = Event(name, payload)
        return self.client.xadd(self.stream, event.to_fields(), maxlen=self.maxlen,
                                approximate=True)


class RedisStreamsConsumer:
    def __init__(self, client, group: str, consumer: str, handlers: dict[str, Callable],
                 stream: str = STREAM, dlq: str = DLQ, max_deliveries: int = 5,
                 min_idle_ms: int = 30_000, batch: int = 10, start_id: str = "0"):
        self.client, self.group, self.consumer = client, group, consumer
        self.handlers, self.stream, self.dlq = handlers, stream, dlq
        self.max_deliveries, self.min_idle_ms, self.batch = max_deliveries, min_idle_ms, batch
        self.start_id = start_id

    def ensure_group(self) -> None:
        try:
            self.client.xgroup_create(self.stream, self.group, id=self.start_id, mkstream=True)
        except redis.exceptions.ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    def poll_once(self, block_ms: int = 0) -> int:
        """Re-claim stale pending messages, read new ones, handle them. Returns how many
        messages were looked at (handled, parked or left pending)."""
        entries = self._reclaim() + self._read_new(block_ms)
        for message_id, fields in entries:
            self._handle(message_id, fields or {})
        return len(entries)

    # ---- reading ----------------------------------------------------------------------
    def _reclaim(self) -> list:
        result = self.client.xautoclaim(self.stream, self.group, self.consumer,
                                        min_idle_time=self.min_idle_ms, start_id="0-0",
                                        count=self.batch)
        return list(result[1])           # [next_start_id, entries(, deleted_ids)]

    def _read_new(self, block_ms: int) -> list:
        reply = self.client.xreadgroup(self.group, self.consumer, {self.stream: ">"},
                                       count=self.batch, block=block_ms or None)
        return [entry for _stream, entries in (reply or []) for entry in entries]

    # ---- handling ---------------------------------------------------------------------
    def _handle(self, message_id: str, fields: dict) -> None:
        try:
            event = Event.from_fields(fields)
        except (KeyError, ValueError, TypeError) as exc:
            self._dead_letter(message_id, fields, f"malformed entry: {exc!r}")
            return
        handler = self.handlers.get(event.name)
        if handler is not None:
            try:
                handler(event)
            except Exception as exc:     # stays pending => retried; parked after max_deliveries
                delivered = self._times_delivered(message_id)
                log.warning("%s: %s failed (delivery %s/%s): %r", self.group, event.name,
                            delivered, self.max_deliveries, exc)
                if delivered >= self.max_deliveries:
                    self._dead_letter(message_id, fields, f"{type(exc).__name__}: {exc}")
                return
        self.client.xack(self.stream, self.group, message_id)

    def _times_delivered(self, message_id: str) -> int:
        rows = self.client.xpending_range(self.stream, self.group, min=message_id,
                                          max=message_id, count=1)
        return rows[0]["times_delivered"] if rows else 1

    def _dead_letter(self, message_id: str, fields: dict, error: str) -> None:
        parked = {str(k): str(v) for k, v in fields.items()}
        parked.update(error=error[:500], group=self.group, original_id=message_id)
        self.client.xadd(self.dlq, parked)
        self.client.xack(self.stream, self.group, message_id)
        log.error("%s: message %s moved to %s: %s", self.group, message_id, self.dlq, error)


def redis_client(url: str, timeout: Optional[float] = 1.0):
    """Client for publishers. Short timeouts: the payment path must not wait for Redis.
    Always build it through this factory: a hand-made redis.Redis(...) keeps redis-py's default
    retry/backoff and took ~4 s to fail against a dead server in our test."""
    return redis.Redis.from_url(url, decode_responses=True, socket_connect_timeout=timeout,
                                socket_timeout=timeout)
