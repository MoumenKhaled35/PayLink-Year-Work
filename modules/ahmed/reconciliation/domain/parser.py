"""Settlement file format used by PayLink (assumption A-18, to confirm with the billers):
CSV with header `reference,amount,status[,settled_at]`, status PAID or FAILED, amount in EGP.
File name: settlement_<biller_service_id>_<YYYYMMDD>.csv"""
import csv
import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Optional

from reconciliation.domain.models import SettlementFile, SettlementLine, SettlementStatus

REQUIRED_COLUMNS = ("reference", "amount", "status")
FILENAME = re.compile(r"^settlement_(?P<biller>[A-Za-z0-9\-]+)_(?P<day>\d{8})\.csv$")


class SettlementFormatError(Exception):
    """The whole file cannot be trusted (no header, missing column)."""


def parse_settlement_filename(name: str) -> Optional[tuple[str, date]]:
    m = FILENAME.match(name)
    if not m:
        return None
    try:
        return m["biller"], datetime.strptime(m["day"], "%Y%m%d").date()
    except ValueError:
        return None


def parse_settlement_csv(text: str, biller: str, day: date) -> SettlementFile:
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if not reader.fieldnames:
        raise SettlementFormatError("empty settlement file")
    reader.fieldnames = [(name or "").strip().lower() for name in reader.fieldnames]
    missing = [c for c in REQUIRED_COLUMNS if c not in reader.fieldnames]
    if missing:
        raise SettlementFormatError(f"missing column(s): {', '.join(missing)}")
    lines, rejected = [], []
    for row in reader:
        raw = ",".join(str(v) for v in row.values() if v is not None)
        try:
            lines.append(_parse_row(row))
        except ValueError as exc:
            rejected.append((reader.line_num, raw, str(exc)))
    return SettlementFile(biller, day, tuple(lines), tuple(rejected))


def _parse_row(row: dict) -> SettlementLine:
    reference = (row.get("reference") or "").strip()
    if not reference:
        raise ValueError("reference is empty")
    try:
        amount = Decimal((row.get("amount") or "").strip())
    except InvalidOperation:
        raise ValueError("amount is not a number") from None
    if not amount.is_finite() or amount <= 0:
        raise ValueError("amount must be positive")
    try:
        status = SettlementStatus((row.get("status") or "").strip().upper())
    except ValueError:
        raise ValueError("status must be PAID or FAILED") from None
    return SettlementLine(reference, amount, status)
