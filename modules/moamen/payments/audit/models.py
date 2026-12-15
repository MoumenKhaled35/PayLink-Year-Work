"""SQLAlchemy audit model and ORM-level append-only guards."""
"""Append-only SQLAlchemy adapter for the Payment Processing audit port."""
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID, uuid4

from sqlalchemy import DateTime, Numeric, String, Text, Uuid, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


class ImmutableError(Exception):
    """Raised when application code attempts to change an existing audit record."""


class AuditBase(DeclarativeBase):
    pass


class AuditLogRow(AuditBase):
    __tablename__ = "payment_audit_logs"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    actor_id: Mapped[Optional[UUID]] = mapped_column(Uuid(as_uuid=True), nullable=True)
    actor_role: Mapped[str] = mapped_column(String(20), nullable=False)
    action_type: Mapped[str] = mapped_column(String(50), index=True, nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2), nullable=True)
    old_value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    new_value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )


@event.listens_for(AuditLogRow, "before_update")
def _prevent_update(mapper, connection, target):
    raise ImmutableError("payment_audit_logs are immutable")


@event.listens_for(AuditLogRow, "before_delete")
def _prevent_delete(mapper, connection, target):
    raise ImmutableError("payment_audit_logs are immutable")

