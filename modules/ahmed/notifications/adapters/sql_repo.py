"""Durable notification store (SQLAlchemy): PostgreSQL in Docker (DATABASE_URL), SQLite in tests.
Differences from docs/design/er-diagram.puml, on purpose: `reference` instead of a payment_id FK
(the worker must not depend on the payments tables) and extra columns for dedup and retries."""
from datetime import datetime, timezone

from sqlalchemy import DateTime, Integer, String, Text, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.types import TypeDecorator

from notifications.domain.models import Channel, Notification, Status


class UTCDateTime(TypeDecorator):
    """Always timezone-aware UTC in Python, even on SQLite which drops the zone."""
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone(
            timezone.utc)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


class Base(DeclarativeBase):
    pass


class NotificationRow(Base):
    __tablename__ = "notifications"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    dedup_key: Mapped[str] = mapped_column(String(160), unique=True)
    event_name: Mapped[str] = mapped_column(String(50))
    reference: Mapped[str] = mapped_column(String(64), index=True)
    customer_id: Mapped[str] = mapped_column(String(64))
    channel: Mapped[str] = mapped_column(String(20))
    recipient: Mapped[str] = mapped_column(String(255))
    subject: Mapped[str] = mapped_column(String(255), default="")
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), index=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    delivered_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=True)
    next_retry_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=True, index=True)


_FIELDS = ("id", "dedup_key", "event_name", "reference", "customer_id", "recipient", "subject",
           "body", "retry_count", "last_error", "created_at", "delivered_at", "next_retry_at")


def _to_row(n: Notification) -> NotificationRow:
    return NotificationRow(**{f: getattr(n, f) for f in _FIELDS}, channel=n.channel.value,
                           status=n.status.value)


def _to_entity(r: NotificationRow) -> Notification:
    return Notification(**{f: getattr(r, f) for f in _FIELDS}, channel=Channel(r.channel),
                        status=Status(r.status))


class SqlNotificationRepository:
    def __init__(self, engine):
        self.engine = engine
        Base.metadata.create_all(engine)     # TODO: Alembic migration when the schema stabilises
        self._sessions = sessionmaker(engine, expire_on_commit=False)

    def add_if_absent(self, n: Notification):
        try:
            with self._sessions.begin() as s:         # the unique dedup_key is the lock
                s.add(_to_row(n))
            return n, True
        except IntegrityError:
            with self._sessions() as s:
                row = s.scalars(select(NotificationRow).where(
                    NotificationRow.dedup_key == n.dedup_key)).one()
                return _to_entity(row), False

    def get(self, notification_id: str) -> Notification:
        with self._sessions() as s:
            return _to_entity(s.get(NotificationRow, notification_id))

    def save(self, n: Notification) -> None:
        with self._sessions.begin() as s:
            s.merge(_to_row(n))

    def due_for_retry(self, now: datetime) -> list[Notification]:
        with self._sessions() as s:
            rows = s.scalars(select(NotificationRow).where(
                NotificationRow.status == Status.RETRYING.value,
                NotificationRow.next_retry_at <= now).order_by(NotificationRow.next_retry_at))
            return [_to_entity(r) for r in rows]

    def by_reference(self, reference: str) -> list[Notification]:
        with self._sessions() as s:
            rows = s.scalars(select(NotificationRow).where(
                NotificationRow.reference == reference).order_by(NotificationRow.created_at,
                                                                 NotificationRow.channel))
            return [_to_entity(r) for r in rows]
