"""Composition root of the reconciliation worker. Environment variables: REDIS_URL,
SETTLEMENT_INBOX, REPORTS_DIR, INBOX_SCAN_SECONDS, RECON_CUTOFF ("23:00", Cairo time),
HEARTBEAT_FILE, MAX_DELIVERIES, and DATABASE_URL for the payments PostgreSQL database."""
import time
from datetime import time as clock_time

from broker.redis_streams import RedisStreamsConsumer, RedisStreamsPublisher, redis_client
from broker.worker import DEFAULT_HEARTBEAT, Worker
from reconciliation.adapters.alerts import CompositeAlertSink, EventAlertSink, LogAlertSink
from reconciliation.adapters.payments_adapter import PaymentServiceAdapter
from reconciliation.adapters.report_store import FileReportStore
from reconciliation.consumer import SettlementFileHandler, SettlementInbox, handlers_for
from reconciliation.domain.service import ReconciliationConfig, ReconciliationService


def sqlalchemy_gateway(service=None) -> PaymentServiceAdapter:
    """Real adapter over the wired PaymentService (real wallet + events + SQLAlchemy DB)."""
    from sqlalchemy import select

    from modules.moamen.payments.payments.adapters.sqlalchemy_repo import (
        PaymentRow,
        SQLAlchemyPaymentRepository,
    )
    from modules.moamen.payments.payments.container import set_payment_service

    if service is None:
        from app.integration import build_runtime

        service = build_runtime().payments
        set_payment_service(service)

    svc = service
    repo = svc.repo

    def unknown_refs(biller: str) -> list[str]:
        if isinstance(repo, SQLAlchemyPaymentRepository):
            with repo.sessions() as session:
                stmt = select(PaymentRow.reference).where(
                    PaymentRow.state == "Unknown",
                    PaymentRow.biller_service_id == biller,
                )
                return list(session.scalars(stmt).all())
        return [
            p.reference
            for p in getattr(repo, "_by_ref", {}).values()
            if p.state.value == "Unknown" and p.biller_service_id == biller
        ]

    return PaymentServiceAdapter(svc, unknown_refs, not_found=(KeyError,))


def build_reconciliation_worker(env: dict, redis_client_=None, gateway=None):
    client = redis_client_ or redis_client(env["REDIS_URL"], timeout=None)
    publisher = RedisStreamsPublisher(client)
    hour, minute = (int(x) for x in env.get("RECON_CUTOFF", "23:00").split(":"))
    service = ReconciliationService(
        gateway or sqlalchemy_gateway(),
        CompositeAlertSink(LogAlertSink(), EventAlertSink(publisher)),
        ReconciliationConfig(cutoff_time=clock_time(hour, minute)),
    )
    store = FileReportStore(env.get("REPORTS_DIR", "/data/reports"))
    consumer = RedisStreamsConsumer(
        client,
        group="reconciliation",
        consumer=env.get("HOSTNAME", "reconciliation-1"),
        handlers=handlers_for(SettlementFileHandler(service, store)),
        max_deliveries=int(env.get("MAX_DELIVERIES", 5)),
        min_idle_ms=int(env.get("MIN_IDLE_MS", 30_000)),
        start_id=env.get("STREAM_START_ID", "0"),
    )
    consumer.ensure_group()
    inbox = SettlementInbox(
        env.get("SETTLEMENT_INBOX", "/data/settlement-inbox"), store, publisher
    )
    every, last = float(env.get("INBOX_SCAN_SECONDS", 30)), [None]

    def scan():  # announce new files at most every `every` seconds
        now = time.monotonic()
        if last[0] is None or now - last[0] >= every:
            last[0] = now
            inbox.scan_and_publish()

    worker = Worker(
        poll=lambda: consumer.poll_once(block_ms=1000),
        ticks=[scan],
        heartbeat_path=env.get("HEARTBEAT_FILE", DEFAULT_HEARTBEAT),
    )
    return worker, service
