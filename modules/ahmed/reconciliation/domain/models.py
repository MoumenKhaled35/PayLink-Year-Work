from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Optional


class SettlementStatus(str, Enum):
    PAID = "PAID"
    FAILED = "FAILED"


class DiscrepancyKind(str, Enum):
    # Final states contradict each other (hard case 7)
    CRITICAL_DISCREPANCY = "CRITICAL_DISCREPANCY"
    AMOUNT_MISMATCH = "AMOUNT_MISMATCH"
    UNKNOWN_REFERENCE = "UNKNOWN_REFERENCE"
    MALFORMED_LINE = "MALFORMED_LINE"
    DUPLICATE_LINE = "DUPLICATE_LINE"


@dataclass(frozen=True)
class SettlementLine:
    reference: str
    amount: Decimal
    status: SettlementStatus


@dataclass(frozen=True)
class SettlementFile:
    biller: str                       # biller_service_id, same value as in payments
    date: date                        # Cairo calendar day the file settles
    lines: tuple = ()
    rejected_lines: tuple = ()        # (line number, raw text, reason): unreadable lines


@dataclass(frozen=True)
class Discrepancy:
    kind: DiscrepancyKind
    reference: str
    biller: str
    detail: str
    our_state: Optional[str] = None
    file_status: Optional[str] = None
    our_amount: Optional[Decimal] = None
    file_amount: Optional[Decimal] = None
    variance: Optional[Decimal] = None      # file amount minus PayLink amount

    def to_dict(self) -> dict:
        return {k: (str(v) if isinstance(v, Decimal) else getattr(v, "value", v))
                for k, v in self.__dict__.items()}


@dataclass
class ReconciliationReport:
    biller: str
    date: date
    matched: int = 0
    resolved_completed: int = 0
    resolved_failed: int = 0
    net_settlement: Decimal = Decimal("0.00")   # sum of PAID lines both sides agree on
    discrepancies: list = field(default_factory=list)

    @property
    def resolved_unknown(self) -> int:
        return self.resolved_completed + self.resolved_failed

    @property
    def has_critical(self) -> bool:
        return any(d.kind == DiscrepancyKind.CRITICAL_DISCREPANCY for d in self.discrepancies)

    def to_dict(self) -> dict:
        return {
            "biller": self.biller, "date": self.date.isoformat(), "matched": self.matched,
            "resolved_completed": self.resolved_completed, "resolved_failed": self.resolved_failed,
            "resolved_unknown": self.resolved_unknown,
            "net_settlement": str(self.net_settlement.quantize(Decimal("0.01"))),
            "discrepancy_count": len(self.discrepancies),
            "critical_count": sum(d.kind == DiscrepancyKind.CRITICAL_DISCREPANCY
                                  for d in self.discrepancies),
            "discrepancies": [d.to_dict() for d in self.discrepancies],
        }
