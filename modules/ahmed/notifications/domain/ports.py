from datetime import datetime
from typing import Optional, Protocol
from uuid import UUID

from notifications.domain.models import Channel, Contact, Notification


class DeliveryError(Exception):
    """A gateway refused or could not be reached (timeout, 5xx, network)."""


class SenderPort(Protocol):
    channel: Channel

    def send(self, recipient: str, subject: str, body: str) -> None:
        """Return normally when the gateway accepted the message, raise DeliveryError otherwise."""


class ContactDirectoryPort(Protocol):
    def get(self, customer_id: UUID) -> Optional[Contact]: ...
    # TODO Student 1: accounts.contacts_adapter.DjangoContactDirectory()


class NotificationRepositoryPort(Protocol):
    def add_if_absent(self, n: Notification) -> tuple[Notification, bool]:
        """Atomic on dedup_key. Returns (stored notification, created)."""

    def get(self, notification_id: str) -> Notification: ...
    def save(self, n: Notification) -> None: ...
    def due_for_retry(self, now: datetime) -> list[Notification]: ...
    def by_reference(self, reference: str) -> list[Notification]: ...
