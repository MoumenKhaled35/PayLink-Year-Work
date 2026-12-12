import threading
from datetime import datetime

from notifications.domain.models import Notification, Status


class InMemoryNotificationRepository:
    def __init__(self):
        self._lock = threading.RLock()
        self._by_id: dict[str, Notification] = {}
        self._by_key: dict[str, str] = {}

    def add_if_absent(self, n: Notification):
        with self._lock:
            if n.dedup_key in self._by_key:
                return self._by_id[self._by_key[n.dedup_key]], False
            self._by_id[n.id] = n
            self._by_key[n.dedup_key] = n.id
            return n, True

    def get(self, notification_id: str) -> Notification:
        return self._by_id[notification_id]

    def save(self, n: Notification) -> None:
        with self._lock:
            self._by_id[n.id] = n

    def due_for_retry(self, now: datetime) -> list[Notification]:
        with self._lock:
            return [n for n in self._by_id.values()
                    if n.status == Status.RETRYING and n.next_retry_at and n.next_retry_at <= now]

    def by_reference(self, reference: str) -> list[Notification]:
        return [n for n in self._by_id.values() if n.reference == reference]

    def all(self) -> list[Notification]:
        return list(self._by_id.values())
