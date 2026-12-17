"""Accounts and Ledger-based Wallet service implementing Moamen's WalletPort."""
import threading
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from modules.moamen.payments.payments.domain.ports import InsufficientFunds
from modules.mohamed.models import (
    CENT,
    PLATFORM_WALLET_ID,
    AccountRow,
    LedgerEntryRow,
    PlatformConfigRow,
    WalletRow,
    as_utc,
    quantize_money,
)


class AccountNotFoundError(Exception):
    pass


class DuplicatePhoneError(Exception):
    pass


class AccountsWalletService:
    """Balances are always summed from append-only ledger_entries; never overwritten."""

    def __init__(self, session_factory: sessionmaker) -> None:
        self._sessions = session_factory
        self._lock = threading.RLock()

    # ---- Accounts ----------------------------------------------------------------------
    def register_customer(
        self,
        full_name: str,
        phone: str,
        email: str | None = None,
    ) -> dict:
        return self._create_account(full_name=full_name, phone=phone, email=email, role="customer")

    def create_agent(
        self,
        full_name: str,
        phone: str,
        email: str | None = None,
    ) -> dict:
        return self._create_account(
            full_name=full_name,
            phone=phone,
            email=email,
            role="agent",
            verification_level="verified",
        )

    def _create_account(
        self,
        full_name: str,
        phone: str,
        email: str | None,
        role: str,
        verification_level: str = "basic",
    ) -> dict:
        with self._lock, self._sessions.begin() as session:
            existing = session.scalar(select(AccountRow).where(AccountRow.phone == phone))
            if existing is not None:
                raise DuplicatePhoneError(f"Phone already registered: {phone}")
            acc = AccountRow(
                id=uuid4(),
                full_name=full_name.strip(),
                phone=phone.strip(),
                email=email,
                role=role,
                verification_level=verification_level,
            )
            session.add(acc)
            session.flush()
            session.add(WalletRow(owner_id=acc.id, currency="EGP"))
            return self._serialize_account(acc)

    def get_account(self, account_id: UUID) -> dict:
        with self._sessions() as session:
            acc = session.get(AccountRow, account_id)
            if acc is None:
                raise AccountNotFoundError(f"Account not found: {account_id}")
            return self._serialize_account(acc)

    def upgrade_customer(self, account_id: UUID) -> dict:
        with self._lock, self._sessions.begin() as session:
            acc = session.get(AccountRow, account_id)
            if acc is None:
                raise AccountNotFoundError(f"Account not found: {account_id}")
            acc.verification_level = "verified"
            return self._serialize_account(acc)

    def set_blocked(self, account_id: UUID, blocked: bool) -> dict:
        with self._lock, self._sessions.begin() as session:
            acc = session.get(AccountRow, account_id)
            if acc is None:
                raise AccountNotFoundError(f"Account not found: {account_id}")
            acc.is_blocked = blocked
            if not blocked:
                acc.blocked_until = None
            return self._serialize_account(acc)

    # ---- Wallet Queries & Top-up -------------------------------------------------------
    def get_balance(self, owner_id: UUID) -> dict:
        with self._sessions() as session:
            if session.get(WalletRow, owner_id) is None:
                raise AccountNotFoundError(f"Wallet not found: {owner_id}")
            available, held = self._sum_balances(session, owner_id)
            return {
                "owner_id": str(owner_id),
                "currency": "EGP",
                "available_balance": str(available),
                "held_balance": str(held),
            }

    def get_ledger(self, owner_id: UUID) -> list[dict]:
        with self._sessions() as session:
            if session.get(WalletRow, owner_id) is None:
                raise AccountNotFoundError(f"Wallet not found: {owner_id}")
            rows = session.scalars(
                select(LedgerEntryRow)
                .where(LedgerEntryRow.wallet_owner_id == owner_id)
                .order_by(LedgerEntryRow.created_at, LedgerEntryRow.id)
            ).all()
            return [
                {
                    "id": str(r.id),
                    "entry_type": r.entry_type,
                    "available_delta": str(quantize_money(r.available_delta)),
                    "held_delta": str(quantize_money(r.held_delta)),
                    "reference": r.reference,
                    "description": r.description,
                    "created_at": as_utc(r.created_at).isoformat(),
                }
                for r in rows
            ]

    def topup(
        self,
        owner_id: UUID,
        amount: Decimal,
        source: str = "card",
        reference: str | None = None,
    ) -> dict:
        amount = quantize_money(amount)
        if amount <= Decimal("0.00"):
            raise ValueError("Top-up amount must be greater than 0.00 EGP")
        ref = reference or f"TOPUP-{uuid4().hex[:10].upper()}"
        with self._lock, self._sessions.begin() as session:
            self._lock_wallet(session, owner_id)
            if not self._entry_exists(session, owner_id, "TOPUP", ref):
                session.add(
                    LedgerEntryRow(
                        wallet_owner_id=owner_id,
                        entry_type="TOPUP",
                        available_delta=amount,
                        held_delta=Decimal("0.00"),
                        reference=ref,
                        description=f"Wallet top-up via {source}",
                    )
                )
                session.flush()
            available, held = self._sum_balances(session, owner_id)
            return {
                "owner_id": str(owner_id),
                "reference": ref,
                "available_balance": str(available),
                "held_balance": str(held),
            }

    # ---- Moamen WalletPort -------------------------------------------------------------
    def hold(self, payer_id: UUID, amount: Decimal, reference: str) -> None:
        amount = quantize_money(amount)
        with self._lock, self._sessions.begin() as session:
            wallet = session.scalar(
                select(WalletRow).where(WalletRow.owner_id == payer_id).with_for_update()
            )
            if wallet is None:
                raise InsufficientFunds("wallet not found")
            if self._entry_exists(session, payer_id, "HOLD", reference):
                return
            available, _ = self._sum_balances(session, payer_id)
            if available < amount:
                raise InsufficientFunds("insufficient funds")
            session.add(
                LedgerEntryRow(
                    wallet_owner_id=payer_id,
                    entry_type="HOLD",
                    available_delta=-amount,
                    held_delta=amount,
                    reference=reference,
                    description="Funds held before biller call",
                )
            )

    def capture(
        self,
        payer_id: UUID,
        total: Decimal,
        fee: Decimal,
        reference: str,
        agent_id: Optional[UUID],
    ) -> None:
        total = quantize_money(total)
        fee = quantize_money(fee)
        with self._lock, self._sessions.begin() as session:
            self._lock_wallet(session, payer_id)
            if self._entry_exists(session, payer_id, "CAPTURE", reference):
                return
            session.add(
                LedgerEntryRow(
                    wallet_owner_id=payer_id,
                    entry_type="CAPTURE",
                    available_delta=Decimal("0.00"),
                    held_delta=-total,
                    reference=reference,
                    description="Held funds captured on payment completion",
                )
            )
            if fee > Decimal("0.00"):
                session.add(
                    LedgerEntryRow(
                        wallet_owner_id=PLATFORM_WALLET_ID,
                        entry_type="FEE_INCOME",
                        available_delta=fee,
                        held_delta=Decimal("0.00"),
                        reference=reference,
                        description="Service fee income",
                    )
                )
                if agent_id is not None:
                    cfg = session.get(PlatformConfigRow, 1)
                    rate = cfg.agent_commission_rate if cfg else Decimal("0.4000")
                    commission = (fee * rate).quantize(CENT, rounding=ROUND_HALF_UP)
                    if commission > Decimal("0.00") and session.get(WalletRow, agent_id):
                        session.add(
                            LedgerEntryRow(
                                wallet_owner_id=agent_id,
                                entry_type="COMMISSION",
                                available_delta=commission,
                                held_delta=Decimal("0.00"),
                                reference=reference,
                                description="Agent commission (40% of fee)",
                            )
                        )
                        session.add(
                            LedgerEntryRow(
                                wallet_owner_id=PLATFORM_WALLET_ID,
                                entry_type="COMMISSION_PAYOUT",
                                available_delta=-commission,
                                held_delta=Decimal("0.00"),
                                reference=reference,
                                description="Agent commission payout",
                            )
                        )

    def release(self, payer_id: UUID, amount: Decimal, reference: str) -> None:
        amount = quantize_money(amount)
        with self._lock, self._sessions.begin() as session:
            self._lock_wallet(session, payer_id)
            if not self._entry_exists(session, payer_id, "HOLD", reference):
                return
            if self._entry_exists(session, payer_id, "HOLD_RELEASE", reference):
                return
            session.add(
                LedgerEntryRow(
                    wallet_owner_id=payer_id,
                    entry_type="HOLD_RELEASE",
                    available_delta=amount,
                    held_delta=-amount,
                    reference=reference,
                    description="Held funds released after failure",
                )
            )

    # ---- Helpers -----------------------------------------------------------------------
    def _lock_wallet(self, session, owner_id: UUID) -> WalletRow:
        wallet = session.scalar(
            select(WalletRow).where(WalletRow.owner_id == owner_id).with_for_update()
        )
        if wallet is None:
            raise AccountNotFoundError(f"Wallet not found: {owner_id}")
        return wallet

    @staticmethod
    def _entry_exists(session, owner_id: UUID, entry_type: str, reference: str) -> bool:
        stmt = select(LedgerEntryRow.id).where(
            LedgerEntryRow.wallet_owner_id == owner_id,
            LedgerEntryRow.entry_type == entry_type,
            LedgerEntryRow.reference == reference,
        )
        return session.scalar(stmt) is not None

    @staticmethod
    def _sum_balances(session, owner_id: UUID) -> tuple[Decimal, Decimal]:
        avail, held = session.execute(
            select(
                func.coalesce(func.sum(LedgerEntryRow.available_delta), 0),
                func.coalesce(func.sum(LedgerEntryRow.held_delta), 0),
            ).where(LedgerEntryRow.wallet_owner_id == owner_id)
        ).one()
        return quantize_money(Decimal(str(avail))), quantize_money(Decimal(str(held)))

    @staticmethod
    def _serialize_account(acc: AccountRow) -> dict:
        return {
            "id": str(acc.id),
            "full_name": acc.full_name,
            "phone": acc.phone,
            "email": acc.email,
            "role": acc.role,
            "verification_level": acc.verification_level,
            "is_blocked": acc.is_blocked,
            "blocked_until": as_utc(acc.blocked_until).isoformat() if acc.blocked_until else None,
            "created_at": as_utc(acc.created_at).isoformat(),
        }