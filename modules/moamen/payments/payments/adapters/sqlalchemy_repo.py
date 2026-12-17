"""SQLAlchemy/PostgreSQL repository adapter; domain entities remain framework-independent."""

from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    create_engine,
    select,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from modules.moamen.payments.payments.domain.entities import HistoryEntry, Payment
from modules.moamen.payments.payments.domain.ports import IdempotencyConflict
from modules.moamen.payments.payments.domain.states import PaymentState


class Base(DeclarativeBase):
    pass


class PaymentRow(Base):
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    reference: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    customer_id: Mapped[str] = mapped_column(String(36), index=True)
    agent_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    biller_service_id: Mapped[str] = mapped_column(String(64))
    account_identifier: Mapped[str] = mapped_column(String(80))
    bill_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    service_fee: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    state: Mapped[str] = mapped_column(String(20), index=True)
    failure_reason: Mapped[str] = mapped_column(String(255), default="")
    idempotency_key: Mapped[str] = mapped_column(String(100))
    fingerprint: Mapped[str] = mapped_column(String(64))
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    history: Mapped[list["PaymentHistoryRow"]] = relationship(
        back_populates="payment", cascade="all, delete-orphan", order_by="PaymentHistoryRow.id"
    )

    __table_args__ = (
        UniqueConstraint("customer_id", "idempotency_key", name="uq_payment_customer_idempotency"),
    )


class PaymentHistoryRow(Base):
    __tablename__ = "payment_state_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id", ondelete="RESTRICT"))
    old_state: Mapped[str | None] = mapped_column(String(20), nullable=True)
    new_state: Mapped[str] = mapped_column(String(20))
    event: Mapped[str] = mapped_column(String(50))
    reason: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payment: Mapped[PaymentRow] = relationship(back_populates="history")


class SQLAlchemyPaymentRepository:
    def __init__(self, database_url: str, create_tables: bool = True):
        self.engine = create_engine(database_url, pool_pre_ping=True)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        if create_tables:
            Base.metadata.create_all(self.engine)

    @staticmethod
    def _to_entity(row: PaymentRow) -> Payment:
        from uuid import UUID

        payment = Payment(
            reference=row.reference,
            customer_id=UUID(row.customer_id),
            agent_id=UUID(row.agent_id) if row.agent_id else None,
            biller_service_id=row.biller_service_id,
            account_identifier=row.account_identifier,
            bill_amount=row.bill_amount,
            service_fee=row.service_fee,
            total_amount=row.total_amount,
            idempotency_key=row.idempotency_key,
            fingerprint=row.fingerprint,
            state=PaymentState(row.state),
            failure_reason=row.failure_reason,
            retry_count=row.retry_count,
        )
        payment.history = [
            HistoryEntry(
                PaymentState(item.old_state) if item.old_state else None,
                PaymentState(item.new_state),
                item.event,
                item.reason,
                item.created_at,
            )
            for item in row.history
        ]
        payment._persisted = len(payment.history)
        return payment

    def create_if_absent(self, payment: Payment) -> tuple[Payment, bool]:
        try:
            with self.sessions.begin() as session:
                row = PaymentRow(
                    reference=payment.reference,
                    customer_id=str(payment.customer_id),
                    agent_id=str(payment.agent_id) if payment.agent_id else None,
                    biller_service_id=payment.biller_service_id,
                    account_identifier=payment.account_identifier,
                    bill_amount=payment.bill_amount,
                    service_fee=payment.service_fee,
                    total_amount=payment.total_amount,
                    state=payment.state.value,
                    failure_reason=payment.failure_reason,
                    idempotency_key=payment.idempotency_key,
                    fingerprint=payment.fingerprint,
                    retry_count=payment.retry_count,
                    history=[
                        PaymentHistoryRow(
                            old_state=h.old_state.value if h.old_state else None,
                            new_state=h.new_state.value,
                            event=h.event,
                            reason=h.reason,
                            created_at=h.at,
                        )
                        for h in payment.history
                    ],
                )
                session.add(row)
            return payment, True
        except IntegrityError:
            with self.sessions() as session:
                row = session.scalar(
                    select(PaymentRow).where(
                        PaymentRow.customer_id == str(payment.customer_id),
                        PaymentRow.idempotency_key == payment.idempotency_key,
                    )
                )
                if row is None:
                    raise
                existing = self._to_entity(row)
                if existing.fingerprint != payment.fingerprint:
                    raise IdempotencyConflict(
                        "idempotency key reused with different request"
                    ) from None
                return existing, False

    @contextmanager
    def locked(self, reference: str):
        with self.sessions.begin() as session:
            row = session.scalar(
                select(PaymentRow).where(PaymentRow.reference == reference).with_for_update()
            )
            if row is None:
                raise KeyError(reference)
            payment = self._to_entity(row)
            yield payment
            row.state = payment.state.value
            row.failure_reason = payment.failure_reason
            row.retry_count = payment.retry_count
            for entry in payment.history[getattr(payment, "_persisted", 0) :]:
                row.history.append(
                    PaymentHistoryRow(
                        old_state=entry.old_state.value if entry.old_state else None,
                        new_state=entry.new_state.value,
                        event=entry.event,
                        reason=entry.reason,
                        created_at=entry.at,
                    )
                )

    def get(self, reference: str) -> Payment:
        with self.sessions() as session:
            row = session.scalar(select(PaymentRow).where(PaymentRow.reference == reference))
            if row is None:
                raise KeyError(reference)
            return self._to_entity(row)
