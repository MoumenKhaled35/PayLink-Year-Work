"""Strategy pattern for fee calculation and agent commission (Section 2.6)."""
from abc import ABC, abstractmethod
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.orm import sessionmaker

from modules.mohamed.models import (
    CENT,
    BillerRow,
    PlatformConfigRow,
    as_utc,
    canonical_biller_code,
    utcnow,
)


class FeeStrategy(ABC):
    @abstractmethod
    def calculate(self, amount: Decimal, cfg: PlatformConfigRow) -> Decimal: ...


class FixedFeeStrategy(FeeStrategy):
    def calculate(self, amount: Decimal, cfg: PlatformConfigRow) -> Decimal:
        return Decimal(str(cfg.fixed_fee_utility)).quantize(CENT, rounding=ROUND_HALF_UP)


class PercentageFeeStrategy(FeeStrategy):
    def calculate(self, amount: Decimal, cfg: PlatformConfigRow) -> Decimal:
        raw = (amount * Decimal(str(cfg.mobile_fee_percent))).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
        minimum = Decimal(str(cfg.mobile_min_fee)).quantize(CENT, rounding=ROUND_HALF_UP)
        return max(minimum, raw)


class TieredFeeStrategy(FeeStrategy):
    def calculate(self, amount: Decimal, cfg: PlatformConfigRow) -> Decimal:
        threshold = Decimal(str(cfg.internet_tier_threshold))
        chosen = cfg.internet_fee_low if amount <= threshold else cfg.internet_fee_high
        return Decimal(str(chosen)).quantize(CENT, rounding=ROUND_HALF_UP)


class PromotionFeeStrategy(FeeStrategy):
    def calculate(self, amount: Decimal, cfg: PlatformConfigRow) -> Decimal:
        return Decimal("0.00")


_STRATEGIES: dict[str, FeeStrategy] = {
    "fixed_utility": FixedFeeStrategy(),
    "percentage_mobile": PercentageFeeStrategy(),
    "tiered_internet": TieredFeeStrategy(),
}


class FeeCommissionService:
    """Implements Moamen's FeePort and computes agent commissions from live DB config."""

    def __init__(self, session_factory: sessionmaker) -> None:
        self._sessions = session_factory

    def quote(self, biller_service_id: str, amount: Decimal) -> Decimal:
        code = canonical_biller_code(biller_service_id)
        now = utcnow()
        with self._sessions() as session:
            cfg = session.get(PlatformConfigRow, 1) or PlatformConfigRow(id=1)
            if self._is_promotion_active(cfg, code, now):
                return PromotionFeeStrategy().calculate(amount, cfg)
            biller = session.get(BillerRow, code)
            category = biller.fee_category if biller else "fixed_utility"
            strategy = _STRATEGIES.get(category, FixedFeeStrategy())
            return strategy.calculate(Decimal(str(amount)), cfg)

    def agent_commission(self, service_fee: Decimal) -> Decimal:
        with self._sessions() as session:
            cfg = session.get(PlatformConfigRow, 1) or PlatformConfigRow(id=1)
            rate = Decimal(str(cfg.agent_commission_rate))
            return (Decimal(str(service_fee)) * rate).quantize(CENT, rounding=ROUND_HALF_UP)

    @staticmethod
    def _is_promotion_active(cfg: PlatformConfigRow, biller_code: str, now) -> bool:
        if not cfg.promo_biller_code or cfg.promo_biller_code.strip().upper() != biller_code:
            return False
        start = as_utc(cfg.promo_start)
        end = as_utc(cfg.promo_end)
        if start is None or end is None:
            return False
        return start <= now <= end