from contextlib import contextmanager

from django.db import IntegrityError, transaction

from payments.domain.entities import HistoryEntry, Payment
from payments.domain.ports import IdempotencyConflict
from payments.domain.states import PaymentState
from payments.models import PaymentModel, PaymentStateHistoryModel

_FIELDS = ("reference", "customer_id", "agent_id", "biller_service_id", "account_identifier", "bill_amount",
           "service_fee", "total_amount", "idempotency_key", "failure_reason", "retry_count")


def _to_entity(m: PaymentModel) -> Payment:
    p = Payment(**{f: getattr(m, f) for f in _FIELDS}, fingerprint=m.request_fingerprint, state=PaymentState(m.state))
    p.history = [HistoryEntry(PaymentState(h.old_state) if h.old_state else None, PaymentState(h.new_state),
                              h.event, h.reason, h.created_at) for h in m.history.all()]
    p._persisted = len(p.history)
    return p


class DjangoPaymentRepository:
    def create_if_absent(self, p: Payment):
        try:
            with transaction.atomic():          # the unique (customer_id, idempotency_key) constraint is the lock
                m = PaymentModel.objects.create(
                    **{f: getattr(p, f) for f in _FIELDS}, request_fingerprint=p.fingerprint, state=p.state.value)
                self._save_history(m, p, 0)
            return p, True
        except IntegrityError:
            m = PaymentModel.objects.get(customer_id=p.customer_id, idempotency_key=p.idempotency_key)
            if m.request_fingerprint != p.fingerprint:
                raise IdempotencyConflict("idempotency key reused with different request")
            return _to_entity(m), False

    @contextmanager
    def locked(self, reference):
        with transaction.atomic():
            m = PaymentModel.objects.select_for_update().get(reference=reference)
            p = _to_entity(m)
            yield p
            for f in _FIELDS:
                setattr(m, f, getattr(p, f))
            m.state = p.state.value
            m.save()
            self._save_history(m, p, p._persisted)

    def get(self, reference):
        return _to_entity(PaymentModel.objects.get(reference=reference))

    @staticmethod
    def _save_history(m, p, already):
        PaymentStateHistoryModel.objects.bulk_create([
            PaymentStateHistoryModel(payment=m, old_state=h.old_state.value if h.old_state else None,
                                     new_state=h.new_state.value, event=h.event, reason=h.reason, created_at=h.at)
            for h in p.history[already:]])
