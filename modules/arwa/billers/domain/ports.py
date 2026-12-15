from typing import Protocol, runtime_checkable

from modules.arwa.billers.domain.models import (
    BillerInquiryResult,
    BillerPaymentRequest,
    BillerPaymentResult,
)


@runtime_checkable
class BillerAdapterPort(Protocol):
    """Port interface isolating external biller protocols from core domain."""

    biller_code: str

    def inquire(
        self,
        account_identifier: str,
        service_type: str | None = None,
    ) -> BillerInquiryResult:
        """Query the biller for the current bill details before payment."""
        ...

    def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        """Submit a payment request using the unique PayLink payment_ref."""
        ...

    def query_status(self, payment_ref: str) -> BillerPaymentResult:
        """Re-query payment status for Unknown payments during retries (FR-13)."""
        ...
