"""In-memory port implementations for unit tests and standalone execution."""

import threading
from contextlib import contextmanager
from decimal import Decimal

from modules.moamen.payments.payments.domain.ports import (
    BillerResult,
    BillerStatus,
    BillerTimeout,
    IdempotencyConflict,
    InsufficientFunds,
)


class InMemoryRepo:
    def __init__(self):
        self._lock = threading.RLock()
        self._by_ref, self._by_key = {}, {}

    def create_if_absent(self, payment):
        with self._lock:
            key = (payment.customer_id, payment.idempotency_key)
            if key in self._by_key:
                existing = self._by_ref[self._by_key[key]]
                if existing.fingerprint != payment.fingerprint:
                    raise IdempotencyConflict("idempotency key reused with different request")
                return existing, False
            self._by_key[key] = payment.reference
            self._by_ref[payment.reference] = payment
            return payment, True

    @contextmanager
    def locked(self, reference):
        with self._lock:
            yield self._by_ref[reference]

    def get(self, reference):
        return self._by_ref[reference]

    def count(self):
        return len(self._by_ref)


class FakeWallet:
    def __init__(self, balances=None):
        self._lock = threading.Lock()
        self.available = dict(balances or {})
        self.held, self.calls = {}, []

    def hold(self, payer_id, amount, reference):
        with self._lock:
            if self.available.get(payer_id, Decimal("0")) < amount:
                raise InsufficientFunds()
            self.available[payer_id] -= amount
            self.held[reference] = amount
            self.calls.append(("hold", reference))

    def capture(self, payer_id, total, fee, reference, agent_id):
        with self._lock:
            self.held.pop(reference)
            self.calls.append(("capture", reference))

    def release(self, payer_id, amount, reference):
        with self._lock:
            self.available[payer_id] += self.held.pop(reference)
            self.calls.append(("release", reference))


class FakeBiller:
    """Script answers: 'approve', 'refuse:<reason>', 'timeout', 'async'. The last one repeats."""

    def __init__(self, wallet=None, *answers):
        self.answers, self.pay_calls, self.query_calls, self.wallet = (
            list(answers) or ["approve"],
            0,
            0,
            wallet,
        )
        self.held_at_call_time = []

    def _next(self):
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    @staticmethod
    def _result(answer):
        if answer == "timeout":
            raise BillerTimeout()
        if answer == "async":
            return BillerResult(BillerStatus.ACCEPTED_ASYNC)
        if answer.startswith("refuse"):
            return BillerResult(BillerStatus.REFUSED, answer.partition(":")[2] or "refused")
        return BillerResult(BillerStatus.APPROVED)

    def pay(self, reference, account_identifier, amount):
        self.pay_calls += 1
        if self.wallet:
            self.held_at_call_time.append(reference in self.wallet.held)
        return self._result(self._next())

    def query(self, reference):
        self.query_calls += 1
        return self._result(self._next())


class FakeFees:
    def quote(self, biller_service_id, amount):
        return Decimal("2.50")


class FakeFraud:
    def __init__(self, reason=None):
        self.reason = reason

    def check(self, payer_id, total):
        return self.reason


class FakeAudit:
    def __init__(self):
        self.records = []

    def record(self, actor_id, actor_role, action_type, entity_id, amount, reason):
        self.records.append((action_type, entity_id, amount, reason))


class FakeEvents:
    def __init__(self):
        self.published = []

    def publish(self, name, payload):
        self.published.append((name, payload))


class FakeScheduler:
    def __init__(self):
        self.scheduled = []

    def schedule(self, command, delay_seconds):
        self.scheduled.append((command, delay_seconds))
