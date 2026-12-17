from decimal import Decimal
from uuid import uuid4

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


def build(balance="1000.00", biller_answers=("approve",), fraud_reason=None):
    customer = uuid4()
    wallet = FakeWallet({customer: Decimal(balance)})
    biller = FakeBiller(wallet, *biller_answers)
    ctx = type("Ctx", (), {})()
    ctx.customer, ctx.wallet, ctx.biller = customer, wallet, biller
    ctx.repo, ctx.audit, ctx.events, ctx.scheduler = (
        InMemoryRepo(),
        FakeAudit(),
        FakeEvents(),
        FakeScheduler(),
    )
    ctx.service = PaymentService(
        ctx.repo,
        wallet,
        FakeFees(),
        FakeFraud(fraud_reason),
        lambda _id: biller,
        ctx.audit,
        ctx.events,
        ctx.scheduler,
    )
    return ctx


def request(customer, key="K1", amount="350.00", account="METER-1", agent=None):
    return PayRequest(customer, key, "electro-1", account, Decimal(amount), agent)
