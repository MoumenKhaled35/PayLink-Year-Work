import json
import os
import tempfile
import unittest
from pathlib import Path

import fakeredis

from broker.events import CRITICAL_DISCREPANCY
from broker.redis_streams import STREAM, RedisStreamsPublisher
from broker.worker import is_healthy
from reconciliation.container import build_reconciliation_worker
from reconciliation.tests.helpers import BILLER, TOMORROW, Env


class ReconciliationWorkerTest(unittest.TestCase):
    def test_worker_scans_inbox_consumes_its_own_event_and_alerts_on_hard_case_7(self):
        client = fakeredis.FakeRedis(decode_responses=True)
        e = Env()
        p = e.refunded()
        with tempfile.TemporaryDirectory() as d:
            inbox = Path(d) / "inbox"
            inbox.mkdir()
            (inbox / f"settlement_{BILLER}_{TOMORROW:%Y%m%d}.csv").write_text(
                f"reference,amount,status\n{p.reference},350.00,PAID\n")
            env = {"SETTLEMENT_INBOX": str(inbox), "REPORTS_DIR": str(Path(d) / "reports"),
                   "HEARTBEAT_FILE": os.path.join(d, "beat"), "MIN_IDLE_MS": "0"}
            worker, _ = build_reconciliation_worker(env, client, gateway=e.service.payments)
            worker.run_once()          # tick announces the file ...
            worker.run_once()          # ... next poll consumes the event
            report = json.loads(next((Path(d) / "reports").glob("*.json")).read_text())
            self.assertEqual((report["critical_count"], report["status"]), (1, "RECONCILED"))
            names = [f["name"] for _, f in client.xrange(STREAM)]
            self.assertIn(CRITICAL_DISCREPANCY, names)             # alert event on the broker
            self.assertTrue(is_healthy(env["HEARTBEAT_FILE"], 5))
            self.assertIsNotNone(RedisStreamsPublisher)
