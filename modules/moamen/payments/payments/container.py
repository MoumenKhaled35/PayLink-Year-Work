"""Composition root for the Payment Processing module."""

import os

from modules.moamen.payments.audit.adapter import SQLAlchemyAuditAdapter
from modules.moamen.payments.payments.adapters.fakes import (
    FakeAudit,
    FakeBiller,
    FakeEvents,
    FakeFees,
    FakeFraud,
    FakeScheduler,
    FakeWallet,
)
from modules.moamen.payments.payments.adapters.memory_repo import MemoryPaymentRepository
from modules.moamen.payments.payments.adapters.sqlalchemy_repo import SQLAlchemyPaymentRepository
from modules.moamen.payments.payments.domain.service import PaymentService


def build_payment_service() -> PaymentService:
    wallet = FakeWallet()
    database_url = os.environ.get("DATABASE_URL")
    repository = (
        SQLAlchemyPaymentRepository(database_url) if database_url else MemoryPaymentRepository()
    )
    audit = SQLAlchemyAuditAdapter(database_url) if database_url else FakeAudit()

    return PaymentService(
        repo=repository,
        wallet=wallet,
        fees=FakeFees(),
        fraud=FakeFraud(),
        billers=lambda _service_id: FakeBiller(wallet, "approve"),
        audit=audit,
        events=FakeEvents(),
        scheduler=FakeScheduler(),
    )


_service = None


def payment_service() -> PaymentService:
    global _service
    if _service is None:
        _service = build_payment_service()
    return _service


def set_payment_service(service: PaymentService | None) -> None:
    """Install the integrated PaymentService (used by app/integration.py and tests)."""
    global _service
    _service = service
