import time
import unittest
from decimal import Decimal

import fakeredis

from broker.in_process import InProcessEventBus
from broker.publisher import ResilientPublisher, build_publisher
from broker.redis_streams import STREAM, RedisStreamsPublisher, redis_client
from modules.moamen.payments.payments.adapters.fakes import (
    FakeAudit,
    FakeBiller,
    FakeFees,
    FakeFraud,
    FakeScheduler,
    FakeWallet,
    InMemoryRepo,
)
from modules.moamen.payments.payments.domain.ports import PayRequest
from modules.moamen.payments.payments.domain.service import PaymentService
from modules.moamen.payments.payments.domain.states import PaymentState as S


class Flaky:
    def __init__(self, down=True):
        self.down, self.delivered = down, []

    def publish(self, name, payload):
        if self.down:
            raise ConnectionError("broker unreachable")
        self.delivered.append((name, payload))


class ResilientPublisherTest(unittest.TestCase):
    def test_publish_never_raises_and_keeps_the_event_for_later(self):
        inner = Flaky()
        pub = ResilientPublisher(inner)
        pub.publish("PaymentCompleted", {"reference": "PAY-1"})
        self.assertEqual(len(pub.pending), 1)

    def test_flush_redelivers_in_order_once_the_broker_is_back(self):
        inner = Flaky()
        pub = ResilientPublisher(inner)
        for i in range(3):
            pub.publish("PaymentCompleted", {"reference": f"PAY-{i}"})
        inner.down = False
        self.assertEqual(pub.flush(), 3)
        self.assertEqual([p["reference"] for _, p in inner.delivered], ["PAY-0", "PAY-1", "PAY-2"])
        self.assertEqual(len(pub.pending), 0)

    def test_new_events_do_not_overtake_buffered_ones(self):
        inner = Flaky()
        pub = ResilientPublisher(inner)
        pub.publish("E", {"n": 1})
        inner.down = False
        pub.publish("E", {"n": 2})
        self.assertEqual([p["n"] for _, p in inner.delivered], [1, 2])

    def test_buffer_is_bounded_and_counts_what_it_had_to_drop(self):
        pub = ResilientPublisher(Flaky(), max_pending=2)
        for i in range(5):
            pub.publish("E", {"n": i})
        self.assertEqual((len(pub.pending), pub.dropped), (2, 3))

    def test_unreachable_redis_is_fast_and_silent(self):
        pub = ResilientPublisher(RedisStreamsPublisher(redis_client("redis://127.0.0.1:1/0", 0.2)))
        started = time.monotonic()
        pub.publish("PaymentCompleted", {"reference": "PAY-1"})
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(len(pub.pending), 1)


class BrokerDownDoesNotFailPaymentsTest(unittest.TestCase):
    def test_payment_completes_when_the_broker_is_down(self):     # same promise as hard case 5
        from uuid import uuid4
        customer = uuid4()
        wallet = FakeWallet({customer: Decimal("1000.00")})
        service = PaymentService(InMemoryRepo(), wallet, FakeFees(), FakeFraud(),
                                 lambda _id: FakeBiller(wallet), FakeAudit(),
                                 ResilientPublisher(Flaky()), FakeScheduler())
        p = service.pay(PayRequest(customer, "K1", "electro-1", "METER-1", Decimal("350.00")))
        self.assertEqual(p.state, S.COMPLETED)


class BuildPublisherTest(unittest.TestCase):
    def test_without_redis_url_the_in_process_bus_is_used(self):
        self.assertIsInstance(build_publisher({}), InProcessEventBus)

    def test_with_redis_url_events_go_to_the_stream(self):
        client = fakeredis.FakeRedis(decode_responses=True)
        seen = []
        pub = build_publisher({"REDIS_URL": "redis://redis:6379/0"},
                              client_factory=lambda url: seen.append(url) or client)
        pub.publish("PaymentCompleted", {"reference": "PAY-1"})
        self.assertEqual((seen, client.xlen(STREAM)), (["redis://redis:6379/0"], 1))
