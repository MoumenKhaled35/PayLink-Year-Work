import unittest

import fakeredis

from broker.events import PAYMENT_COMPLETED, PAYMENT_PENDING, Event
from broker.redis_streams import DLQ, STREAM, RedisStreamsConsumer, RedisStreamsPublisher
from notifications.consumer import handlers_for
from notifications.tests.helpers import build, event


class Fixture:
    def __init__(self):
        self.client = fakeredis.FakeRedis(decode_responses=True)
        self.publisher = RedisStreamsPublisher(self.client)

    def consumer(self, group, handlers, **kw):
        c = RedisStreamsConsumer(self.client, group, "worker-1", handlers, min_idle_ms=0, **kw)
        c.ensure_group()
        return c

    def pending(self, group):
        return self.client.xpending(STREAM, group)["pending"]


class StreamsTest(unittest.TestCase):
    def test_published_event_reaches_the_handler_with_name_payload_and_id(self):
        f, got = Fixture(), []
        c = f.consumer("notifications", {PAYMENT_COMPLETED: got.append})
        f.publisher.publish(PAYMENT_COMPLETED, {"reference": "PAY-1", "total": "10.00"})
        self.assertEqual(c.poll_once(), 1)
        self.assertEqual([(e.name, e.payload) for e in got],
                         [(PAYMENT_COMPLETED, {"reference": "PAY-1", "total": "10.00"})])
        self.assertTrue(got[0].id)
        self.assertEqual(f.pending("notifications"), 0)            # acknowledged

    def test_each_consumer_group_gets_its_own_copy(self):
        f, a, b = Fixture(), [], []
        ca = f.consumer("notifications", {PAYMENT_COMPLETED: a.append})
        cb = f.consumer("reconciliation", {PAYMENT_COMPLETED: b.append})
        f.publisher.publish(PAYMENT_COMPLETED, {"reference": "PAY-1"})
        ca.poll_once()
        cb.poll_once()
        self.assertEqual((len(a), len(b)), (1, 1))

    def test_event_without_a_handler_is_acknowledged_and_skipped(self):
        f, got = Fixture(), []
        c = f.consumer("notifications", {PAYMENT_COMPLETED: got.append})
        f.publisher.publish(PAYMENT_PENDING, {"reference": "PAY-1"})
        c.poll_once()
        self.assertEqual((got, f.pending("notifications")), ([], 0))

    def test_failed_handler_leaves_the_message_pending_and_it_is_retried(self):
        f, attempts = Fixture(), []

        def flaky(e):
            attempts.append(e)
            if len(attempts) == 1:
                raise RuntimeError("database down")

        c = f.consumer("notifications", {PAYMENT_COMPLETED: flaky})
        f.publisher.publish(PAYMENT_COMPLETED, {"reference": "PAY-1"})
        c.poll_once()
        self.assertEqual(f.pending("notifications"), 1)             # not lost
        c.poll_once()                                               # reclaimed (min idle 0)
        self.assertEqual((len(attempts), f.pending("notifications")), (2, 0))

    def test_poison_message_goes_to_the_dead_letter_stream_after_max_deliveries(self):
        f = Fixture()

        def always_fails(e):
            raise ValueError("bad payload")

        c = f.consumer("notifications", {PAYMENT_COMPLETED: always_fails}, max_deliveries=3)
        f.publisher.publish(PAYMENT_COMPLETED, {"reference": "PAY-1"})
        for _ in range(3):
            c.poll_once()
        dead = f.client.xrange(DLQ)
        self.assertEqual(len(dead), 1)
        self.assertIn("bad payload", dead[0][1]["error"])
        self.assertEqual((dead[0][1]["name"], dead[0][1]["group"]),
                         (PAYMENT_COMPLETED, "notifications"))
        self.assertEqual(f.pending("notifications"), 0)
        c.poll_once()                                               # nothing left to retry
        self.assertEqual(f.client.xlen(DLQ), 1)

    def test_malformed_entry_is_dead_lettered_immediately(self):
        f = Fixture()
        c = f.consumer("notifications", {PAYMENT_COMPLETED: lambda e: None})
        f.client.xadd(STREAM, {"foo": "bar"})
        c.poll_once()
        self.assertEqual((f.client.xlen(DLQ), f.pending("notifications")), (1, 0))

    def test_duplicate_events_through_the_broker_notify_the_customer_once(self):
        f, n = Fixture(), build()
        c = f.consumer("notifications", handlers_for(n.service))
        ev = event(n)
        f.publisher.publish(ev.name, ev.payload)
        f.publisher.publish(ev.name, ev.payload)                    # at-least-once delivery
        c.poll_once()
        self.assertEqual((n.sms.calls, n.push.calls), (1, 1))

    def test_event_round_trip_keeps_every_field(self):
        e = Event("X", {"a": [1, 2], "b": "ü"})
        self.assertEqual(Event.from_fields(e.to_fields()), e)
