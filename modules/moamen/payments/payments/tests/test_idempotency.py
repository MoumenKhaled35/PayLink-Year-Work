"""Hard case 1 (US-10 / FR-10): same payment sent twice => one payment, one charge."""

import threading
import unittest
from decimal import Decimal
from uuid import uuid4

from modules.moamen.payments.payments.domain.ports import IdempotencyConflict, ValidationError
from modules.moamen.payments.payments.domain.states import PaymentState as S
from modules.moamen.payments.payments.tests.helpers import build, request


class IdempotencyTest(unittest.TestCase):
    def test_second_request_returns_first_result_without_new_side_effects(self):
        c = build()
        first = c.service.pay(request(c.customer))
        second = c.service.pay(request(c.customer))
        self.assertEqual((second.reference, second.state), (first.reference, S.COMPLETED))
        self.assertEqual(c.repo.count(), 1)
        self.assertEqual(c.biller.pay_calls, 1)
        self.assertEqual([x for x in c.wallet.calls if x[0] == "hold"].__len__(), 1)
        self.assertEqual(len(c.events.published), 1)

    def test_same_key_different_content_is_rejected_and_nothing_changes(self):
        c = build()
        c.service.pay(request(c.customer, amount="350.00"))
        with self.assertRaises(IdempotencyConflict):
            c.service.pay(request(c.customer, amount="400.00"))
        self.assertEqual((c.repo.count(), c.biller.pay_calls), (1, 1))

    def test_missing_key_is_a_validation_error_and_creates_no_payment(self):
        c = build()
        for key in ("", "   "):
            with self.assertRaises(ValidationError):
                c.service.pay(request(c.customer, key=key))
        self.assertEqual(c.repo.count(), 0)

    def test_keys_are_scoped_per_customer(self):
        c = build()
        other = uuid4()
        c.wallet.available[other] = Decimal("1000.00")
        a, b = c.service.pay(request(c.customer)), c.service.pay(request(other))
        self.assertNotEqual(a.reference, b.reference)

    def test_50_parallel_requests_with_same_key_charge_once(self):
        c = build()
        results, barrier = [], threading.Barrier(50)

        def worker():
            barrier.wait()
            results.append(c.service.pay(request(c.customer)).reference)

        threads = [threading.Thread(target=worker) for _ in range(50)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(set(results)), 1)
        self.assertEqual((c.repo.count(), c.biller.pay_calls), (1, 1))
        self.assertEqual(
            c.wallet.available[c.customer], Decimal("1000.00") - Decimal("352.50") + Decimal("0")
        )  # held then captured
        self.assertGreaterEqual(c.wallet.available[c.customer], 0)


if __name__ == "__main__":
    unittest.main()
