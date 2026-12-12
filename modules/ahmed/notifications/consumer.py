"""Glue between the broker and the notification service (Observer: subscribe to events)."""
from broker.events import PAYMENT_COMPLETED, PAYMENT_FAILED, PAYMENT_PENDING

HANDLED_EVENTS = (PAYMENT_COMPLETED, PAYMENT_FAILED, PAYMENT_PENDING)


def handlers_for(service) -> dict:
    """{event name: handler}, the shape expected by RedisStreamsConsumer."""
    return {name: service.handle_event for name in HANDLED_EVENTS}


def subscribe_notifications(bus, service) -> None:
    """Register the service on an in-process bus (tests, single-process runs)."""
    for name, handler in handlers_for(service).items():
        bus.subscribe(name, handler)
