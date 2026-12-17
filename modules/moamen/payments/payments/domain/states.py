"""State pattern: each payment state knows which events it accepts (brief section 2.5)."""

from enum import Enum


class PaymentState(str, Enum):
    INITIATED = "Initiated"
    FUNDS_HELD = "FundsHeld"
    SENT_TO_BILLER = "SentToBiller"
    COMPLETED = "Completed"
    FAILED = "Failed"
    UNKNOWN = "Unknown"
    REJECTED = "Rejected"
    REFUNDED = "Refunded"


class Event(str, Enum):
    CHECKS_PASSED = "checks_passed"
    CHECKS_FAILED = "checks_failed"
    REQUEST_SENT = "request_sent"
    BILLER_CONFIRMED = "biller_confirmed"
    BILLER_REFUSED = "biller_refused"
    TIMEOUT = "timeout"
    HOLD_RELEASED = "hold_released"


class InvalidTransition(Exception):
    pass


class State:
    name: PaymentState
    transitions: dict = {}

    @property
    def is_final(self) -> bool:
        return not self.transitions

    def next_state(self, event: Event) -> PaymentState:
        try:
            return self.transitions[event]
        except KeyError:
            raise InvalidTransition(f"{self.name.value} cannot handle {event.value}") from None


S, E = PaymentState, Event


class Initiated(State):
    name = S.INITIATED
    transitions = {E.CHECKS_PASSED: S.FUNDS_HELD, E.CHECKS_FAILED: S.REJECTED}


class FundsHeld(State):
    name = S.FUNDS_HELD
    transitions = {E.REQUEST_SENT: S.SENT_TO_BILLER}


class SentToBiller(State):
    name = S.SENT_TO_BILLER
    transitions = {
        E.BILLER_CONFIRMED: S.COMPLETED,
        E.BILLER_REFUSED: S.FAILED,
        E.TIMEOUT: S.UNKNOWN,
    }


class Unknown(State):
    # Never leads to Refunded directly: must become Failed first (FR-13, US-11).
    name = S.UNKNOWN
    transitions = {E.BILLER_CONFIRMED: S.COMPLETED, E.BILLER_REFUSED: S.FAILED}


class Failed(State):
    name = S.FAILED
    transitions = {E.HOLD_RELEASED: S.REFUNDED}


class Completed(State):
    name = S.COMPLETED


class Rejected(State):
    name = S.REJECTED


class Refunded(State):
    name = S.REFUNDED


STATES = {
    s.name: s()
    for s in (Initiated, FundsHeld, SentToBiller, Unknown, Failed, Completed, Rejected, Refunded)
}
FINAL_STATES = {name for name, s in STATES.items() if s.is_final}


def state_of(name: PaymentState) -> State:
    return STATES[name]


def can_transition(src: PaymentState, dst: PaymentState) -> bool:
    return dst in STATES[src].transitions.values()
