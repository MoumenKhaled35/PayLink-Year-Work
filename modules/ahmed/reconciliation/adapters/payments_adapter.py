"""Adapter from the reconciliation port to Moamen's PaymentService (the only file in this module
that knows his classes). Works with SQLAlchemy and in-memory repositories."""
from typing import Callable, Iterable, Optional

from modules.moamen.payments.payments.domain.ports import BillerResult, BillerStatus
from reconciliation.domain.ports import PaymentSnapshot


class PaymentServiceAdapter:
    def __init__(self, service, unknown_refs: Callable[[str], Iterable[str]],
                 not_found: tuple = (KeyError,), source: str = "settlement file"):
        self.service, self.unknown_refs = service, unknown_refs
        self.not_found, self.source = not_found, source

    def find(self, reference: str) -> Optional[PaymentSnapshot]:
        try:
            p = self.service.repo.get(reference)
        except self.not_found:
            return None
        unknown_since = next((h.at for h in reversed(p.history)
                              if h.new_state.value == "Unknown"), None)
        return PaymentSnapshot(p.reference, p.state.value, p.bill_amount, p.biller_service_id,
                               unknown_since)

    def unknown_payments(self, biller, unknown_before):
        found = (self.find(ref) for ref in self.unknown_refs(biller))
        return [s for s in found if s and s.state == "Unknown" and s.unknown_since
                and s.unknown_since <= unknown_before]

    def confirm_paid(self, reference: str) -> str:
        self.service.apply_biller_result(
            reference, BillerResult(BillerStatus.APPROVED), self.source)
        return self.find(reference).state

    def confirm_failed(self, reference: str, reason: str) -> str:
        self.service.apply_biller_result(
            reference, BillerResult(BillerStatus.REFUSED, reason), self.source)
        return self.find(reference).state