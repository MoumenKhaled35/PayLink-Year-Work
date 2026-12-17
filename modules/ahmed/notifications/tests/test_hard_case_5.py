"""Hard case 5: the SMS provider is down at the moment a payment completes (US-22.4, FR-23).

Integration test: Moamen's real PaymentService + the in-process event bus + the notification
service. The payment must end Completed and stay untouched, whatever happens to the SMS."""
import unittest
from decimal import Decimal

from broker.events import PAYMENT_COMPLETED, PAYMENT_FAILED, PAYMENT_PENDING
from broker.in_process import InProcessEventBus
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
from notifications.consumer import subscribe_notifications
from notifications.domain.models import Channel, Status
from notifications.tests.helpers import build


def payment_system(sms_down, biller_answers=("approve",)):
    n = build(sms_down=sms_down)
    bus = InProcessEventBus()
    subscribe_notifications(bus, n.service)
    wallet = FakeWallet({n.customer: Decimal("1000.00")})
    biller = FakeBiller(wallet, *biller_answers)
    repo = InMemoryRepo()
    service = PaymentService(repo, wallet, FakeFees(), FakeFraud(), lambda _id: biller,
                             FakeAudit(), bus, FakeScheduler())
    return n, service, wallet, repo


def pay(n, service):
    return service.pay(PayRequest(n.customer, "K1", "electro-1", "METER-1", Decimal("350.00")))


class HardCase5Test(unittest.TestCase):
    def test_sms_provider_down_payment_still_completes_and_sms_enters_retry(self):
        n, service, wallet, _ = payment_system(sms_down=True)
        p = pay(n, service)
        self.assertEqual(p.state, S.COMPLETED)                                  # never rolled back
        self.assertEqual(wallet.available[n.customer], Decimal("647.50"))      # money captured
        sms = next(x for x in n.repo.all() if x.channel == Channel.SMS)
        self.assertEqual(sms.status, Status.RETRYING)
        push = next(x for x in n.repo.all() if x.channel == Channel.PUSH)
        self.assertEqual(push.status, Status.DELIVERED)

    def test_after_all_retries_sms_is_undelivered_and_payment_is_unchanged(self):
        n, service, wallet, repo = payment_system(sms_down=True)
        p = pay(n, service)
        history_before = list(p.history)
        for _ in range(10):
            n.clock.advance(60)
            n.service.retry_due()
        sms = next(x for x in n.repo.all() if x.channel == Channel.SMS)
        self.assertEqual((sms.status, sms.retry_count), (Status.UNDELIVERED, 3))
        stored = repo.get(p.reference)
        self.assertEqual(stored.state, S.COMPLETED)
        self.assertEqual(stored.history, history_before)                        # no new transition
        self.assertEqual(wallet.available[n.customer], Decimal("647.50"))

    def test_sms_comes_back_during_retries_and_is_delivered(self):
        n, service, _, _ = payment_system(sms_down=True)
        pay(n, service)
        n.clock.advance(10)
        n.service.retry_due()
        n.sms.down = False
        n.clock.advance(20)
        n.service.retry_due()
        sms = next(x for x in n.repo.all() if x.channel == Channel.SMS)
        self.assertEqual(sms.status, Status.DELIVERED)

    def test_crashing_notification_handler_cannot_fail_the_payment(self):
        n, service, _, _ = payment_system(sms_down=False)
        n.contacts.explode = True                       # contact directory raises on lookup
        p = pay(n, service)
        self.assertEqual(p.state, S.COMPLETED)

    def test_failure_and_timeout_notifications_follow_the_same_isolation(self):
        n, service, _, _ = payment_system(sms_down=True, biller_answers=("refuse:no such bill",))
        p = pay(n, service)
        self.assertEqual(p.state, S.REFUNDED)
        n2, service2, _, _ = payment_system(sms_down=True, biller_answers=("timeout",))
        self.assertEqual(pay(n2, service2).state, S.UNKNOWN)
        self.assertEqual(PAYMENT_FAILED, "PaymentFailed")
        self.assertEqual((PAYMENT_PENDING, PAYMENT_COMPLETED),
                         ("PaymentPending", "PaymentCompleted"))


if __name__ == "__main__":
    unittest.main()
