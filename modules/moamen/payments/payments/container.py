"""Composition root: the only place that knows which adapter implements which port.
Replace the fakes with the teammates' real adapters (Wallet, Fees, Fraud, Biller factory, Broker) as they merge."""
from audit.adapter import DjangoAuditAdapter
from payments.adapters import fakes
from payments.adapters.django_repo import DjangoPaymentRepository
from payments.domain.service import PaymentService


def build_payment_service() -> PaymentService:
    wallet = fakes.FakeWallet()            # TODO Mohamed: accounts.wallet_adapter.DjangoWalletAdapter()
    return PaymentService(
        repo=DjangoPaymentRepository(), wallet=wallet,
        fees=fakes.FakeFees(),             # TODO Mohamed: fees.adapter.StrategyFeeAdapter()
        fraud=fakes.FakeFraud(),           # TODO Mohamed: fraud.adapter.FraudChainAdapter()
        billers=lambda _service_id: fakes.FakeBiller(wallet),  # TODO Arwa: billers.factory.get_adapter
        audit=DjangoAuditAdapter(),
        events=fakes.FakeEvents(),         # TODO Ahmed: broker publisher
        scheduler=fakes.FakeScheduler())   # TODO Arwa/Ahmed: Celery scheduler


_service = None


def payment_service() -> PaymentService:
    global _service
    _service = _service or build_payment_service()
    return _service
