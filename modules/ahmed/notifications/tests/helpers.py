from decimal import Decimal
from uuid import uuid4

from broker.events import PAYMENT_COMPLETED, PAYMENT_FAILED, PAYMENT_PENDING, Event
from notifications.adapters.fakes import FakeSender, InMemoryContacts, ManualClock
from notifications.adapters.memory_repo import InMemoryNotificationRepository
from notifications.domain.models import Channel, Contact
from notifications.domain.service import NotificationConfig, NotificationService

FAST_RETRIES = NotificationConfig(max_retries=3, retry_delays_seconds=(10, 20, 30))


def build(sms_down=False, push_down=False, contact=None, config=FAST_RETRIES):
    """Notification service wired with fakes. `ctx.sms.calls` counts every send attempt."""
    customer = uuid4()
    ctx = type("Ctx", (), {})()
    ctx.customer = customer
    ctx.clock = ManualClock()
    ctx.sms = FakeSender(Channel.SMS, down=sms_down)
    ctx.push = FakeSender(Channel.PUSH, down=push_down)
    ctx.email = FakeSender(Channel.EMAIL)
    ctx.repo = InMemoryNotificationRepository()
    ctx.contacts = InMemoryContacts({customer: contact or Contact(
        phone="+201000000001", push_token="tok-1", email="sara@example.com")})
    ctx.service = NotificationService(
        ctx.repo, {Channel.SMS: ctx.sms, Channel.PUSH: ctx.push, Channel.EMAIL: ctx.email},
        ctx.contacts, config, clock=ctx.clock.now)
    return ctx


def event(ctx, name=PAYMENT_COMPLETED, reference="PAY-2026-AAAA", total="352.50", reason=""):
    return Event(name, {"reference": reference, "customer_id": str(ctx.customer),
                        "state": {PAYMENT_COMPLETED: "Completed", PAYMENT_FAILED: "Refunded",
                                  PAYMENT_PENDING: "Unknown"}[name],
                        "total": str(Decimal(total)), "reason": reason})
