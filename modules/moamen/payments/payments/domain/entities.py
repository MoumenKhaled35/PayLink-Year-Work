from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID, uuid4

from .states import Event, PaymentState, state_of


@dataclass(frozen=True)
class HistoryEntry:
    old_state: Optional[PaymentState]
    new_state: PaymentState
    event: str
    reason: str
    at: datetime


@dataclass
class Payment:
    reference: str
    customer_id: UUID
    biller_service_id: str
    account_identifier: str
    bill_amount: Decimal
    idempotency_key: str
    fingerprint: str
    agent_id: Optional[UUID] = None
    service_fee: Decimal = Decimal("0.00")
    total_amount: Decimal = Decimal("0.00")
    state: PaymentState = PaymentState.INITIATED
    failure_reason: str = ""
    retry_count: int = 0
    history: list = field(default_factory=list)

    @property
    def payer_id(self) -> UUID:
        # Decision A-9: when an agent pays, the agent's wallet is charged.
        return self.agent_id or self.customer_id

    @property
    def is_final(self) -> bool:
        return state_of(self.state).is_final

    @staticmethod
    def new_reference() -> str:
        return f"PAY-{datetime.now(timezone.utc).year}-{uuid4().hex[:10].upper()}"

    def record_creation(self) -> None:
        self.history.append(
            HistoryEntry(None, self.state, "created", "payment created", datetime.now(timezone.utc))
        )

    def apply(self, event: Event, reason: str = "") -> HistoryEntry:
        """Move to the next state or raise InvalidTransition (state unchanged)."""
        new_state = state_of(self.state).next_state(event)
        entry = HistoryEntry(self.state, new_state, event.value, reason, datetime.now(timezone.utc))
        self.state = new_state
        if reason and new_state in (PaymentState.REJECTED, PaymentState.FAILED):
            self.failure_reason = reason
        self.history.append(entry)
        return entry
