import hashlib
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from .commands import RequeryBillerCommand, SendToBillerCommand
from .entities import Payment
from .ports import (
    BillerResolver,
    BillerResult,
    BillerStatus,
    BillerTimeout,
    InsufficientFunds,
    PayRequest,
    ValidationError,
)
from .states import Event, PaymentState

CENT = Decimal("0.01")


@dataclass(frozen=True)
class PaymentConfig:
    requery_delays_seconds: tuple = (60, 300, 900)  # 1, 5, 15 minutes (configuration, not code)


def fingerprint(req: PayRequest) -> str:
    amount = req.bill_amount.quantize(CENT, rounding=ROUND_HALF_UP)
    raw = "|".join(
        [req.biller_service_id, req.account_identifier, str(amount), str(req.agent_id or "")]
    )
    return hashlib.sha256(raw.encode()).hexdigest()


class PaymentService:
    """Orchestrates the steps of section 2.2. Talks to other modules only through ports."""

    def __init__(
        self,
        repo,
        wallet,
        fees,
        fraud,
        billers: BillerResolver,
        audit,
        events,
        scheduler,
        config: Optional[PaymentConfig] = None,
    ):
        self.repo, self.wallet, self.fees, self.fraud = repo, wallet, fees, fraud
        self.billers, self.audit, self.events, self.scheduler = billers, audit, events, scheduler
        self.config = config or PaymentConfig()

    # ---- entry point -------------------------------------------------------------------
    def pay(self, req: PayRequest) -> Payment:
        if not req.idempotency_key or not req.idempotency_key.strip():
            raise ValidationError("idempotency key is required")
        if req.bill_amount <= 0:
            raise ValidationError("bill amount must be positive")

        fee = self.fees.quote(req.biller_service_id, req.bill_amount)
        payment = Payment(
            reference=Payment.new_reference(),
            customer_id=req.customer_id,
            agent_id=req.agent_id,
            biller_service_id=req.biller_service_id,
            account_identifier=req.account_identifier,
            bill_amount=req.bill_amount,
            service_fee=fee,
            total_amount=req.bill_amount + fee,
            idempotency_key=req.idempotency_key,
            fingerprint=fingerprint(req),
        )
        payment.record_creation()

        payment, created = self.repo.create_if_absent(payment)  # raises IdempotencyConflict
        if not created:
            return payment  # hard case 1: first result, no side effects

        ref = payment.reference
        self._audit(payment, "PAYMENT_CREATED", "payment initiated")
        with self.repo.locked(ref) as p:
            reason = self.fraud.check(p.payer_id, p.total_amount)
            if reason:
                return self._reject(p, reason)
            try:
                self.wallet.hold(p.payer_id, p.total_amount, ref)  # hold BEFORE calling the biller
            except InsufficientFunds:
                return self._reject(p, "insufficient funds")
            p.apply(Event.CHECKS_PASSED, "funds held")
            self._audit(p, "FUNDS_HELD", "funds held before biller call", p.total_amount)

        SendToBillerCommand(self, ref).execute()
        return self.repo.get(ref)

    # ---- commands ---------------------------------------------------------------------
    def send_to_biller(self, reference: str) -> None:
        with self.repo.locked(reference) as p:
            if p.state != PaymentState.FUNDS_HELD:
                return
            p.apply(Event.REQUEST_SENT, "request sent to biller")
            args = (p.reference, p.account_identifier, p.bill_amount)
            adapter = self.billers(p.biller_service_id)
        try:
            result = adapter.pay(*args)  # outside the DB lock: a slow biller blocks no row
        except BillerTimeout:
            self._on_timeout(reference)
            return
        self.apply_biller_result(reference, result, source="biller response")

    def requery(self, reference: str, attempt: int) -> None:
        with self.repo.locked(reference) as p:
            if p.state != PaymentState.UNKNOWN:
                return
            p.retry_count = attempt
            adapter = self.billers(p.biller_service_id)
        try:
            result = adapter.query(reference)
        except BillerTimeout:
            result = None
        if result is not None and result.status != BillerStatus.ACCEPTED_ASYNC:
            self.apply_biller_result(reference, result, source=f"re-query {attempt}")
        elif attempt < len(self.config.requery_delays_seconds):
            self.scheduler.schedule(
                RequeryBillerCommand(self, reference, attempt + 1),
                self.config.requery_delays_seconds[attempt],
            )
        else:
            # Stay Unknown with funds held; only callback / settlement file may resolve it (A-13).
            with self.repo.locked(reference) as p:
                self._audit(p, "AWAITING_RECONCILIATION", "3 re-queries without answer")

    # ---- results from any source (response, re-query, callback, reconciliation) ---------
    def apply_biller_result(self, reference: str, result: BillerResult, source: str) -> Payment:
        with self.repo.locked(reference) as p:
            if p.state not in (PaymentState.SENT_TO_BILLER, PaymentState.UNKNOWN):
                # Duplicate callback, late answer, or conflict with a final state: change nothing.
                self._audit(
                    p,
                    "RESULT_IGNORED",
                    f"{result.status.value} from {source} ignored in {p.state.value}",
                )
                return p
            if result.status == BillerStatus.APPROVED:
                self.wallet.capture(
                    p.payer_id, p.total_amount, p.service_fee, p.reference, p.agent_id
                )
                p.apply(Event.BILLER_CONFIRMED, source)
                self._audit(p, "PAYMENT_COMPLETED", source, p.total_amount)
                self.events.publish("PaymentCompleted", self._payload(p))
            elif result.status == BillerStatus.REFUSED:
                p.apply(Event.BILLER_REFUSED, result.reason or "biller refused")
                self.wallet.release(p.payer_id, p.total_amount, p.reference)
                p.apply(Event.HOLD_RELEASED, "hold released to wallet")
                self._audit(p, "HOLD_RELEASED", p.failure_reason, p.total_amount)
                self.events.publish("PaymentFailed", self._payload(p))
            # ACCEPTED_ASYNC: nothing to do, the callback will resolve it.
            return p

    # ---- helpers ----------------------------------------------------------------------
    def _on_timeout(self, reference: str) -> None:
        with self.repo.locked(reference) as p:
            if p.state != PaymentState.SENT_TO_BILLER:
                return
            p.apply(Event.TIMEOUT, "no answer within timeout")  # money stays held
            self._audit(p, "PAYMENT_UNKNOWN", "biller timeout")
            self.events.publish("PaymentPending", self._payload(p))
        self.scheduler.schedule(
            RequeryBillerCommand(self, reference, 1), self.config.requery_delays_seconds[0]
        )

    def _reject(self, p: Payment, reason: str) -> Payment:
        p.apply(Event.CHECKS_FAILED, reason)
        self._audit(p, "PAYMENT_REJECTED", reason)
        self.events.publish("PaymentFailed", self._payload(p))
        return p

    def _audit(
        self, p: Payment, action: str, reason: str, amount: Optional[Decimal] = None
    ) -> None:
        self.audit.record(
            p.payer_id, "agent" if p.agent_id else "customer", action, p.reference, amount, reason
        )

    @staticmethod
    def _payload(p: Payment) -> dict:
        return {
            "reference": p.reference,
            "customer_id": str(p.customer_id),
            "state": p.state.value,
            "total": str(p.total_amount),
            "reason": p.failure_reason,
        }
