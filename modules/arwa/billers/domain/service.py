import hmac
import logging
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

from modules.arwa.billers.domain.factory import BillerAdapterFactory
from modules.arwa.billers.domain.models import (
    BillerInquiryResult,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPaymentResult,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BillerIntegrationConfig:
    """Configuration values from Section 2.6 & A-10 (never hard-coded in logic)."""

    biller_timeout_seconds: float = 10.0
    max_retries: int = 3
    retry_delays_minutes: tuple[int, ...] = (1, 5, 15)
    topupnet_callback_secret: str = "topupnet-secret-key"
    biller_adapter_map: dict[str, str] = field(
        default_factory=lambda: {
            "ELECTROCO": "electroco",
            "AQUACO": "aquaco",
            "TOPUPNET": "topupnet",
        }
    )


@dataclass
class TrackedPaymentRecord:
    """Minimal payment projection needed for timeout, retry, and callback handling."""

    payment_ref: str
    biller_code: str
    amount: Decimal
    state: str  # Initiated, FundsHeld, SentToBiller, Unknown, Completed, Failed, Refunded
    retry_count: int = 0
    biller_tx_id: str | None = None
    failure_reason: str | None = None
    waiting_for_reconciliation: bool = False
    discrepancies: list[str] = field(default_factory=list)


class PaymentStateSinkPort(Protocol):
    """Decouples BillerIntegrationService from PaymentService / DB storage."""

    def get_payment(self, payment_ref: str) -> TrackedPaymentRecord | None: ...

    def mark_sent_to_biller(self, payment_ref: str) -> None: ...

    def mark_completed(
        self, payment_ref: str, biller_tx_id: str | None = None
    ) -> None: ...

    def mark_failed_and_refunded(self, payment_ref: str, reason: str) -> None: ...

    def mark_unknown_timeout(self, payment_ref: str) -> None: ...

    def record_retry_attempt(
        self,
        payment_ref: str,
        retry_count: int,
        waiting_for_reconciliation: bool = False,
    ) -> None: ...

    def flag_discrepancy(self, payment_ref: str, code: str, details: str) -> None: ...


class InMemoryPaymentStateSink:
    """Standalone in-memory sink for isolated unit tests and router defaults."""

    def __init__(self) -> None:
        self.records: dict[str, TrackedPaymentRecord] = {}
        self.notifications_sent: list[dict[str, str]] = []

    def seed(self, record: TrackedPaymentRecord) -> None:
        self.records[record.payment_ref] = record

    def get_payment(self, payment_ref: str) -> TrackedPaymentRecord | None:
        return self.records.get(payment_ref)

    def mark_sent_to_biller(self, payment_ref: str) -> None:
        rec = self.records[payment_ref]
        rec.state = "SentToBiller"

    def mark_completed(
        self, payment_ref: str, biller_tx_id: str | None = None
    ) -> None:
        rec = self.records[payment_ref]
        rec.state = "Completed"
        rec.biller_tx_id = biller_tx_id or rec.biller_tx_id
        rec.waiting_for_reconciliation = False
        self.notifications_sent.append(
            {"payment_ref": payment_ref, "type": "COMPLETED"}
        )

    def mark_failed_and_refunded(self, payment_ref: str, reason: str) -> None:
        rec = self.records[payment_ref]
        # Enforces SentToBiller/Unknown -> Failed -> Refunded (FR-11 / FR-12)
        rec.state = "Failed"
        rec.failure_reason = reason
        rec.state = "Refunded"
        rec.waiting_for_reconciliation = False
        self.notifications_sent.append(
            {"payment_ref": payment_ref, "type": "FAILED_REFUNDED", "reason": reason}
        )

    def mark_unknown_timeout(self, payment_ref: str) -> None:
        rec = self.records[payment_ref]
        # Funds remain HELD; never auto-refunded from Unknown (Section 2.5)
        rec.state = "Unknown"
        rec.failure_reason = "BILLER_TIMEOUT"

    def record_retry_attempt(
        self,
        payment_ref: str,
        retry_count: int,
        waiting_for_reconciliation: bool = False,
    ) -> None:
        rec = self.records[payment_ref]
        rec.retry_count = retry_count
        rec.waiting_for_reconciliation = waiting_for_reconciliation

    def flag_discrepancy(self, payment_ref: str, code: str, details: str) -> None:
        rec = self.records[payment_ref]
        rec.discrepancies.append(f"{code}: {details}")


@dataclass(frozen=True)
class BillerDispatchResponse:
    payment_ref: str
    state: str
    message: str
    biller_tx_id: str | None = None
    failure_reason: str | None = None


@dataclass(frozen=True)
class RetryEvaluationResult:
    payment_ref: str
    state: str
    retry_count: int
    next_retry_in_minutes: int | None
    waiting_for_reconciliation: bool
    message: str


@dataclass(frozen=True)
class TopUpNetCallbackPayload:
    payment_ref: str
    status: str  # "success" or "failed"
    biller_tx_id: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class CallbackHandlingResult:
    payment_ref: str
    action: str  # COMPLETED, REFUNDED, IGNORED_DUPLICATE, CONFLICT_FLAGGED
    state: str
    message: str


class UnauthorizedCallbackError(Exception):
    """Raised when X-Callback-Secret is missing or invalid."""


class UnknownPaymentReferenceError(Exception):
    """Raised when a callback or retry references an unknown payment_ref."""


class BillerIntegrationService:
    """Orchestrates biller inquiries, timeouts, retries, and async callbacks."""

    def __init__(
        self,
        factory: BillerAdapterFactory,
        sink: PaymentStateSinkPort,
        config: BillerIntegrationConfig | None = None,
        adapter_kwargs: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self.factory = factory
        self.sink = sink
        self.config = config or BillerIntegrationConfig()
        self.adapter_kwargs = adapter_kwargs or {}

    def _get_adapter(self, biller_code: str):
        normalized_code = biller_code.strip().upper()
        adapter_key = self.config.biller_adapter_map.get(
            normalized_code, normalized_code.lower()
        )
        kwargs = {
            "timeout": self.config.biller_timeout_seconds,
            **self.adapter_kwargs.get(normalized_code, {}),
        }
        return self.factory.create(adapter_key, **kwargs)

    def inquire_bill(
        self,
        biller_code: str,
        account_identifier: str,
        service_type: str | None = None,
    ) -> BillerInquiryResult:
        adapter = self._get_adapter(biller_code)
        return adapter.inquire(account_identifier, service_type=service_type)

    def dispatch_payment(
        self, request: BillerPaymentRequest
    ) -> BillerDispatchResponse:
        """Send held payment to biller with 10s timeout protection (Hard Case #2)."""
        self.sink.mark_sent_to_biller(request.payment_ref)
        adapter = self._get_adapter(request.biller_code)
        result: BillerPaymentResult = adapter.pay(request)

        if result.outcome == BillerOutcome.CONFIRMED:
            self.sink.mark_completed(request.payment_ref, result.biller_tx_id)
            return BillerDispatchResponse(
                payment_ref=request.payment_ref,
                state="Completed",
                message="Payment completed successfully",
                biller_tx_id=result.biller_tx_id,
            )

        if result.outcome == BillerOutcome.ACCEPTED_ASYNC:
            return BillerDispatchResponse(
                payment_ref=request.payment_ref,
                state="SentToBiller",
                message="Payment accepted by biller and awaiting confirmation",
                biller_tx_id=result.biller_tx_id,
            )

        if result.outcome == BillerOutcome.REFUSED:
            reason = result.failure_reason or "BILLER_REFUSED"
            self.sink.mark_failed_and_refunded(request.payment_ref, reason)
            return BillerDispatchResponse(
                payment_ref=request.payment_ref,
                state="Refunded",
                message=f"Payment failed ({reason}); held funds released",
                failure_reason=reason,
            )

        # Hard Case #2: Biller timeout -> Unknown, money stays HELD
        self.sink.mark_unknown_timeout(request.payment_ref)
        return BillerDispatchResponse(
            payment_ref=request.payment_ref,
            state="Unknown",
            message="Payment is being processed",
            failure_reason="BILLER_TIMEOUT",
        )

    def retry_unknown_payment(self, payment_ref: str) -> RetryEvaluationResult:
        """Re-query an Unknown payment up to 3 times (1, 5, 15 min) using original ref."""
        record = self.sink.get_payment(payment_ref)
        if record is None:
            raise UnknownPaymentReferenceError(f"Payment not found: {payment_ref}")

        if record.state != "Unknown":
            return RetryEvaluationResult(
                payment_ref=payment_ref,
                state=record.state,
                retry_count=record.retry_count,
                next_retry_in_minutes=None,
                waiting_for_reconciliation=False,
                message=f"No retry needed; payment is already {record.state}",
            )

        if record.retry_count >= self.config.max_retries:
            self.sink.record_retry_attempt(
                payment_ref,
                retry_count=record.retry_count,
                waiting_for_reconciliation=True,
            )
            return RetryEvaluationResult(
                payment_ref=payment_ref,
                state="Unknown",
                retry_count=record.retry_count,
                next_retry_in_minutes=None,
                waiting_for_reconciliation=True,
                message="Max retries reached; awaiting nightly reconciliation",
            )

        attempt_number = record.retry_count + 1
        adapter = self._get_adapter(record.biller_code)
        # Re-queries with the exact same payment_ref so biller cannot double-charge
        result = adapter.query_status(payment_ref)

        if result.outcome == BillerOutcome.CONFIRMED:
            self.sink.record_retry_attempt(payment_ref, retry_count=attempt_number)
            self.sink.mark_completed(payment_ref, result.biller_tx_id)
            return RetryEvaluationResult(
                payment_ref=payment_ref,
                state="Completed",
                retry_count=attempt_number,
                next_retry_in_minutes=None,
                waiting_for_reconciliation=False,
                message="Payment confirmed on status re-query",
            )

        if result.outcome == BillerOutcome.REFUSED:
            reason = result.failure_reason or "BILLER_REFUSED"
            self.sink.record_retry_attempt(payment_ref, retry_count=attempt_number)
            self.sink.mark_failed_and_refunded(payment_ref, reason)
            return RetryEvaluationResult(
                payment_ref=payment_ref,
                state="Refunded",
                retry_count=attempt_number,
                next_retry_in_minutes=None,
                waiting_for_reconciliation=False,
                message=f"Payment refused on re-query ({reason}); hold released",
            )

        exhausted = attempt_number >= self.config.max_retries
        next_delay = (
            None
            if exhausted
            else self.config.retry_delays_minutes[
                min(attempt_number, len(self.config.retry_delays_minutes) - 1)
            ]
        )
        self.sink.record_retry_attempt(
            payment_ref,
            retry_count=attempt_number,
            waiting_for_reconciliation=exhausted,
        )
        return RetryEvaluationResult(
            payment_ref=payment_ref,
            state="Unknown",
            retry_count=attempt_number,
            next_retry_in_minutes=next_delay,
            waiting_for_reconciliation=exhausted,
            message=(
                "Max retries reached; awaiting nightly reconciliation"
                if exhausted
                else f"Still Unknown; next re-query scheduled in {next_delay} min"
            ),
        )

    def handle_topupnet_callback(
        self,
        payload: TopUpNetCallbackPayload,
        provided_secret: str | None,
    ) -> CallbackHandlingResult:
        """Process asynchronous TopUpNet webhook with secret check and deduplication."""
        expected_secret = self.config.topupnet_callback_secret
        if not provided_secret or not hmac.compare_digest(
            provided_secret, expected_secret
        ):
            logger.warning(
                "Rejected TopUpNet callback with invalid secret for ref=%s",
                payload.payment_ref,
            )
            raise UnauthorizedCallbackError("Invalid callback secret")

        record = self.sink.get_payment(payload.payment_ref)
        if record is None:
            logger.warning(
                "Received TopUpNet callback for unknown payment_ref=%s",
                payload.payment_ref,
            )
            raise UnknownPaymentReferenceError(
                f"Unknown payment_ref: {payload.payment_ref}"
            )

        normalized_status = payload.status.strip().lower()

        # Hard Case #6: Duplicate "success" callback on an already Completed payment
        if record.state == "Completed" and normalized_status == "success":
            logger.info(
                "Duplicate TopUpNet success callback ignored for payment_ref=%s",
                payload.payment_ref,
            )
            return CallbackHandlingResult(
                payment_ref=payload.payment_ref,
                action="IGNORED_DUPLICATE",
                state="Completed",
                message="Duplicate success callback ignored and logged",
            )

        # US-14 criterion 6: Conflicting callback on an already final state
        if record.state in {"Completed", "Refunded", "Rejected"}:
            details = (
                f"Received callback '{normalized_status}' while payment is final "
                f"in state '{record.state}'"
            )
            logger.error(
                "CRITICAL_DISCREPANCY for payment_ref=%s: %s",
                payload.payment_ref,
                details,
            )
            self.sink.flag_discrepancy(
                payload.payment_ref, "CRITICAL_DISCREPANCY", details
            )
            return CallbackHandlingResult(
                payment_ref=payload.payment_ref,
                action="CONFLICT_FLAGGED",
                state=record.state,
                message="Callback conflicts with final state; flagged for support",
            )

        # Valid transitions from SentToBiller or Unknown (US-14 criteria 1, 2, 4)
        if normalized_status == "success":
            self.sink.mark_completed(payload.payment_ref, payload.biller_tx_id)
            return CallbackHandlingResult(
                payment_ref=payload.payment_ref,
                action="COMPLETED",
                state="Completed",
                message="Payment completed via TopUpNet callback",
            )

        if normalized_status == "failed":
            reason = payload.reason or "TOPUP_FAILED"
            self.sink.mark_failed_and_refunded(payload.payment_ref, reason)
            return CallbackHandlingResult(
                payment_ref=payload.payment_ref,
                action="REFUNDED",
                state="Refunded",
                message=f"Payment failed ({reason}); held funds released",
            )

        raise ValueError(f"Unsupported TopUpNet callback status: {payload.status}")