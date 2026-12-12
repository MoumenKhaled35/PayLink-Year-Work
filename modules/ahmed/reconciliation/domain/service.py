import logging
from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
from typing import Optional
from zoneinfo import ZoneInfo

from reconciliation.domain.models import (
    Discrepancy,
    DiscrepancyKind,
    ReconciliationReport,
    SettlementFile,
    SettlementLine,
    SettlementStatus,
)

log = logging.getLogger("paylink.reconciliation")
K = DiscrepancyKind
IN_FLIGHT = ("Unknown", "SentToBiller")        # the only states a settlement file may resolve
SETTLED = {SettlementStatus.PAID: "Completed"}
CLOSED_WITHOUT_PAYMENT = ("Failed", "Refunded", "Rejected")


@dataclass(frozen=True)
class ReconciliationConfig:
    """Assumption A-18: payments that became Unknown before 23:00 Cairo time on the file's day
    must be in that day's file. Later ones wait for the next file."""
    cutoff_time: time = time(23, 0)
    timezone: str = "Africa/Cairo"


class ReconciliationService:
    def __init__(self, payments, alerts, config: Optional[ReconciliationConfig] = None):
        self.payments, self.alerts = payments, alerts
        self.config = config or ReconciliationConfig()

    def reconcile(self, file: SettlementFile) -> ReconciliationReport:
        report = ReconciliationReport(file.biller, file.date)
        for number, raw, reason in file.rejected_lines:
            report.discrepancies.append(Discrepancy(
                K.MALFORMED_LINE, "", file.biller, f"line {number}: {reason} ({raw})"))
        seen: set[str] = set()
        for line in file.lines:
            if line.reference in seen:
                report.discrepancies.append(Discrepancy(
                    K.DUPLICATE_LINE, line.reference, file.biller,
                    "reference appears more than once in the file; only the first line is used"))
                continue
            seen.add(line.reference)
            self._line(file, line, report)
        if not file.rejected_lines:      # an unreadable line may belong to the "missing" payment
            self._missing_from_file(file, seen, report)
        for d in report.discrepancies:
            if d.kind == K.CRITICAL_DISCREPANCY:
                self.alerts.raise_alert(d)
        return report

    # ---- one settlement line ----------------------------------------------------------
    def _line(self, file: SettlementFile, line: SettlementLine, report: ReconciliationReport):
        p = self.payments.find(line.reference)
        if p is None or p.biller_service_id != file.biller:
            where = "not found in PayLink" if p is None else f"belongs to {p.biller_service_id}"
            report.discrepancies.append(self._d(
                K.UNKNOWN_REFERENCE, file, line, p, f"reference {where}"))
            return
        conflict = self._state_conflict(p.state, line.status)
        if conflict:
            report.discrepancies.append(self._d(K.CRITICAL_DISCREPANCY, file, line, p, conflict))
            return
        if line.amount != p.bill_amount:
            report.discrepancies.append(self._d(
                K.AMOUNT_MISMATCH, file, line, p, "amount differs from PayLink's bill amount"))
            return
        if p.state in IN_FLIGHT:
            self._resolve(file, line, p, report)
            return
        report.matched += 1
        if line.status == SettlementStatus.PAID:
            report.net_settlement += line.amount

    def _resolve(self, file, line, p, report):
        if line.status == SettlementStatus.PAID:
            state = self.payments.confirm_paid(p.reference)
            ok = state == "Completed"
            report.resolved_completed += ok
            report.net_settlement += line.amount if ok else Decimal("0")
        else:
            state = self.payments.confirm_failed(
                p.reference, "settlement file: biller reports failed")
            ok = state == "Refunded"
            report.resolved_failed += ok
        if not ok:
            report.discrepancies.append(self._d(
                K.CRITICAL_DISCREPANCY, file, line, p,
                f"could not resolve {p.state} payment from the file; it is now {state}"))

    @staticmethod
    def _state_conflict(state: str, status: SettlementStatus) -> str:
        """Final or pre-send states that contradict the biller's file. Never auto-corrected."""
        if status == SettlementStatus.PAID and state in (*CLOSED_WITHOUT_PAYMENT, "Initiated",
                                                          "FundsHeld"):
            return f"biller received the payment but PayLink has it as {state}"
        if status == SettlementStatus.FAILED and state in ("Completed", "Initiated", "FundsHeld"):
            return f"biller says failed but PayLink has it as {state}"
        return ""

    # ---- Unknown payments that the file does not mention (A-13) ------------------------
    def _missing_from_file(self, file: SettlementFile, seen: set, report: ReconciliationReport):
        cutoff = datetime.combine(file.date, self.config.cutoff_time,
                                  tzinfo=ZoneInfo(self.config.timezone))
        for p in self.payments.unknown_payments(file.biller, cutoff):
            if p.reference in seen:
                continue
            state = self.payments.confirm_failed(p.reference, "not in settlement file after cutoff")
            report.resolved_failed += state == "Refunded"

    @staticmethod
    def _d(kind, file, line, p, detail) -> Discrepancy:
        ours = p.bill_amount if p else None
        return Discrepancy(kind, line.reference, file.biller, detail,
                           our_state=p.state if p else None, file_status=line.status.value,
                           our_amount=ours, file_amount=line.amount,
                           variance=(line.amount - ours) if ours is not None else None)
