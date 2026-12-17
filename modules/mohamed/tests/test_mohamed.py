"""Unit & concurrency tests for Mohamed's module (includes Hard Case #4)."""
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from modules.moamen.payments.payments.domain.ports import InsufficientFunds
from modules.mohamed.accounts import AccountsWalletService
from modules.mohamed.fees import FeeCommissionService
from modules.mohamed.fraud import FraudCheckService
from modules.mohamed.models import (
    PLATFORM_WALLET_ID,
    MohamedBase,
    PlatformConfigRow,
    seed_defaults,
)
from modules.mohamed.router import (
    get_accounts_service,
    get_fee_service,
    get_session_factory,
    router,
)


class MohamedModuleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db_path = Path(self.tmp.name) / "mohamed.db"
        self.engine = create_engine(
            f"sqlite:///{db_path}", connect_args={"check_same_thread": False}
        )
        MohamedBase.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        seed_defaults(self.sessions)
        self.accounts = AccountsWalletService(self.sessions)
        self.fees = FeeCommissionService(self.sessions)
        self.clock_now = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
        self.fraud = FraudCheckService(self.sessions, clock=lambda: self.clock_now)

    def tearDown(self):
        self.engine.dispose()
        self.tmp.cleanup()

    def test_fee_strategies_promotion_and_commission(self):
        self.assertEqual(self.fees.quote("ELECTROCO", Decimal("350.00")), Decimal("2.50"))
        self.assertEqual(self.fees.quote("AQUACO", Decimal("120.00")), Decimal("2.50"))
        self.assertEqual(self.fees.quote("TOPUPNET", Decimal("100.00")), Decimal("1.50"))
        self.assertEqual(self.fees.quote("TOPUPNET", Decimal("20.00")), Decimal("1.00"))
        self.assertEqual(self.fees.quote("NETCO", Decimal("200.00")), Decimal("2.00"))
        self.assertEqual(self.fees.quote("NETCO", Decimal("250.00")), Decimal("4.00"))
        self.assertEqual(self.fees.agent_commission(Decimal("2.50")), Decimal("1.00"))

        with self.sessions.begin() as s:
            cfg = s.get(PlatformConfigRow, 1)
            cfg.promo_biller_code = "ELECTROCO"
            cfg.promo_start = datetime.now(timezone.utc) - timedelta(days=1)
            cfg.promo_end = datetime.now(timezone.utc) + timedelta(days=1)

        self.assertEqual(self.fees.quote("ELECTROCO", Decimal("350.00")), Decimal("0.00"))
        self.assertEqual(self.fees.agent_commission(Decimal("0.00")), Decimal("0.00"))

    def test_fraud_chain_limits_and_velocity_block(self):
        cust = UUID(self.accounts.register_customer("Sara", "01000000001")["id"])
        self.assertIsNotNone(self.fraud.check(cust, Decimal("4.00")))
        self.assertIsNotNone(self.fraud.check(cust, Decimal("10001.00")))
        self.assertIsNotNone(self.fraud.check(cust, Decimal("5001.00")))

        self.accounts.upgrade_customer(cust)
        for _ in range(5):
            self.assertIsNone(self.fraud.check(cust, Decimal("100.00")))

        # 6th payment within 60 seconds triggers 10-minute block
        reason = self.fraud.check(cust, Decimal("100.00"))
        self.assertIn("velocity limit exceeded", reason)
        self.assertIn("temporarily blocked", self.fraud.check(cust, Decimal("100.00")))

        self.accounts.set_blocked(cust, blocked=True)
        self.assertEqual(self.fraud.check(cust, Decimal("100.00")), "account is blocked")
        self.accounts.set_blocked(cust, blocked=False)
        self.clock_now = self.clock_now + timedelta(minutes=11)
        self.assertIsNone(self.fraud.check(cust, Decimal("100.00")))

    def test_ledger_balance_capture_and_agent_commission_idempotency(self):
        agent = UUID(self.accounts.create_agent("Shop", "01000000002")["id"])
        self.accounts.topup(agent, Decimal("500.00"), source="agent_cash", reference="TOP-1")
        self.accounts.hold(agent, Decimal("352.50"), "PAY-1")
        self.accounts.hold(agent, Decimal("352.50"), "PAY-1")  # duplicate hold ignored
        self.assertEqual(
            self.accounts.get_balance(agent)["available_balance"],
            "147.50",
        )
        self.accounts.capture(agent, Decimal("352.50"), Decimal("2.50"), "PAY-1", agent)
        self.accounts.capture(agent, Decimal("352.50"), Decimal("2.50"), "PAY-1", agent)
        bal = self.accounts.get_balance(agent)
        self.assertEqual((bal["available_balance"], bal["held_balance"]), ("148.50", "0.00"))
        plat = self.accounts.get_balance(PLATFORM_WALLET_ID)
        self.assertEqual(plat["available_balance"], "1.50")

    def test_hard_case_4_concurrent_holds_never_go_negative(self):
        cust = UUID(self.accounts.register_customer("Omar", "01000000003")["id"])
        self.accounts.topup(cust, Decimal("400.00"))
        barrier = threading.Barrier(2)
        outcomes: list[str] = []
        lock = threading.Lock()

        def try_hold(ref: str) -> None:
            barrier.wait()
            try:
                self.accounts.hold(cust, Decimal("352.50"), ref)
                result = "OK"
            except InsufficientFunds:
                result = "INSUFFICIENT"
            with lock:
                outcomes.append(result)

        t1 = threading.Thread(target=try_hold, args=("PAY-CONC-1",))
        t2 = threading.Thread(target=try_hold, args=("PAY-CONC-2",))
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        self.assertEqual(sorted(outcomes), ["INSUFFICIENT", "OK"])
        bal = self.accounts.get_balance(cust)
        self.assertEqual((bal["available_balance"], bal["held_balance"]), ("47.50", "352.50"))
        self.assertGreaterEqual(Decimal(bal["available_balance"]), Decimal("0.00"))

    def test_router_endpoints_and_live_config(self):
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_accounts_service] = lambda: self.accounts
        app.dependency_overrides[get_fee_service] = lambda: self.fees
        app.dependency_overrides[get_session_factory] = lambda: self.sessions
        client = TestClient(app)

        r = client.post("/api/customers", json={"full_name": "Mona", "phone": "01000000004"})
        self.assertEqual(r.status_code, 201)
        cid = r.json()["id"]
        self.assertEqual(
            client.post(f"/api/wallets/{cid}/topup", json={"amount": "100.00"}).status_code,
            200,
        )
        self.assertEqual(
            client.get("/api/fees/quote?biller_code=ELECTROCO&amount=350").json()["service_fee"],
            "2.50",
        )
        client.patch("/api/admin/config", json={"fixed_fee_utility": "5.00"})
        self.assertEqual(
            client.get("/api/fees/quote?biller_code=ELECTROCO&amount=350").json()["service_fee"],
            "5.00",
        )
        self.assertEqual(
            client.post(
                "/api/admin/billers",
                json={
                    "biller_code": "GASCO",
                    "name": "GasCo",
                    "service_type": "GAS",
                    "required_fields": ["meter_number"],
                },
            ).status_code,
            201,
        )
        self.assertEqual(
            client.patch("/api/admin/billers/GASCO", json={"is_active": False}).json()["is_active"],
            False,
        )