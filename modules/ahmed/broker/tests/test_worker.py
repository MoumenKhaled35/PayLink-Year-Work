import os
import tempfile
import time
import unittest

import fakeredis

from broker.events import PAYMENT_COMPLETED
from broker.redis_streams import RedisStreamsPublisher
from broker.worker import Worker, is_healthy


class WorkerTest(unittest.TestCase):
    def test_run_once_polls_runs_ticks_and_touches_the_heartbeat(self):
        with tempfile.TemporaryDirectory() as d:
            beat, calls = os.path.join(d, "beat"), []
            w = Worker(poll=lambda: calls.append("poll") or 2, ticks=[lambda: calls.append("tick")],
                       heartbeat_path=beat, sleep=lambda s: None)
            self.assertEqual(w.run_once(), 2)
            self.assertEqual(calls, ["poll", "tick"])
            self.assertTrue(is_healthy(beat, max_age_seconds=5))

    def test_broker_outage_does_not_kill_the_worker_and_it_backs_off(self):
        slept = []

        def poll():
            raise ConnectionError("redis down")

        w = Worker(poll=poll, ticks=[lambda: None], sleep=slept.append, error_backoff=3.0)
        self.assertEqual(w.run_once(), 0)
        self.assertEqual(slept, [3.0])

    def test_a_failing_tick_does_not_stop_the_other_ticks(self):
        ran = []

        def bad():
            raise RuntimeError("boom")

        w = Worker(poll=lambda: 0, ticks=[bad, lambda: ran.append("ok")], sleep=lambda s: None)
        w.run_once()
        self.assertEqual(ran, ["ok"])

    def test_health_is_false_when_the_file_is_missing_or_old(self):
        with tempfile.TemporaryDirectory() as d:
            beat = os.path.join(d, "beat")
            self.assertFalse(is_healthy(beat, 60))
            open(beat, "w").close()
            os.utime(beat, (time.time() - 120, time.time() - 120))
            self.assertFalse(is_healthy(beat, 60))

    def test_stop_ends_run_forever(self):
        w = Worker(poll=lambda: 0, sleep=lambda s: None)
        w.run_once = lambda: w.stop() or 0
        w.run_forever(install_signal_handlers=False)       # returns instead of looping


class NotificationsWorkerEndToEndTest(unittest.TestCase):
    def test_worker_built_from_env_delivers_a_payment_event_and_persists_it(self):
        from notifications.container import build_notifications_worker
        client = fakeredis.FakeRedis(decode_responses=True)
        with tempfile.TemporaryDirectory() as d:
            import json
            contacts = os.path.join(d, "contacts.json")
            customer = "11111111-1111-1111-1111-111111111111"
            with open(contacts, "w", encoding="utf-8") as fh:
                json.dump({customer: {"phone": "+201000000001", "locale": "ar"}}, fh)
            env = {"DATABASE_URL": f"sqlite:///{d}/n.db", "CONTACTS_FILE": contacts,
                   "HEARTBEAT_FILE": os.path.join(d, "beat")}
            worker, service = build_notifications_worker(env, client)
            try:
                RedisStreamsPublisher(client).publish(PAYMENT_COMPLETED, {
                    "reference": "PAY-2026-X", "customer_id": customer, "state": "Completed",
                    "total": "352.50", "reason": ""})
                worker.run_once()
                stored = service.repo.by_reference("PAY-2026-X")
                self.assertEqual([(n.channel.value, n.status.value) for n in stored],
                                 [("sms", "delivered")])      # log gateway, phone only
                self.assertTrue(is_healthy(env["HEARTBEAT_FILE"], 5))
            finally:
                service.repo.engine.dispose()
