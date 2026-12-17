from datetime import date, timedelta
from decimal import Decimal

from modules.moamen.payments.payments.adapters.fakes import (
    FakeAudit,
    FakeBiller,
    FakeEvents,
    FakeFees,
    FakeFraud,
    FakeScheduler,
    FakeWallet,
    InMemoryRepo,
)
from modules.moamen.payments.payments.domain.ports import PayRequest
from modules.moamen.payments.payments.domain.service import PaymentService
from modules.moamen.payments.payments.domain.states import PaymentState as S
from reconciliation.adapters.fakes import RecordingAlerts
from reconciliation.adapters.payments_adapter import PaymentServiceAdapter
from reconciliation.domain.models import SettlementFile, SettlementLine, SettlementStatus
from reconciliation.domain.service import ReconciliationService

BILLER = "electro-1"
# Cutoff still in the future: a payment made now is "before" it.
TOMORROW = date.today() + timedelta(days=1)
# Cutoff already passed: a payment made now is "after" it.
YESTERDAY = date.today() - timedelta(days=1)


class Env:
    """Real PaymentService (Moamen) with fakes + the reconciliation service on top of it."""

    def __init__(self, fraud_reason=None):
        from uuid import uuid4
        self.customer = uuid4()
        self.wallet = FakeWallet({self.customer: Decimal("100000.00")})
        self.biller = FakeBiller(self.wallet)
        self.repo, self.events, self.audit = InMemoryRepo(), FakeEvents(), FakeAudit()
        self.fraud = FakeFraud(fraud_reason)
        self.payments = PaymentService(self.repo, self.wallet, FakeFees(), self.fraud,
                                       lambda _id: self.biller, self.audit, self.events,
                                       FakeScheduler())
        self.alerts = RecordingAlerts()
        gateway = PaymentServiceAdapter(self.payments, unknown_refs=self._unknown_refs)
        self.service = ReconciliationService(gateway, self.alerts)
        self._n = 0

    def _unknown_refs(self, biller):
        return [r for r, p in self.repo._by_ref.items()
                if p.state == S.UNKNOWN and p.biller_service_id == biller]

    def pay(self, answer="approve", amount="350.00", biller_service_id=BILLER):
        """Make one payment; `answer` is what the biller says: approve / refuse:x / timeout."""
        self._n += 1
        self.biller.answers = [answer]
        req = PayRequest(self.customer, f"K{self._n}", biller_service_id, f"METER-{self._n}",
                         Decimal(amount))
        return self.payments.pay(req)

    def unknown(self, **kw):
        return self.pay("timeout", **kw)

    def refunded(self, **kw):
        return self.pay("refuse:biller said no", **kw)

    def completed(self, **kw):
        return self.pay("approve", **kw)

    def rejected(self):
        self.fraud.reason = "daily limit exceeded"
        try:
            return self.pay()
        finally:
            self.fraud.reason = None

    def state(self, payment):
        return self.repo.get(payment.reference).state

    def names(self):
        return [name for name, _ in self.events.published]


def line(payment_or_ref, status="PAID", amount="350.00"):
    ref = getattr(payment_or_ref, "reference", payment_or_ref)
    return SettlementLine(ref, Decimal(amount), SettlementStatus(status))


def settlement(*lines, biller=BILLER, day=TOMORROW, rejected=()):
    return SettlementFile(biller=biller, date=day, lines=tuple(lines),
                          rejected_lines=tuple(rejected))
