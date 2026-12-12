"""Event contract shared by publishers (Payment Processing) and consumers (Notifications,
Reconciliation). Payloads stay small and carry the payment reference (ADR-002)."""
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable
from uuid import uuid4

# Published by the payment service (payments/domain/service.py)
PAYMENT_COMPLETED = "PaymentCompleted"
PAYMENT_FAILED = "PaymentFailed"
PAYMENT_PENDING = "PaymentPending"
# Published by the reconciliation inbox watcher and the reconciliation consumer
SETTLEMENT_FILE_RECEIVED = "SettlementFileReceived"
CRITICAL_DISCREPANCY = "CriticalDiscrepancyDetected"


@dataclass(frozen=True)
class Event:
    name: str
    payload: dict
    id: str = field(default_factory=lambda: uuid4().hex)
    occurred_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_fields(self) -> dict:
        """Flat string map: the shape stored in one Redis Stream entry."""
        return {"id": self.id, "name": self.name, "occurred_at": self.occurred_at,
                "payload": json.dumps(self.payload, separators=(",", ":"), sort_keys=True)}

    @staticmethod
    def from_fields(fields: dict) -> "Event":
        return Event(name=fields["name"], payload=json.loads(fields["payload"]),
                     id=fields["id"], occurred_at=fields["occurred_at"])


EventHandler = Callable[[Event], None]
