"""Composition root wiring Mohamed, Moamen, Arwa, and Ahmed modules into one runtime."""

import os
import sys
import threading
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from modules.arwa.billers.domain.factory import BillerAdapterFactory
from modules.arwa.billers.domain.models import BillerOutcome, BillerPaymentRequest
from modules.arwa.billers.domain.service import (
    BillerIntegrationConfig,
    BillerIntegrationService,
    TrackedPaymentRecord,
)
from modules.moamen.payments.audit.adapter import SQLAlchemyAuditAdapter
from modules.moamen.payments.payments.adapters.sqlalchemy_repo import SQLAlchemyPaymentRepository
from modules.moamen.payments.payments.domain.ports import (
    BillerResult,
    BillerStatus,
    BillerTimeout,
)
from modules.moamen.payments.payments.domain.service import PaymentService
from modules.moamen.payments.payments.domain.states import Event, PaymentState
from modules.mohamed.accounts import AccountsWalletService
from modules.mohamed.fees import FeeCommissionService
from modules.mohamed.fraud import FraudCheckService
from modules.mohamed.models import (
    BillerRow,
    MohamedBase,
    canonical_biller_code,
    seed_defaults,
)

_DEFAULT_SERVICE_TYPES: dict[str, str] = {
    "ELECTROCO": "ELECTRICITY",
    "AQUACO": "WATER",
    "TOPUPNET": "MOBILE_TOPUP",
    "NETCO": "INTERNET",
}


def _build_event_bus(env: dict[str, str]):
    ahmed_dir = str(Path(__file__).resolve().parents[1] / "modules" / "ahmed")
    if ahmed_dir not in sys.path:
        sys.path.insert(0, ahmed_dir)
    from broker.publisher import build_publisher

    return build_publisher(env)


def _derive_db_urls(base_url: str, env: dict[str, str]) -> tuple[str, str, str]:
    accounts_url = env.get("ACCOUNTS_DATABASE_URL")
    payments_url = env.get("PAYMENTS_DATABASE_URL")
    audit_url = env.get("AUDIT_DATABASE_URL")

    if base_url.startswith("sqlite:///"):
        raw_path = base_url.removeprefix("sqlite:///")
        if raw_path and raw_path != ":memory:":
            p = Path(raw_path)
            if not accounts_url:
                accounts_url = f"sqlite:///{p.with_name(f'{p.stem}_accounts{p.suffix}').as_posix()}"
            if not payments_url:
                payments_url = f"sqlite:///{p.with_name(f'{p.stem}_payments{p.suffix}').as_posix()}"
            if not audit_url:
                audit_url = f"sqlite:///{p.with_name(f'{p.stem}_audit{p.suffix}').as_posix()}"

    return (
        accounts_url or base_url,
        payments_url or base_url,
        audit_url or base_url,
    )


@dataclass
class RecordingScheduler:
    """Thread-safe scheduler recording delayed commands for inspection or retry workers."""

    scheduled: list[tuple[object, int]] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def schedule(self, command: object, delay_seconds: int) -> None:
        with self._lock:
            self.scheduled.append((command, delay_seconds))


class ArwaToMoamenBillerAdapter:
    """Adapts Arwa's BillerAdapterPort to Moamen's PaymentService BillerAdapterPort."""

    def __init__(
        self,
        biller_service: BillerIntegrationService,
        biller_code: str,
        service_type: str,
    ) -> None:
        self._biller_service = biller_service
        self._biller_code = biller_code
        self._service_type = service_type

    def pay(self, reference: str, account_identifier: str, amount: Decimal) -> BillerResult:
        adapter = self._biller_service._get_adapter(self._biller_code)
        req = BillerPaymentRequest(
            payment_ref=reference,
            biller_code=self._biller_code,
            service_type=self._service_type,
            account_identifier=account_identifier,
            amount=amount,
            bill_amount=amount,
        )
        try:
            res = adapter.pay(req)
        except TimeoutError as exc:
            raise BillerTimeout(str(exc) or "BILLER_TIMEOUT") from exc
        return self._translate(res)

    def query(self, reference: str) -> BillerResult:
        adapter = self._biller_service._get_adapter(self._biller_code)
        try:
            res = adapter.query_status(reference)
        except TimeoutError as exc:
            raise BillerTimeout(str(exc) or "BILLER_TIMEOUT") from exc
        return self._translate(res)

    @staticmethod
    def _translate(res) -> BillerResult:
        if res.outcome == BillerOutcome.CONFIRMED:
            return BillerResult(BillerStatus.APPROVED, res.biller_tx_id or "")
        if res.outcome == BillerOutcome.ACCEPTED_ASYNC:
            return BillerResult(BillerStatus.ACCEPTED_ASYNC, res.biller_tx_id or "")
        if res.outcome == BillerOutcome.REFUSED:
            return BillerResult(BillerStatus.REFUSED, res.failure_reason or "biller refused")
        raise BillerTimeout(res.failure_reason or "BILLER_TIMEOUT")


class PaymentServiceSinkAdapter:
    """Implements Arwa's PaymentStateSinkPort on top of Moamen's PaymentService."""

    def __init__(self, service: PaymentService | None = None) -> None:
        self.service = service

    def get_payment(self, payment_ref: str) -> TrackedPaymentRecord | None:
        try:
            p = self.service.repo.get(payment_ref)
        except KeyError:
            return None
        return TrackedPaymentRecord(
            payment_ref=p.reference,
            biller_code=canonical_biller_code(p.biller_service_id),
            amount=p.bill_amount,
            state=p.state.value,
            retry_count=p.retry_count,
            failure_reason=p.failure_reason or None,
        )

    def mark_sent_to_biller(self, payment_ref: str) -> None:
        with self.service.repo.locked(payment_ref) as p:
            if p.state == PaymentState.FUNDS_HELD:
                p.apply(Event.REQUEST_SENT, "request sent to biller")

    def mark_completed(self, payment_ref: str, biller_tx_id: str | None = None) -> None:
        self.service.apply_biller_result(
            payment_ref,
            BillerResult(BillerStatus.APPROVED, biller_tx_id or "biller confirmation"),
            source="biller integration",
        )

    def mark_failed_and_refunded(self, payment_ref: str, reason: str) -> None:
        self.service.apply_biller_result(
            payment_ref,
            BillerResult(BillerStatus.REFUSED, reason),
            source="biller integration",
        )

    def mark_unknown_timeout(self, payment_ref: str) -> None:
        with self.service.repo.locked(payment_ref) as p:
            if p.state == PaymentState.SENT_TO_BILLER:
                p.apply(Event.TIMEOUT, "no answer within timeout")
                self.service.audit.record(
                    p.payer_id,
                    "system",
                    "PAYMENT_UNKNOWN",
                    p.reference,
                    None,
                    "biller timeout",
                )

    def record_retry_attempt(
        self,
        payment_ref: str,
        retry_count: int,
        waiting_for_reconciliation: bool = False,
    ) -> None:
        with self.service.repo.locked(payment_ref) as p:
            p.retry_count = retry_count
            if waiting_for_reconciliation:
                self.service.audit.record(
                    p.payer_id,
                    "system",
                    "AWAITING_RECONCILIATION",
                    p.reference,
                    None,
                    "max retries reached; awaiting nightly reconciliation",
                )

    def flag_discrepancy(self, payment_ref: str, code: str, details: str) -> None:
        self.service.audit.record(None, "system", code, payment_ref, None, details)
        self.service.events.publish(
            "CriticalDiscrepancyDetected",
            {"reference": payment_ref, "code": code, "details": details},
        )


@dataclass
class PayLinkRuntime:
    accounts_engine: Any
    accounts_sessions: sessionmaker
    accounts: AccountsWalletService
    fees: FeeCommissionService
    fraud: FraudCheckService
    repo: SQLAlchemyPaymentRepository
    audit: SQLAlchemyAuditAdapter
    events: Any
    scheduler: Any
    biller_service: BillerIntegrationService
    payments: PaymentService

    def dispose(self) -> None:
        for candidate in (
            self.accounts_engine,
            getattr(self.repo, "engine", None),
            getattr(self.audit, "engine", None),
            getattr(self.audit, "_engine", None),
        ):
            if candidate is not None:
                candidate.dispose()


def build_runtime(
    *,
    env: dict[str, str] | None = None,
    database_url: str | None = None,
    factory: BillerAdapterFactory | None = None,
    adapter_kwargs: dict[str, dict[str, Any]] | None = None,
    scheduler: Any = None,
) -> PayLinkRuntime:
    cfg_env = dict(os.environ if env is None else env)
    base_url = database_url or cfg_env.get("DATABASE_URL") or "sqlite:///paylink.db"
    accounts_url, payments_url, audit_url = _derive_db_urls(base_url, cfg_env)

    connect_args = {"check_same_thread": False} if accounts_url.startswith("sqlite") else {}
    accounts_engine = create_engine(accounts_url, connect_args=connect_args, pool_pre_ping=True)
    MohamedBase.metadata.create_all(accounts_engine)
    accounts_sessions = sessionmaker(bind=accounts_engine, expire_on_commit=False)
    seed_defaults(accounts_sessions)

    accounts = AccountsWalletService(accounts_sessions)
    fees = FeeCommissionService(accounts_sessions)
    fraud = FraudCheckService(accounts_sessions)

    repo = SQLAlchemyPaymentRepository(payments_url)
    audit = SQLAlchemyAuditAdapter(audit_url)
    events = _build_event_bus(cfg_env)
    sched = scheduler if scheduler is not None else RecordingScheduler()

    sink = PaymentServiceSinkAdapter()
    if adapter_kwargs is None and cfg_env.get("MOCK_BILLERS_URL"):
        mock_url = cfg_env["MOCK_BILLERS_URL"].rstrip("/")
        callback_url = cfg_env.get(
            "TOPUPNET_CALLBACK_URL", "http://api:8000/callbacks/topupnet"
        )
        adapter_kwargs = {
            "ELECTROCO": {"base_url": mock_url},
            "AQUACO": {"base_url": mock_url},
            "TOPUPNET": {"base_url": mock_url, "callback_url": callback_url},
        }
    biller_config = BillerIntegrationConfig(
        biller_timeout_seconds=float(cfg_env.get("BILLER_TIMEOUT_SECONDS", 10.0)),
        topupnet_callback_secret=cfg_env.get("TOPUPNET_CALLBACK_SECRET", "topupnet-secret-key"),
    )
    biller_service = BillerIntegrationService(
        factory=factory or BillerAdapterFactory(),
        sink=sink,
        config=biller_config,
        adapter_kwargs=adapter_kwargs,
    )

    def resolve_biller(biller_service_id: str) -> ArwaToMoamenBillerAdapter:
        code = canonical_biller_code(biller_service_id)
        with accounts_sessions() as session:
            row = session.get(BillerRow, code)
            service_type = (
                row.service_type if row is not None else _DEFAULT_SERVICE_TYPES.get(code, "UTILITY")
            )
        return ArwaToMoamenBillerAdapter(biller_service, code, service_type)

    payments = PaymentService(
        repo=repo,
        wallet=accounts,
        fees=fees,
        fraud=fraud,
        billers=resolve_biller,
        audit=audit,
        events=events,
        scheduler=sched,
    )
    sink.service = payments

    return PayLinkRuntime(
        accounts_engine=accounts_engine,
        accounts_sessions=accounts_sessions,
        accounts=accounts,
        fees=fees,
        fraud=fraud,
        repo=repo,
        audit=audit,
        events=events,
        scheduler=sched,
        biller_service=biller_service,
        payments=payments,
    )
