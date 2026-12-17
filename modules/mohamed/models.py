"""SQLAlchemy models and default seed data for Accounts, Wallet, Billers, and Config."""
import json
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    select,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

PLATFORM_WALLET_ID = UUID("00000000-0000-0000-0000-000000000001")
CENT = Decimal("0.01")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def quantize_money(value: Decimal | None) -> Decimal:
    return (value or Decimal("0.00")).quantize(CENT)


class MohamedBase(DeclarativeBase):
    pass


class AccountRow(MohamedBase):
    __tablename__ = "accounts"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    phone: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="customer")
    verification_level: Mapped[str] = mapped_column(String(20), nullable=False, default="basic")
    is_blocked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class WalletRow(MohamedBase):
    __tablename__ = "wallets"

    owner_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("accounts.id", ondelete="RESTRICT"), primary_key=True
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="EGP")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class LedgerEntryRow(MohamedBase):
    __tablename__ = "ledger_entries"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    wallet_owner_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("wallets.owner_id", ondelete="RESTRICT"), index=True
    )
    entry_type: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    available_delta: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    held_delta: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    reference: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    __table_args__ = (
        UniqueConstraint(
            "wallet_owner_id",
            "entry_type",
            "reference",
            name="uq_ledger_wallet_type_ref",
        ),
    )


class BillerRow(MohamedBase):
    __tablename__ = "billers"

    biller_code: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    service_type: Mapped[str] = mapped_column(String(32), nullable=False)
    required_fields_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    fee_category: Mapped[str] = mapped_column(String(30), nullable=False, default="fixed_utility")
    min_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("5.00")
    )
    max_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("10000.00")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class PlatformConfigRow(MohamedBase):
    __tablename__ = "platform_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    basic_daily_limit: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("5000.00")
    )
    verified_daily_limit: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("30000.00")
    )
    min_single_payment: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("5.00")
    )
    max_single_payment: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("10000.00")
    )
    fixed_fee_utility: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("2.50")
    )
    mobile_fee_percent: Mapped[Decimal] = mapped_column(
        Numeric(6, 4), nullable=False, default=Decimal("0.0150")
    )
    mobile_min_fee: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("1.00")
    )
    internet_tier_threshold: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("200.00")
    )
    internet_fee_low: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("2.00")
    )
    internet_fee_high: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("4.00")
    )
    agent_commission_rate: Mapped[Decimal] = mapped_column(
        Numeric(6, 4), nullable=False, default=Decimal("0.4000")
    )
    velocity_max_payments: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    velocity_window_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    velocity_block_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    promo_biller_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    promo_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    promo_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class VelocityEventRow(MohamedBase):
    __tablename__ = "velocity_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    payer_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), index=True, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, nullable=False, default=utcnow
    )


DEFAULT_BILLERS = (
    {
        "biller_code": "ELECTROCO",
        "name": "ElectroCo Electricity",
        "service_type": "ELECTRICITY",
        "required_fields_json": json.dumps(["meter_number"]),
        "fee_category": "fixed_utility",
    },
    {
        "biller_code": "AQUACO",
        "name": "AquaCo Water Utility",
        "service_type": "WATER",
        "required_fields_json": json.dumps(["account_id"]),
        "fee_category": "fixed_utility",
    },
    {
        "biller_code": "TOPUPNET",
        "name": "TopUpNet Mobile Top-Up",
        "service_type": "MOBILE_TOPUP",
        "required_fields_json": json.dumps(["phone_number"]),
        "fee_category": "percentage_mobile",
    },
    {
        "biller_code": "NETCO",
        "name": "NetCo Internet Batch",
        "service_type": "INTERNET",
        "required_fields_json": json.dumps(["account_id"]),
        "fee_category": "tiered_internet",
    },
)

BILLER_CODE_ALIASES: dict[str, str] = {
    "ELECTROCO": "ELECTROCO",
    "ELECTRO-1": "ELECTROCO",
    "ELECTRICITY": "ELECTROCO",
    "AQUACO": "AQUACO",
    "AQUA-1": "AQUACO",
    "WATER": "AQUACO",
    "TOPUPNET": "TOPUPNET",
    "TOPUP-1": "TOPUPNET",
    "MOBILE": "TOPUPNET",
    "MOBILE_TOPUP": "TOPUPNET",
    "NETCO": "NETCO",
    "NET-1": "NETCO",
    "INTERNET": "NETCO",
}


def canonical_biller_code(biller_service_id: str) -> str:
    key = biller_service_id.strip().upper()
    return BILLER_CODE_ALIASES.get(key, key)


def seed_defaults(session_factory) -> None:
    """Create platform fee wallet, default config row, and initial biller catalog once."""
    with session_factory.begin() as session:
        if session.get(AccountRow, PLATFORM_WALLET_ID) is None:
            session.add(
                AccountRow(
                    id=PLATFORM_WALLET_ID,
                    full_name="PayLink Fee Income",
                    phone="SYSTEM-FEES",
                    role="system",
                    verification_level="verified",
                )
            )
            session.flush()
        if session.get(WalletRow, PLATFORM_WALLET_ID) is None:
            session.add(WalletRow(owner_id=PLATFORM_WALLET_ID, currency="EGP"))

        if session.get(PlatformConfigRow, 1) is None:
            session.add(PlatformConfigRow(id=1))

        existing_codes = set(session.scalars(select(BillerRow.biller_code)).all())
        for spec in DEFAULT_BILLERS:
            if spec["biller_code"] not in existing_codes:
                session.add(BillerRow(**spec))