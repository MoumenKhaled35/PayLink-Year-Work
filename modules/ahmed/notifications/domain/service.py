import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional
from uuid import UUID, uuid4

from broker.events import PAYMENT_COMPLETED, PAYMENT_FAILED, PAYMENT_PENDING, Event
from notifications.domain.models import Channel, Notification, Status
from notifications.domain.templates import UnknownTemplate, render

log = logging.getLogger("paylink.notifications")

DEFAULT_ROUTING = {
    PAYMENT_COMPLETED: (Channel.SMS, Channel.PUSH, Channel.EMAIL),
    PAYMENT_FAILED: (Channel.SMS, Channel.PUSH, Channel.EMAIL),
    PAYMENT_PENDING: (Channel.SMS, Channel.PUSH),
}


@dataclass(frozen=True)
class NotificationConfig:
    """Configuration, not code (US-23): 1 first attempt + `max_retries` retries."""
    max_retries: int = 3
    retry_delays_seconds: tuple = (30, 120, 600)
    routing: dict = field(default_factory=lambda: dict(DEFAULT_ROUTING))


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class NotificationService:
    """Reacts to payment events. Nothing here can change a payment: it only reads the event."""

    def __init__(self, repo, senders: dict, contacts, config: Optional[NotificationConfig] = None,
                 clock: Callable[[], datetime] = None):
        self.repo, self.senders, self.contacts = repo, senders, contacts
        self.config = config or NotificationConfig()
        self.now = clock or _utcnow

    # ---- event handler (called by the in-process bus or the Redis consumer) ---------------
    def handle_event(self, event: Event) -> list[Notification]:
        channels = self.config.routing.get(event.name)
        if not channels:
            return []
        contact = self.contacts.get(UUID(str(event.payload["customer_id"])))
        if contact is None:
            log.warning("no contact for customer %s, nothing sent", event.payload["customer_id"])
            return []
        result = []
        for channel in channels:
            recipient = contact.address_for(channel)
            if not recipient:
                continue
            try:
                subject, body = render(event.name, channel, contact.locale, event.payload)
            except UnknownTemplate:
                continue
            reference = event.payload["reference"]
            candidate = Notification(
                id=uuid4().hex, dedup_key=f"{event.name}:{reference}:{channel.value}",
                event_name=event.name, reference=reference,
                customer_id=str(event.payload["customer_id"]), channel=channel,
                recipient=recipient, subject=subject, body=body, created_at=self.now())
            stored, created = self.repo.add_if_absent(candidate)
            if created or stored.status == Status.PENDING:   # PENDING: crashed before the send
                stored = self.attempt(stored.id)
            result.append(stored)
        return result

    # ---- sending ----------------------------------------------------------------------
    def attempt(self, notification_id: str) -> Notification:
        n = self.repo.get(notification_id)
        if n.status in (Status.DELIVERED, Status.UNDELIVERED):
            return n
        try:
            sender = self.senders[n.channel]
            sender.send(n.recipient, n.subject, n.body)
        except Exception as exc:        # gateway errors AND anything unexpected: never propagate
            self._on_failure(n, exc)
        else:
            n.status, n.delivered_at, n.next_retry_at, n.last_error = (
                Status.DELIVERED, self.now(), None, "")
        self.repo.save(n)
        return n

    def _on_failure(self, n: Notification, exc: Exception) -> None:
        n.last_error = f"{type(exc).__name__}: {exc}"[:255]
        if n.retry_count >= self.config.max_retries:
            n.status, n.next_retry_at = Status.UNDELIVERED, None
            log.error("notification %s (%s/%s) undelivered: %s", n.id, n.reference,
                      n.channel.value, n.last_error)
            return
        delays = self.config.retry_delays_seconds
        n.status = Status.RETRYING
        delay = delays[min(n.retry_count, len(delays) - 1)]
        n.next_retry_at = self.now() + timedelta(seconds=delay)

    def retry_due(self) -> int:
        """Called by the worker loop. Returns how many retries were attempted."""
        count = 0
        for n in self.repo.due_for_retry(self.now()):
            if n.status != Status.RETRYING:
                continue
            n.retry_count += 1
            self.repo.save(n)
            self.attempt(n.id)
            count += 1
        return count
