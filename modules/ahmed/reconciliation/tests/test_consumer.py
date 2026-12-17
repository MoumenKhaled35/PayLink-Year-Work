import json
import logging
import tempfile
import unittest
from pathlib import Path

from broker.events import CRITICAL_DISCREPANCY, SETTLEMENT_FILE_RECEIVED, Event
from broker.in_process import InProcessEventBus
from modules.moamen.payments.payments.domain.states import PaymentState as S
from reconciliation.adapters.alerts import CompositeAlertSink, EventAlertSink, LogAlertSink
from reconciliation.adapters.report_store import FileReportStore
from reconciliation.consumer import SettlementFileHandler, SettlementInbox, handlers_for
from reconciliation.tests.helpers import BILLER, TOMORROW, Env

DAY = TOMORROW.strftime("%Y%m%d")
HEADER = "reference,amount,status,settled_at\n"


def write(directory, body, biller=BILLER, day=DAY):
    path = Path(directory) / f"settlement_{biller}_{day}.csv"
    path.write_text(HEADER + body)
    return path


def received(path):
    return Event(SETTLEMENT_FILE_RECEIVED, {"path": str(path), "biller": BILLER,
                                            "date": TOMORROW.isoformat()})


class HandlerTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.store = FileReportStore(Path(self.dir.name) / "reports")

    def test_file_event_reconciles_and_writes_a_json_report(self):
        e = Env()
        p = e.unknown()
        path = write(self.dir.name, f"{p.reference},350.00,PAID,2026-12-11T20:00:00\n")
        SettlementFileHandler(e.service, self.store)(received(path))
        self.assertEqual(e.state(p), S.COMPLETED)
        report = json.loads(next((Path(self.dir.name) / "reports").glob("*.json")).read_text())
        self.assertEqual((report["biller"], report["resolved_completed"], report["status"]),
                         (BILLER, 1, "RECONCILED"))

    def test_same_file_delivered_twice_is_processed_once(self):
        e = Env()
        p = e.refunded()
        path = write(self.dir.name, f"{p.reference},350.00,PAID\n")
        handler = SettlementFileHandler(e.service, self.store)
        handler(received(path))
        handler(received(path))
        self.assertEqual(len(e.alerts.raised), 1)                  # one CRITICAL alert, not two

    def test_a_corrected_file_for_the_same_day_is_processed_again(self):
        e = Env()
        p = e.refunded()
        path = write(self.dir.name, f"{p.reference},350.00,PAID\n")
        handler = SettlementFileHandler(e.service, self.store)
        handler(received(path))
        path.write_text(HEADER + f"{p.reference},350.00,FAILED\n")
        handler(received(path))
        self.assertEqual(len(e.alerts.raised), 1)                  # second version is consistent
        self.assertEqual(len(list((Path(self.dir.name) / "reports").glob("*.json"))), 2)

    def test_unreadable_file_is_recorded_as_rejected_and_touches_no_payment(self):
        e = Env()
        p = e.unknown()
        path = Path(self.dir.name) / f"settlement_{BILLER}_{DAY}.csv"
        path.write_text("reference,amount\nPAY-1,10.00\n")         # status column missing
        SettlementFileHandler(e.service, self.store)(received(path))   # must not raise
        self.assertEqual(e.state(p), S.UNKNOWN)
        report = json.loads(next((Path(self.dir.name) / "reports").glob("*.json")).read_text())
        self.assertEqual(report["status"], "REJECTED")
        self.assertIn("status", report["reason"])

    def test_missing_file_raises_so_the_broker_retries_later(self):
        e = Env()
        with self.assertRaises(FileNotFoundError):
            SettlementFileHandler(e.service, self.store)(received(Path(self.dir.name) / "nope.csv"))

    def test_handlers_for_maps_the_settlement_event(self):
        e = Env()
        handler = SettlementFileHandler(e.service, self.store)
        self.assertEqual(list(handlers_for(handler)), [SETTLEMENT_FILE_RECEIVED])


class InboxAndAlertsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.inbox_dir = Path(self.dir.name) / "inbox"
        self.inbox_dir.mkdir()
        self.store = FileReportStore(Path(self.dir.name) / "reports")

    def test_inbox_publishes_one_event_per_new_settlement_file(self):
        bus, seen = InProcessEventBus(), []
        bus.subscribe(SETTLEMENT_FILE_RECEIVED, seen.append)
        write(self.inbox_dir, "PAY-1,10.00,PAID\n")
        (self.inbox_dir / "notes.txt").write_text("ignore me")
        inbox = SettlementInbox(self.inbox_dir, self.store, bus)
        self.assertEqual(inbox.scan_and_publish(), 1)
        self.assertEqual(inbox.scan_and_publish(), 0)               # already announced
        self.assertEqual(seen[0].payload["biller"], BILLER)
        self.assertEqual(seen[0].payload["date"], TOMORROW.isoformat())

    def test_processed_files_are_not_announced_again_after_a_restart(self):
        e = Env()
        bus = InProcessEventBus()
        path = write(self.inbox_dir, "PAY-NOPE,10.00,PAID\n")
        SettlementFileHandler(e.service, self.store)(received(path))
        seen = []
        bus.subscribe(SETTLEMENT_FILE_RECEIVED, seen.append)
        self.assertEqual(SettlementInbox(self.inbox_dir, self.store, bus).scan_and_publish(), 0)

    def test_hard_case_7_end_to_end_through_events(self):
        """Inbox -> event -> reconciliation -> CRITICAL_DISCREPANCY event, payment untouched."""
        e = Env()
        bus, alerts = InProcessEventBus(), []
        bus.subscribe(CRITICAL_DISCREPANCY, alerts.append)
        e.service.alerts = CompositeAlertSink(EventAlertSink(bus), e.alerts)
        handler = SettlementFileHandler(e.service, self.store)
        for name, fn in handlers_for(handler).items():
            bus.subscribe(name, fn)
        p = e.refunded()
        write(self.inbox_dir, f"{p.reference},350.00,PAID\n")
        SettlementInbox(self.inbox_dir, self.store, bus).scan_and_publish()
        self.assertEqual(e.state(p), S.REFUNDED)
        self.assertEqual(len(alerts), 1)
        self.assertEqual((alerts[0].payload["kind"], alerts[0].payload["reference"]),
                         ("CRITICAL_DISCREPANCY", p.reference))

    def test_log_sink_writes_a_critical_log_line_with_the_reference(self):
        e = Env()
        p = e.refunded()
        e.service.alerts = LogAlertSink()
        with self.assertLogs("paylink.reconciliation", level=logging.CRITICAL) as logs:
            from reconciliation.tests.helpers import line, settlement
            e.service.reconcile(settlement(line(p, "PAID")))
        self.assertIn("CRITICAL_DISCREPANCY", logs.output[0])
        self.assertIn(p.reference, logs.output[0])
