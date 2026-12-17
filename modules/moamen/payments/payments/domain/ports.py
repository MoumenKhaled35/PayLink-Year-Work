"""Ports for the hexagonal architecture and payment processing."""

from contextlib import AbstractContextManager
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Callable, Optional, Protocol
from uuid import UUID

from .entities import Payment


class ValidationError(Exception):
    pass


class IdempotencyConflict(Exception):
    """Same key reused with different request content (US-10)."""


class InsufficientFunds(Exception):
    pass


class BillerTimeout(Exception):
    """The biller gave no answer within the configured timeout."""


@dataclass(frozen=True)
class PayRequest:
    customer_id: UUID
    idempotency_key: str
    biller_service_id: str
    account_identifier: str
    bill_amount: Decimal
    agent_id: Optional[UUID] = None


class BillerStatus(str, Enum):
    APPROVED = "approved"
    REFUSED = "refused"
    ACCEPTED_ASYNC = "accepted_async"  # TopUpNet: final answer comes later by callback


@dataclass(frozen=True)
class BillerResult:
    status: BillerStatus
    reason: str = ""


class WalletPort(Protocol):
    def hold(self, payer_id: UUID, amount: Decimal, reference: str) -> None: ...
    def capture(
        self,
        payer_id: UUID,
        total: Decimal,
        fee: Decimal,
        reference: str,
        agent_id: Optional[UUID],
    ) -> None: ...
    def release(self, payer_id: UUID, amount: Decimal, reference: str) -> None: ...


class FeePort(Protocol):
    def quote(self, biller_service_id: str, amount: Decimal) -> Decimal: ...


class FraudPort(Protocol):
    def check(self, payer_id: UUID, total: Decimal) -> Optional[str]:
        """Return None when allowed, otherwise the human-readable rejection reason."""


class BillerAdapterPort(Protocol):
    def pay(self, reference: str, account_identifier: str, amount: Decimal) -> BillerResult: ...
    def query(self, reference: str) -> BillerResult: ...


class EventBusPort(Protocol):
    def publish(self, name: str, payload: dict) -> None: ...


class AuditPort(Protocol):
    def record(
        self,
        actor_id: Optional[UUID],
        actor_role: str,
        action_type: str,
        entity_id: str,
        amount: Optional[Decimal],
        reason: str,
    ) -> None: ...


class SchedulerPort(Protocol):
    def schedule(self, command: "object", delay_seconds: int) -> None: ...


class PaymentRepositoryPort(Protocol):
    def create_if_absent(self, payment: Payment) -> tuple[Payment, bool]:
        """Atomically returns (payment, created).

        Raises IdempotencyConflict when the same key has different content.
        """

    def locked(self, reference: str) -> AbstractContextManager:
        """Yield the Payment under an exclusive lock.

        Changes are saved when the context exits.
        """

    def get(self, reference: str) -> Payment: ...


BillerResolver = Callable[[str], BillerAdapterPort]  # Factory from the Biller Integration module
