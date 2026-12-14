from dataclasses import dataclass
from decimal import Decimal
from enum import Enum


class BillerOutcome(str, Enum):
    """Unified payment outcome returned by any biller adapter (FR-15)."""

    CONFIRMED = "CONFIRMED"
    ACCEPTED_ASYNC = "ACCEPTED_ASYNC"
    REFUSED = "REFUSED"
    UNKNOWN_TIMEOUT = "UNKNOWN_TIMEOUT"


@dataclass(frozen=True)
class BillerInquiryResult:
    """Standardized bill inquiry response independent of biller protocol (FR-8)."""

    biller_code: str
    service_type: str
    account_identifier: str
    bill_amount: Decimal
    customer_name: str | None = None
    due_date: str | None = None
    biller_inquiry_ref: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.bill_amount, Decimal):
            raise TypeError("bill_amount must be a Decimal instance")
        if self.bill_amount < Decimal("0.00"):
            raise ValueError("bill_amount cannot be negative")


@dataclass(frozen=True)
class BillerPaymentRequest:
    """Unified payment payload sent from PaymentService to BillerAdapterPort."""

    payment_ref: str
    biller_code: str
    service_type: str
    account_identifier: str
    amount: Decimal
    bill_amount: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.amount, Decimal) or not isinstance(
            self.bill_amount, Decimal
        ):
            raise TypeError("amount and bill_amount must be Decimal instances")
        if self.amount <= Decimal("0.00"):
            raise ValueError("amount must be greater than 0.00 EGP")


@dataclass(frozen=True)
class BillerPaymentResult:
    """Unified payment result hiding biller-specific fields and error codes."""

    outcome: BillerOutcome
    payment_ref: str
    biller_tx_id: str | None = None
    failure_reason: str | None = None