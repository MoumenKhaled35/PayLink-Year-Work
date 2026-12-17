"""Chain of Responsibility fraud checks implementing Moamen's FraudPort."""
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from modules.mohamed.models import (
    AccountRow,
    PlatformConfigRow,
    VelocityEventRow,
    as_utc,
    utcnow,
)


@dataclass
class FraudContext:
    session: object
    account: AccountRow
    cfg: PlatformConfigRow
    amount: Decimal
    now: datetime


class FraudRule(ABC):
    def __init__(self) -> None:
        self._next: Optional["FraudRule"] = None

    def set_next(self, rule: "FraudRule") -> "FraudRule":
        self._next = rule
        return rule

    def check(self, ctx: FraudContext) -> Optional[str]:
        reason = self.evaluate(ctx)
        if reason is not None:
            return reason
        return self._next.check(ctx) if self._next is not None else None

    @abstractmethod
    def evaluate(self, ctx: FraudContext) -> Optional[str]: ...


class BlockedAccountRule(FraudRule):
    def evaluate(self, ctx: FraudContext) -> Optional[str]:
        if ctx.account.is_blocked:
            return "account is blocked"
        until = as_utc(ctx.account.blocked_until)
        if until is not None and until > ctx.now:
            return f"account temporarily blocked until {until.isoformat()}"
        return None


class SinglePaymentLimitRule(FraudRule):
    def evaluate(self, ctx: FraudContext) -> Optional[str]:
        low = Decimal(str(ctx.cfg.min_single_payment))
        high = Decimal(str(ctx.cfg.max_single_payment))
        if ctx.amount < low:
            return f"amount below minimum single payment limit ({low} EGP)"
        if ctx.amount > high:
            return f"amount exceeds maximum single payment limit ({high} EGP)"
        return None


class DailyLimitRule(FraudRule):
    def evaluate(self, ctx: FraudContext) -> Optional[str]:
        limit = (
            Decimal(str(ctx.cfg.verified_daily_limit))
            if ctx.account.verification_level == "verified"
            else Decimal(str(ctx.cfg.basic_daily_limit))
        )
        day_start = ctx.now.astimezone(timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        spent_today = ctx.session.scalar(
            select(func.coalesce(func.sum(VelocityEventRow.amount), 0)).where(
                VelocityEventRow.payer_id == ctx.account.id,
                VelocityEventRow.created_at >= day_start,
            )
        )
        if Decimal(str(spent_today)) + ctx.amount > limit:
            return f"daily limit exceeded ({limit} EGP for {ctx.account.verification_level})"
        return None


class VelocityRule(FraudRule):
    def evaluate(self, ctx: FraudContext) -> Optional[str]:
        window_start = ctx.now - timedelta(seconds=ctx.cfg.velocity_window_seconds)
        count = ctx.session.scalar(
            select(func.count(VelocityEventRow.id)).where(
                VelocityEventRow.payer_id == ctx.account.id,
                VelocityEventRow.created_at >= window_start,
            )
        )
        if int(count or 0) >= ctx.cfg.velocity_max_payments:
            ctx.account.blocked_until = ctx.now + timedelta(minutes=ctx.cfg.velocity_block_minutes)
            return (
                f"velocity limit exceeded (more than {ctx.cfg.velocity_max_payments} payments "
                f"in {ctx.cfg.velocity_window_seconds}s); blocked for "
                f"{ctx.cfg.velocity_block_minutes} minutes"
            )
        return None


class FraudCheckService:
    """Runs the configurable fraud rule chain and records passing attempts."""

    def __init__(self, session_factory: sessionmaker, clock=utcnow) -> None:
        self._sessions = session_factory
        self._clock = clock
        self._lock = threading.RLock()
        head = BlockedAccountRule()
        (
            head.set_next(SinglePaymentLimitRule())
            .set_next(DailyLimitRule())
            .set_next(VelocityRule())
        )
        self._chain = head

    def check(self, payer_id: UUID, total: Decimal) -> Optional[str]:
        now = self._clock()
        amount = Decimal(str(total))
        with self._lock, self._sessions.begin() as session:
            account = session.get(AccountRow, payer_id)
            if account is None:
                return "account not found"
            cfg = session.get(PlatformConfigRow, 1) or PlatformConfigRow(id=1)
            ctx = FraudContext(session=session, account=account, cfg=cfg, amount=amount, now=now)
            reason = self._chain.check(ctx)
            if reason is None:
                session.add(VelocityEventRow(payer_id=payer_id, amount=amount, created_at=now))
            return reason