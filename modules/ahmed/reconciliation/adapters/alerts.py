import logging

from broker.events import CRITICAL_DISCREPANCY

log = logging.getLogger("paylink.reconciliation")


class LogAlertSink:
    def raise_alert(self, d) -> None:
        log.critical("%s biller=%s reference=%s paylink_state=%s file_status=%s: %s",
                     d.kind.value, d.biller, d.reference, d.our_state, d.file_status, d.detail)


class EventAlertSink:
    """Publishes CriticalDiscrepancyDetected so other modules (support, ops email) can react."""

    def __init__(self, publisher):
        self.publisher = publisher

    def raise_alert(self, d) -> None:
        self.publisher.publish(CRITICAL_DISCREPANCY, d.to_dict())


class CompositeAlertSink:
    def __init__(self, *sinks):
        self.sinks = sinks

    def raise_alert(self, d) -> None:
        for sink in self.sinks:
            try:
                sink.raise_alert(d)
            except Exception:       # one broken channel must not hide the alert from the others
                log.exception("alert sink %s failed", type(sink).__name__)
