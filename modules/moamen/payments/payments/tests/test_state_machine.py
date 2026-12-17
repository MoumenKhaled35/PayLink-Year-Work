import itertools
import unittest

from modules.moamen.payments.payments.domain.entities import Payment
from modules.moamen.payments.payments.domain.states import (
    FINAL_STATES,
    STATES,
    Event,
    InvalidTransition,
    can_transition,
)
from modules.moamen.payments.payments.domain.states import PaymentState as S

ALLOWED = {
    (S.INITIATED, S.FUNDS_HELD),
    (S.INITIATED, S.REJECTED),
    (S.FUNDS_HELD, S.SENT_TO_BILLER),
    (S.SENT_TO_BILLER, S.COMPLETED),
    (S.SENT_TO_BILLER, S.FAILED),
    (S.SENT_TO_BILLER, S.UNKNOWN),
    (S.UNKNOWN, S.COMPLETED),
    (S.UNKNOWN, S.FAILED),
    (S.FAILED, S.REFUNDED),
}


class StateMachineTest(unittest.TestCase):
    def test_exactly_the_nine_transitions_of_the_brief_are_allowed(self):
        allowed = {(a, b) for a, b in itertools.product(S, S) if can_transition(a, b)}
        self.assertEqual(allowed, ALLOWED)  # all 8 x 8 pairs checked

    def test_final_states(self):
        self.assertEqual(FINAL_STATES, {S.COMPLETED, S.REJECTED, S.REFUNDED})

    def test_final_state_refuses_every_event_and_keeps_state(self):
        for final in FINAL_STATES:
            p = _payment(final)
            for event in Event:
                with self.assertRaises(InvalidTransition):
                    p.apply(event)
                self.assertEqual(p.state, final)

    def test_unknown_never_goes_directly_to_refunded(self):
        self.assertNotIn(S.REFUNDED, STATES[S.UNKNOWN].transitions.values())
        with self.assertRaises(InvalidTransition):
            _payment(S.UNKNOWN).apply(Event.HOLD_RELEASED)

    def test_apply_records_history(self):
        p = _payment(S.INITIATED)
        entry = p.apply(Event.CHECKS_PASSED, "ok")
        self.assertEqual(
            (entry.old_state, entry.new_state, entry.event),
            (S.INITIATED, S.FUNDS_HELD, "checks_passed"),
        )
        self.assertEqual(len(p.history), 1)


def _payment(state):
    from decimal import Decimal
    from uuid import uuid4

    return Payment("PAY-X", uuid4(), "svc", "acc", Decimal("10"), "k", "fp", state=state)


if __name__ == "__main__":
    unittest.main()
