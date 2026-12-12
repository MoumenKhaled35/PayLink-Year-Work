from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Optional, Protocol

from reconciliation.domain.models import Discrepancy


@dataclass(frozen=True)
class PaymentSnapshot:
    reference: str
    state: str                       # PaymentState value: "Unknown", "Completed", ...
    bill_amount: Decimal
    biller_service_id: str
    unknown_since: Optional[datetime] = None


class PaymentGatewayPort(Protocol):
    """How reconciliation sees Payment Processing. It never edits payments directly: state
    changes go through the payment service so the state machine and the audit log stay in charge."""

    def find(self, reference: str) -> Optional[PaymentSnapshot]: ...

    def unknown_payments(self, biller: str, unknown_before: datetime) -> list[PaymentSnapshot]: ...

    def confirm_paid(self, reference: str) -> str:
        """Unknown/SentToBiller -> Completed. Returns the resulting state."""

    def confirm_failed(self, reference: str, reason: str) -> str:
        """Unknown/SentToBiller -> Failed -> Refunded. Returns the resulting state."""


class AlertSinkPort(Protocol):
    def raise_alert(self, discrepancy: Discrepancy) -> None: ...
