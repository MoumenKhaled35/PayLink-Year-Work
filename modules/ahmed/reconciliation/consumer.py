"""Event-driven reconciliation: SettlementFileReceived -> reconcile -> report (+ alerts)."""
import hashlib
import logging
from datetime import date
from pathlib import Path

from broker.events import SETTLEMENT_FILE_RECEIVED, Event
from reconciliation.domain.parser import (
    SettlementFormatError,
    parse_settlement_csv,
    parse_settlement_filename,
)

log = logging.getLogger("paylink.reconciliation")


class SettlementFileHandler:
    def __init__(self, service, store):
        self.service, self.store = service, store

    def __call__(self, event: Event) -> None:
        path, biller = Path(event.payload["path"]), event.payload["biller"]
        day = date.fromisoformat(event.payload["date"])
        raw = path.read_bytes()                 # FileNotFoundError => not acked, broker retries
        checksum = hashlib.sha256(raw).hexdigest()
        if self.store.is_processed(biller, day, checksum):
            log.info("%s already reconciled, skipped", path.name)
            return
        try:
            settlement = parse_settlement_csv(raw.decode("utf-8"), biller, day)
        except (SettlementFormatError, UnicodeDecodeError) as exc:
            log.error("settlement file %s rejected: %s", path.name, exc)
            self.store.save_rejected(biller, day, checksum, path.name, str(exc))
            return
        report = self.service.reconcile(settlement)
        self.store.save(report, checksum, path.name)
        log.info("%s reconciled: matched=%s resolved=%s discrepancies=%s", path.name,
                 report.matched, report.resolved_unknown, len(report.discrepancies))


def handlers_for(handler: SettlementFileHandler) -> dict:
    return {SETTLEMENT_FILE_RECEIVED: handler}


class SettlementInbox:
    """Looks for new settlement_<biller>_<YYYYMMDD>.csv files and announces each one on the bus."""

    def __init__(self, directory, store, publisher):
        self.dir, self.store, self.publisher = Path(directory), store, publisher
        self._announced: set = set()

    def scan_and_publish(self) -> int:
        count = 0
        for path in sorted(self.dir.glob("*.csv")):
            parsed = parse_settlement_filename(path.name)
            if not parsed:
                continue
            biller, day = parsed
            checksum = hashlib.sha256(path.read_bytes()).hexdigest()
            if (path.name, checksum) in self._announced or self.store.is_processed(
                    biller, day, checksum):
                continue
            self.publisher.publish(SETTLEMENT_FILE_RECEIVED, {
                "path": str(path), "biller": biller, "date": day.isoformat()})
            self._announced.add((path.name, checksum))
            count += 1
        return count
