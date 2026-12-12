"""Composition root of the reconciliation worker. Environment variables: REDIS_URL,
SETTLEMENT_INBOX, REPORTS_DIR, INBOX_SCAN_SECONDS, RECON_CUTOFF ("23:00", Cairo time),
HEARTBEAT_FILE, MAX_DELIVERIES, plus the Django/PostgreSQL settings of the payments module
(POSTGRES_HOST, POSTGRES_DB, POSTGRES_USER, POSTGRES_PASSWORD) when the real gateway is used."""
import os
import time
from datetime import time as clock_time

from broker.redis_streams import RedisStreamsConsumer, RedisStreamsPublisher, redis_client
from broker.worker import DEFAULT_HEARTBEAT, Worker
from reconciliation.adapters.alerts import CompositeAlertSink, EventAlertSink, LogAlertSink
from reconciliation.adapters.payments_adapter import PaymentServiceAdapter
from reconciliation.adapters.report_store import FileReportStore
from reconciliation.consumer import SettlementFileHandler, SettlementInbox, handlers_for
from reconciliation.domain.service import ReconciliationConfig, ReconciliationService


def django_gateway() -> PaymentServiceAdapter:
    """Real adapter over Moamen's PaymentService + PostgreSQL. Needs the payments module on the
    PYTHONPATH (the Docker image sets it)."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "paylink.settings")
    import django
    django.setup()
    from payments.container import payment_service
    from payments.models import PaymentModel

    def unknown_refs(biller):
        return list(PaymentModel.objects.filter(state="Unknown", biller_service_id=biller)
                    .values_list("reference", flat=True))

    return PaymentServiceAdapter(payment_service(), unknown_refs,
                                 not_found=(PaymentModel.DoesNotExist,))


def build_reconciliation_worker(env: dict, redis_client_=None, gateway=None):
    client = redis_client_ or redis_client(env["REDIS_URL"], timeout=None)
    publisher = RedisStreamsPublisher(client)
    hour, minute = (int(x) for x in env.get("RECON_CUTOFF", "23:00").split(":"))
    service = ReconciliationService(
        gateway or django_gateway(), CompositeAlertSink(LogAlertSink(), EventAlertSink(publisher)),
        ReconciliationConfig(cutoff_time=clock_time(hour, minute)))
    store = FileReportStore(env.get("REPORTS_DIR", "/data/reports"))
    consumer = RedisStreamsConsumer(
        client, group="reconciliation", consumer=env.get("HOSTNAME", "reconciliation-1"),
        handlers=handlers_for(SettlementFileHandler(service, store)),
        max_deliveries=int(env.get("MAX_DELIVERIES", 5)),
        min_idle_ms=int(env.get("MIN_IDLE_MS", 30_000)), start_id=env.get("STREAM_START_ID", "0"))
    consumer.ensure_group()
    inbox = SettlementInbox(env.get("SETTLEMENT_INBOX", "/data/settlement-inbox"), store, publisher)
    every, last = float(env.get("INBOX_SCAN_SECONDS", 30)), [None]

    def scan():                       # announce new files at most every `every` seconds
        now = time.monotonic()
        if last[0] is None or now - last[0] >= every:
            last[0] = now
            inbox.scan_and_publish()

    worker = Worker(poll=lambda: consumer.poll_once(block_ms=1000), ticks=[scan],
                    heartbeat_path=env.get("HEARTBEAT_FILE", DEFAULT_HEARTBEAT))
    return worker, service
