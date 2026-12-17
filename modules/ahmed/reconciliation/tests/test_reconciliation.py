import unittest
from decimal import Decimal

from modules.moamen.payments.payments.domain.states import PaymentState as S
from reconciliation.domain.models import DiscrepancyKind as K
from reconciliation.tests.helpers import BILLER, YESTERDAY, Env, line, settlement


class ResolveUnknownTest(unittest.TestCase):                                     # US-26.1, 26.2
    def test_unknown_listed_as_paid_becomes_completed_and_captures_the_hold(self):
        e = Env()
        p = e.unknown()
        self.assertIn(p.reference, e.wallet.held)
        report = e.service.reconcile(settlement(line(p)))
        self.assertEqual(e.state(p), S.COMPLETED)
        self.assertNotIn(p.reference, e.wallet.held)                  # hold became a final charge
        self.assertEqual(e.names()[-1], "PaymentCompleted")           # customer gets notified
        self.assertEqual((report.resolved_completed, report.resolved_failed), (1, 0))

    def test_unknown_listed_as_failed_becomes_failed_then_refunded(self):
        e = Env()
        p = e.unknown()
        report = e.service.reconcile(settlement(line(p, "FAILED")))
        self.assertEqual(e.state(p), S.REFUNDED)
        self.assertEqual([h.new_state for h in e.repo.get(p.reference).history][-2:],
                         [S.FAILED, S.REFUNDED])                      # never Unknown -> Refunded
        self.assertEqual(e.wallet.available[e.customer], Decimal("100000.00"))
        self.assertEqual(e.names()[-1], "PaymentFailed")
        self.assertEqual(report.resolved_failed, 1)

    def test_unknown_missing_from_file_after_cutoff_is_failed_then_refunded(self):   # A-13
        e = Env()
        p = e.unknown()
        report = e.service.reconcile(settlement())
        self.assertEqual(e.state(p), S.REFUNDED)
        self.assertEqual(report.resolved_failed, 1)

    def test_unknown_created_after_the_cutoff_is_left_for_the_next_file(self):
        e = Env()
        p = e.unknown()
        e.service.reconcile(settlement(day=YESTERDAY))
        self.assertEqual(e.state(p), S.UNKNOWN)
        self.assertIn(p.reference, e.wallet.held)

    def test_missing_rule_only_touches_the_files_own_biller(self):
        e = Env()
        other = e.unknown(biller_service_id="aqua-1")
        e.service.reconcile(settlement(biller=BILLER))
        self.assertEqual(e.state(other), S.UNKNOWN)

    def test_amount_mismatch_is_flagged_with_variance_and_nothing_is_resolved(self):   # US-26.4
        e = Env()
        p = e.unknown()
        report = e.service.reconcile(settlement(line(p, "PAID", "300.00")))
        self.assertEqual(e.state(p), S.UNKNOWN)
        d = report.discrepancies[0]
        self.assertEqual((d.kind, d.reference, d.variance), (K.AMOUNT_MISMATCH, p.reference,
                                                             Decimal("-50.00")))

    def test_reference_unknown_to_paylink_is_flagged(self):                      # US-26.4
        e = Env()
        report = e.service.reconcile(settlement(line("PAY-2026-NOPE", "PAID", "75.00")))
        self.assertEqual([(d.kind, d.reference) for d in report.discrepancies],
                         [(K.UNKNOWN_REFERENCE, "PAY-2026-NOPE")])


class HardCase7Test(unittest.TestCase):
    """Hard case 7: the settlement file lists a payment that PayLink has as Failed/Refunded."""

    def test_failed_payment_listed_as_paid_is_a_critical_discrepancy(self):      # US-26.3
        e = Env()
        p = e.refunded()
        report = e.service.reconcile(settlement(line(p, "PAID")))
        d = report.discrepancies[0]
        self.assertEqual((d.kind, d.reference, d.our_state), (K.CRITICAL_DISCREPANCY,
                                                              p.reference, "Refunded"))
        self.assertTrue(report.has_critical)

    def test_state_and_money_are_not_touched_automatically(self):
        e = Env()
        p = e.refunded()
        history, balance = list(e.repo.get(p.reference).history), e.wallet.available[e.customer]
        e.service.reconcile(settlement(line(p, "PAID")))
        self.assertEqual(e.state(p), S.REFUNDED)
        self.assertEqual(e.repo.get(p.reference).history, history)
        self.assertEqual(e.wallet.available[e.customer], balance)
        self.assertEqual(e.names().count("PaymentCompleted"), 0)

    def test_an_alert_is_raised_for_support(self):
        e = Env()
        p = e.refunded()
        e.service.reconcile(settlement(line(p, "PAID")))
        self.assertEqual([(a.kind, a.reference) for a in e.alerts.raised],
                         [(K.CRITICAL_DISCREPANCY, p.reference)])

    def test_rejected_payment_listed_as_paid_is_also_critical(self):
        e = Env()
        p = e.rejected()
        report = e.service.reconcile(settlement(line(p, "PAID")))
        self.assertEqual(report.discrepancies[0].kind, K.CRITICAL_DISCREPANCY)

    def test_completed_payment_listed_as_failed_is_critical_too(self):
        # customer was charged but the biller says it never got the payment
        e = Env()
        p = e.completed()
        report = e.service.reconcile(settlement(line(p, "FAILED")))
        self.assertEqual(report.discrepancies[0].kind, K.CRITICAL_DISCREPANCY)
        self.assertEqual(e.state(p), S.COMPLETED)

    def test_consistent_lines_raise_no_alert(self):
        e = Env()
        ok_paid, ok_failed = e.completed(), e.refunded()
        report = e.service.reconcile(settlement(line(ok_paid, "PAID"), line(ok_failed, "FAILED")))
        self.assertEqual((report.matched, e.alerts.raised, report.has_critical),
                         (2, [], False))


class ReportTest(unittest.TestCase):                                             # US-26.5
    def test_totals_per_biller_and_net_settlement(self):
        e = Env()
        resolved, matched, matched_failed = e.unknown(), e.completed(), e.refunded()
        critical = e.refunded()
        report = e.service.reconcile(settlement(
            line(resolved, "PAID"), line(matched, "PAID"), line(matched_failed, "FAILED"),
            line(critical, "PAID"), line("PAY-2026-NOPE", "PAID", "100.00")))
        self.assertEqual((report.biller, report.matched, report.resolved_completed,
                          report.resolved_failed, len(report.discrepancies)),
                         (BILLER, 2, 1, 0, 2))
        # only lines that both sides agree on count
        self.assertEqual(report.net_settlement, Decimal("700.00"))
        data = report.to_dict()
        self.assertEqual((data["net_settlement"], data["discrepancy_count"]), ("700.00", 2))

    def test_duplicate_line_and_malformed_line_are_flagged_not_processed(self):
        e = Env()
        p = e.completed()
        report = e.service.reconcile(settlement(
            line(p, "PAID"), line(p, "PAID"),
            rejected=[(5, "garbage,,", "amount is not a number")]))
        self.assertEqual(sorted(d.kind.value for d in report.discrepancies),
                         ["DUPLICATE_LINE", "MALFORMED_LINE"])
        self.assertEqual(report.matched, 1)

    def test_running_the_same_file_twice_changes_nothing_the_second_time(self):
        e = Env()
        p = e.unknown()
        f = settlement(line(p, "PAID"))
        e.service.reconcile(f)
        published = list(e.events.published)
        again = e.service.reconcile(f)
        self.assertEqual(e.events.published, published)
        self.assertEqual((again.resolved_completed, again.matched), (0, 1))


class SafetyRulesTest(unittest.TestCase):
    def test_payment_of_another_biller_listed_in_this_file_is_flagged_and_untouched(self):
        e = Env()
        other = e.unknown(biller_service_id="aqua-1")
        report = e.service.reconcile(settlement(line(other, "PAID"), biller=BILLER))
        self.assertEqual(report.discrepancies[0].kind, K.UNKNOWN_REFERENCE)
        self.assertEqual(e.state(other), S.UNKNOWN)

    def test_file_with_unreadable_lines_never_refunds_a_payment_because_it_is_absent(self):
        e = Env()
        p = e.unknown()
        report = e.service.reconcile(settlement(rejected=[(2, "??", "amount is not a number")]))
        self.assertEqual(e.state(p), S.UNKNOWN)       # its line may be the one we could not read
        self.assertEqual(report.resolved_failed, 0)

    def test_empty_but_valid_file_refunds_unknown_payments_before_cutoff(self):
        e = Env()
        p = e.unknown()
        e.service.reconcile(settlement())
        self.assertEqual(e.state(p), S.REFUNDED)
