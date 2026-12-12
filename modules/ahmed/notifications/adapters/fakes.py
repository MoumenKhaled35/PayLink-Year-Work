"""In-memory fakes used by tests and by local runs before the real gateways exist."""
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from notifications.domain.models import Channel, Contact
from notifications.domain.ports import DeliveryError


class FakeSender:
    """`down=True` simulates a provider outage (hard case 5); `raises` an unexpected crash."""

    def __init__(self, channel: Channel, down: bool = False):
        self.channel, self.down, self.raises = channel, down, None
        self.sent: list[tuple] = []
        self.calls = 0

    def send(self, recipient, subject, body):
        self.calls += 1
        if self.raises:
            raise self.raises
        if self.down:
            raise DeliveryError("gateway down")
        self.sent.append((recipient, subject, body))


class InMemoryContacts:
    def __init__(self, contacts: Optional[dict] = None):
        self.contacts: dict[UUID, Contact] = dict(contacts or {})
        self.explode = False

    def get(self, customer_id: UUID) -> Optional[Contact]:
        if self.explode:
            raise RuntimeError("contact directory unavailable")
        return self.contacts.get(customer_id)


class ManualClock:
    def __init__(self, start: Optional[datetime] = None):
        self._now = start or datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)
