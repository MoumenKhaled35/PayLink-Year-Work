import unittest
from decimal import Decimal

from modules.moamen.payments.payments.domain.commands import RequeryBillerCommand
from modules.moamen.payments.payments.domain.ports import BillerResult, BillerStatus
from modules.moamen.payments.payments.domain.states import PaymentState as S
from modules.moamen.payments.payments.tests.helpers import build, request


class PaymentFlowTest(unittest.TestCase):
    def test_happy_path_holds_before_calling_biller_and_completes(self):
        c = build()
        p = c.service.pay(request(c.customer))
        self.assertEqual(
            (p.state, p.service_fee, p.total_amount),
            (S.COMPLETED, Decimal("2.50"), Decimal("352.50")),
        )
        self.assertEqual(c.biller.held_at_call_time, [True])  # hold existed when biller was called
        self.assertEqual([x[0] for x in c.wallet.calls], ["hold", "capture"])
        self.assertEqual(c.wallet.available[c.customer], Decimal("647.50"))

    def test_biller_refusal_fails_then_refunds_and_releases_hold(self):  # hard case 3
        c = build(biller_answers=("refuse:amount above bill",))
        p = c.service.pay(request(c.customer))
        self.assertEqual(p.state, S.REFUNDED)
        self.assertEqual(p.failure_reason, "amount above bill")
        self.assertEqual(c.wallet.available[c.customer], Decimal("1000.00"))
        self.assertEqual([h.new_state for h in p.history][-2:], [S.FAILED, S.REFUNDED])

    def test_timeout_becomes_unknown_keeps_money_held_and_schedules_requery(self):  # hard case 2
        c = build(biller_answers=("timeout",))
        p = c.service.pay(request(c.customer))
        self.assertEqual(p.state, S.UNKNOWN)
        self.assertIn(p.reference, c.wallet.held)
        self.assertEqual(c.wallet.available[c.customer], Decimal("647.50"))
        cmd, delay = c.scheduler.scheduled[0]
        self.assertEqual((type(cmd), cmd.attempt, delay), (RequeryBillerCommand, 1, 60))

    def test_requery_schedule_is_1_5_15_minutes_then_waits_without_refund(self):
        c = build(biller_answers=("timeout",))
        p = c.service.pay(request(c.customer))
        while c.scheduler.scheduled:
            cmd, _ = c.scheduler.scheduled[-1]
            if cmd.attempt == 3 and len(c.scheduler.scheduled) == 3:
                break
            cmd.execute()
        c.scheduler.scheduled[-1][0].execute()
        self.assertEqual([d for _, d in c.scheduler.scheduled], [60, 300, 900])
        self.assertEqual(c.biller.query_calls, 3)
        self.assertEqual(p.state, S.UNKNOWN)  # never auto-refunded
        self.assertIn(p.reference, c.wallet.held)
        self.assertEqual(c.audit.records[-1][0], "AWAITING_RECONCILIATION")

    def test_requery_that_confirms_completes_unknown_payment(self):
        c = build(biller_answers=("timeout", "approve"))
        p = c.service.pay(request(c.customer))
        c.scheduler.scheduled[0][0].execute()
        self.assertEqual(p.state, S.COMPLETED)

    def test_insufficient_funds_is_rejected_and_biller_never_called(self):
        c = build(balance="100.00")
        p = c.service.pay(request(c.customer))
        self.assertEqual(
            (p.state, p.failure_reason, c.biller.pay_calls), (S.REJECTED, "insufficient funds", 0)
        )

    def test_fraud_rejection_holds_nothing(self):
        c = build(fraud_reason="daily limit exceeded")
        p = c.service.pay(request(c.customer))
        self.assertEqual((p.state, c.wallet.held, c.biller.pay_calls), (S.REJECTED, {}, 0))

    def test_async_biller_stays_sent_then_duplicate_callback_is_ignored(
        self,
    ):  # hard case 6 (state side)
        c = build(biller_answers=("async",))
        p = c.service.pay(request(c.customer))
        self.assertEqual(p.state, S.SENT_TO_BILLER)
        ok = BillerResult(BillerStatus.APPROVED)
        c.service.apply_biller_result(p.reference, ok, "callback")
        c.service.apply_biller_result(p.reference, ok, "callback")
        self.assertEqual(p.state, S.COMPLETED)
        self.assertEqual([x[0] for x in c.wallet.calls].count("capture"), 1)
        self.assertEqual(c.audit.records[-1][0], "RESULT_IGNORED")

    def test_late_refusal_after_completion_does_not_change_final_state(self):
        c = build()
        p = c.service.pay(request(c.customer))
        c.service.apply_biller_result(
            p.reference, BillerResult(BillerStatus.REFUSED, "late"), "settlement"
        )
        self.assertEqual(p.state, S.COMPLETED)

    def test_agent_payment_charges_agent_wallet(self):  # decision A-9
        c = build()
        from uuid import uuid4

        agent = uuid4()
        c.wallet.available[agent] = Decimal("500.00")
        c.service.pay(request(c.customer, agent=agent))
        self.assertEqual(c.wallet.available[agent], Decimal("147.50"))
        self.assertEqual(c.wallet.available[c.customer], Decimal("1000.00"))


if __name__ == "__main__":
    unittest.main()
