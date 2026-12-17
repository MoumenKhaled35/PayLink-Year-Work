"""FastAPI endpoints for Accounts, Wallet, Fees, Biller Catalog Admin, and Live Config."""
import json
from datetime import datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from modules.mohamed.accounts import (
    AccountNotFoundError,
    AccountsWalletService,
    DuplicatePhoneError,
)
from modules.mohamed.fees import FeeCommissionService
from modules.mohamed.models import BillerRow, PlatformConfigRow, as_utc

router = APIRouter(prefix="/api", tags=["Accounts, Wallet & Admin"])


class RegisterAccountRequest(BaseModel):
    full_name: str = Field(..., min_length=1, max_length=120)
    phone: str = Field(..., min_length=4, max_length=32)
    email: Optional[str] = None


class TopUpRequest(BaseModel):
    amount: Decimal = Field(..., gt=0)
    source: str = Field(default="card", pattern="^(card|agent_cash)$")
    reference: Optional[str] = None


class BillerCreateRequest(BaseModel):
    biller_code: str = Field(..., min_length=2, max_length=32)
    name: str = Field(..., min_length=2, max_length=100)
    service_type: str = Field(..., min_length=2, max_length=32)
    required_fields: list[str] = Field(default_factory=list)
    fee_category: str = Field(
        default="fixed_utility",
        pattern="^(fixed_utility|percentage_mobile|tiered_internet)$",
    )
    min_amount: Decimal = Field(default=Decimal("5.00"), ge=0)
    max_amount: Decimal = Field(default=Decimal("10000.00"), gt=0)
    is_active: bool = True


class BillerUpdateRequest(BaseModel):
    name: Optional[str] = None
    required_fields: Optional[list[str]] = None
    fee_category: Optional[str] = None
    min_amount: Optional[Decimal] = None
    max_amount: Optional[Decimal] = None
    is_active: Optional[bool] = None


class ConfigUpdateRequest(BaseModel):
    basic_daily_limit: Optional[Decimal] = None
    verified_daily_limit: Optional[Decimal] = None
    min_single_payment: Optional[Decimal] = None
    max_single_payment: Optional[Decimal] = None
    fixed_fee_utility: Optional[Decimal] = None
    mobile_fee_percent: Optional[Decimal] = None
    mobile_min_fee: Optional[Decimal] = None
    internet_tier_threshold: Optional[Decimal] = None
    internet_fee_low: Optional[Decimal] = None
    internet_fee_high: Optional[Decimal] = None
    agent_commission_rate: Optional[Decimal] = None
    velocity_max_payments: Optional[int] = None
    velocity_window_seconds: Optional[int] = None
    velocity_block_minutes: Optional[int] = None
    promo_biller_code: Optional[str] = None
    promo_start: Optional[datetime] = None
    promo_end: Optional[datetime] = None


def get_accounts_service() -> AccountsWalletService:
    raise RuntimeError("AccountsWalletService dependency not configured")


def get_fee_service() -> FeeCommissionService:
    raise RuntimeError("FeeCommissionService dependency not configured")


def get_session_factory():
    raise RuntimeError("session_factory dependency not configured")


def _serialize_biller(b: BillerRow) -> dict:
    return {
        "biller_code": b.biller_code,
        "name": b.name,
        "service_type": b.service_type,
        "required_fields": json.loads(b.required_fields_json or "[]"),
        "fee_category": b.fee_category,
        "min_amount": str(b.min_amount),
        "max_amount": str(b.max_amount),
        "is_active": b.is_active,
    }


def _serialize_config(c: PlatformConfigRow) -> dict:
    return {
        "basic_daily_limit": str(c.basic_daily_limit),
        "verified_daily_limit": str(c.verified_daily_limit),
        "min_single_payment": str(c.min_single_payment),
        "max_single_payment": str(c.max_single_payment),
        "fixed_fee_utility": str(c.fixed_fee_utility),
        "mobile_fee_percent": str(c.mobile_fee_percent),
        "mobile_min_fee": str(c.mobile_min_fee),
        "internet_tier_threshold": str(c.internet_tier_threshold),
        "internet_fee_low": str(c.internet_fee_low),
        "internet_fee_high": str(c.internet_fee_high),
        "agent_commission_rate": str(c.agent_commission_rate),
        "velocity_max_payments": c.velocity_max_payments,
        "velocity_window_seconds": c.velocity_window_seconds,
        "velocity_block_minutes": c.velocity_block_minutes,
        "promo_biller_code": c.promo_biller_code,
        "promo_start": as_utc(c.promo_start).isoformat() if c.promo_start else None,
        "promo_end": as_utc(c.promo_end).isoformat() if c.promo_end else None,
    }


@router.post("/customers", status_code=status.HTTP_201_CREATED)
def register_customer(
    payload: RegisterAccountRequest,
    svc: AccountsWalletService = Depends(get_accounts_service),
):
    try:
        return svc.register_customer(payload.full_name, payload.phone, payload.email)
    except DuplicatePhoneError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/agents", status_code=status.HTTP_201_CREATED)
def create_agent(
    payload: RegisterAccountRequest,
    svc: AccountsWalletService = Depends(get_accounts_service),
):
    try:
        return svc.create_agent(payload.full_name, payload.phone, payload.email)
    except DuplicatePhoneError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/customers/{account_id}")
def get_customer(
    account_id: UUID,
    svc: AccountsWalletService = Depends(get_accounts_service),
):
    try:
        return svc.get_account(account_id)
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/customers/{account_id}/upgrade")
def upgrade_customer(
    account_id: UUID,
    svc: AccountsWalletService = Depends(get_accounts_service),
):
    try:
        return svc.upgrade_customer(account_id)
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/customers/{account_id}/block")
def block_account(
    account_id: UUID,
    svc: AccountsWalletService = Depends(get_accounts_service),
):
    try:
        return svc.set_blocked(account_id, blocked=True)
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/customers/{account_id}/unblock")
def unblock_account(
    account_id: UUID,
    svc: AccountsWalletService = Depends(get_accounts_service),
):
    try:
        return svc.set_blocked(account_id, blocked=False)
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/wallets/{owner_id}")
def get_wallet_balance(
    owner_id: UUID,
    svc: AccountsWalletService = Depends(get_accounts_service),
):
    try:
        return svc.get_balance(owner_id)
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/wallets/{owner_id}/ledger")
def get_wallet_ledger(
    owner_id: UUID,
    svc: AccountsWalletService = Depends(get_accounts_service),
):
    try:
        return svc.get_ledger(owner_id)
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/wallets/{owner_id}/topup")
def topup_wallet(
    owner_id: UUID,
    payload: TopUpRequest,
    svc: AccountsWalletService = Depends(get_accounts_service),
):
    try:
        return svc.topup(owner_id, payload.amount, payload.source, payload.reference)
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/fees/quote")
def quote_fee(
    biller_code: str,
    amount: Decimal,
    fees: FeeCommissionService = Depends(get_fee_service),
):
    if amount <= Decimal("0.00"):
        raise HTTPException(status_code=400, detail="amount must be positive")
    fee = fees.quote(biller_code, amount)
    return {
        "biller_code": biller_code.upper(),
        "bill_amount": str(amount),
        "service_fee": str(fee),
        "total_amount": str(amount + fee),
        "agent_commission": str(fees.agent_commission(fee)),
    }


@router.get("/admin/config")
def get_config(session_factory=Depends(get_session_factory)):
    with session_factory() as session:
        cfg = session.get(PlatformConfigRow, 1)
        return _serialize_config(cfg)


@router.patch("/admin/config")
def update_config(
    payload: ConfigUpdateRequest,
    session_factory=Depends(get_session_factory),
):
    updates = payload.model_dump(exclude_unset=True)
    with session_factory.begin() as session:
        cfg = session.get(PlatformConfigRow, 1)
        for key, value in updates.items():
            setattr(cfg, key, value)
        session.flush()
        return _serialize_config(cfg)


@router.get("/admin/billers")
def list_all_billers(session_factory=Depends(get_session_factory)):
    with session_factory() as session:
        rows = session.scalars(select(BillerRow).order_by(BillerRow.biller_code)).all()
        return [_serialize_biller(b) for b in rows]


@router.post("/admin/billers", status_code=status.HTTP_201_CREATED)
def add_biller(
    payload: BillerCreateRequest,
    session_factory=Depends(get_session_factory),
):
    code = payload.biller_code.strip().upper()
    with session_factory.begin() as session:
        if session.get(BillerRow, code) is not None:
            raise HTTPException(status_code=409, detail=f"Biller already exists: {code}")
        row = BillerRow(
            biller_code=code,
            name=payload.name.strip(),
            service_type=payload.service_type.strip().upper(),
            required_fields_json=json.dumps(payload.required_fields),
            fee_category=payload.fee_category,
            min_amount=payload.min_amount,
            max_amount=payload.max_amount,
            is_active=payload.is_active,
        )
        session.add(row)
        session.flush()
        return _serialize_biller(row)


@router.patch("/admin/billers/{biller_code}")
def update_biller(
    biller_code: str,
    payload: BillerUpdateRequest,
    session_factory=Depends(get_session_factory),
):
    code = biller_code.strip().upper()
    updates = payload.model_dump(exclude_unset=True)
    with session_factory.begin() as session:
        row = session.get(BillerRow, code)
        if row is None:
            raise HTTPException(status_code=404, detail=f"Biller not found: {code}")
        if "required_fields" in updates:
            row.required_fields_json = json.dumps(updates.pop("required_fields"))
        for key, value in updates.items():
            setattr(row, key, value)
        session.flush()
        return _serialize_biller(row)