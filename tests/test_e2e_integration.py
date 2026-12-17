"""End-to-end tests exercising all 4 modules wired through app/main.py."""

import tempfile
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from modules.arwa.billers.domain.factory import BillerAdapterFactory
from modules.arwa.billers.domain.models import (
    BillerInquiryResult,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPaymentResult,
)
from reconciliation.container import sqlalchemy_gateway


class _StubAdapter:
    def __init__(self, biller_code: str, outcome: BillerOutcome, reason: str = "") -> None:
        self.biller_code = biller_code
        self.outcome = outcome
        self.reason = reason

    def inquire(self, account_identifier: str, service_type: str | None = None):
        return BillerInquiryResult(
            biller_code=self.biller_code,
            service_type=service_type or "UTILITY",
            account_identifier=account_identifier,
            bill_amount=Decimal("350.00"),
        )

    def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        return BillerPaymentResult(
            outcome=self.outcome,
            payment_ref=request.payment_ref,
            biller_tx_id=f"TX-{request.payment_ref}",
            failure_reason=self.reason or None,
        )

    def query_status(self, payment_ref: str) -> BillerPaymentResult:
        return BillerPaymentResult(
            outcome=self.outcome,
            payment_ref=payment_ref,
            biller_tx_id=f"TX-{payment_ref}",
            failure_reason=self.reason or None,
        )


def _factory(electroco_outcome: BillerOutcome) -> BillerAdapterFactory:
    factory = BillerAdapterFactory()
    factory.register(
        "electroco",
        lambda **_: _StubAdapter("ELECTROCO", electroco_outcome),
    )
    factory.register(
        "aquaco",
        lambda **_: _StubAdapter("AQUACO", BillerOutcome.REFUSED, "OVERPAY"),
    )
    factory.register(
        "topupnet",
        lambda **_: _StubAdapter("TOPUPNET", BillerOutcome.ACCEPTED_ASYNC),
    )
    return factory


def test_e2e_happy_path_idempotency_refusal_async_callback_and_live_config():
    with tempfile.TemporaryDirectory() as tmp:
        db_url = f"sqlite:///{(Path(tmp) / 'e2e.db').as_posix()}"
        app = create_app(
            env={"TOPUPNET_CALLBACK_SECRET": "test-secret"},
            database_url=db_url,
            factory=_factory(BillerOutcome.CONFIRMED),
        )
        with TestClient(app) as client:
            rt = app.state.ensure_runtime()
            seen_events: list[str] = []
            for evt_name in (
                "PaymentCompleted",
                "PaymentFailed",
                "PaymentPending",
                "CriticalDiscrepancyDetected",
            ):
                rt.events.subscribe(evt_name, lambda ev, _n=evt_name: seen_events.append(_n))

            cid = client.post(
                "/api/customers", json={"full_name": "Arwa", "phone": "01011111111"}
            ).json()["id"]
            assert (
                client.post(f"/api/wallets/{cid}/topup", json={"amount": "2000.00"}).status_code
                == 200
            )

            # Happy path: ElectroCo 350.00 + 2.50 fee = 352.50
            pay_body = {
                "customer_id": cid,
                "biller_service_id": "ELECTROCO",
                "account_identifier": "MTR-1001",
                "bill_amount": "350.00",
            }
            r1 = client.post("/api/payments/", json=pay_body, headers={"Idempotency-Key": "k-1"})
            assert r1.status_code == 200
            assert r1.json()["state"] == "Completed"
            assert r1.json()["service_fee"] == "2.50"
            assert r1.json()["total_amount"] == "352.50"

            # Idempotent replay & conflict
            r_dup = client.post("/api/payments/", json=pay_body, headers={"Idempotency-Key": "k-1"})
            assert r_dup.json()["reference"] == r1.json()["reference"]
            bad_body = {**pay_body, "bill_amount": "400.00"}
            assert (
                client.post(
                    "/api/payments/", json=bad_body, headers={"Idempotency-Key": "k-1"}
                ).status_code
                == 409
            )

            # Refusal releases hold: AquaCo
            r_ref = client.post(
                "/api/payments/",
                json={
                    "customer_id": cid,
                    "biller_service_id": "AQUACO",
                    "account_identifier": "WTR-22",
                    "bill_amount": "100.00",
                },
                headers={"Idempotency-Key": "k-2"},
            )
            assert r_ref.json()["state"] == "Refunded"

            # Async TopUpNet + callback auth + duplicate ignore + conflict flag
            r_async = client.post(
                "/api/payments/",
                json={
                    "customer_id": cid,
                    "biller_service_id": "TOPUPNET",
                    "account_identifier": "01022222222",
                    "bill_amount": "100.00",
                },
                headers={"Idempotency-Key": "k-3"},
            )
            assert r_async.json()["state"] == "SentToBiller"
            topup_ref = r_async.json()["reference"]

            assert (
                client.post(
                    "/callbacks/topupnet",
                    json={"payment_ref": topup_ref, "status": "success"},
                    headers={"X-Callback-Secret": "wrong"},
                ).status_code
                == 401
            )
            cb_ok = client.post(
                "/callbacks/topupnet",
                json={"payment_ref": topup_ref, "status": "success"},
                headers={"X-Callback-Secret": "test-secret"},
            )
            assert cb_ok.json()["action"] == "COMPLETED"
            assert cb_ok.json()["state"] == "Completed"

            cb_dup = client.post(
                "/callbacks/topupnet",
                json={"payment_ref": topup_ref, "status": "success"},
                headers={"X-Callback-Secret": "test-secret"},
            )
            assert cb_dup.json()["action"] == "IGNORED_DUPLICATE"

            cb_conflict = client.post(
                "/callbacks/topupnet",
                json={"payment_ref": topup_ref, "status": "failed", "reason": "LATE"},
                headers={"X-Callback-Secret": "test-secret"},
            )
            assert cb_conflict.json()["action"] == "CONFLICT_FLAGGED"

            bal = client.get(f"/api/wallets/{cid}").json()
            assert (bal["available_balance"], bal["held_balance"]) == ("1546.00", "0.00")

            # Live config updates fee strategy immediately
            client.patch("/api/admin/config", json={"fixed_fee_utility": "5.00"})
            quote = client.get("/api/fees/quote?biller_code=ELECTROCO&amount=350").json()
            assert quote["service_fee"] == "5.00"

            assert "PaymentCompleted" in seen_events
            assert "PaymentFailed" in seen_events
            assert "CriticalDiscrepancyDetected" in seen_events


def test_e2e_timeout_unknown_and_reconciliation_settlement():
    with tempfile.TemporaryDirectory() as tmp:
        db_url = f"sqlite:///{(Path(tmp) / 'recon.db').as_posix()}"
        app = create_app(
            env={"TOPUPNET_CALLBACK_SECRET": "test-secret"},
            database_url=db_url,
            factory=_factory(BillerOutcome.UNKNOWN_TIMEOUT),
        )
        with TestClient(app) as client:
            rt = app.state.ensure_runtime()
            cid = client.post(
                "/api/customers", json={"full_name": "Omar", "phone": "01033333333"}
            ).json()["id"]
            client.post(f"/api/wallets/{cid}/topup", json={"amount": "1000.00"})

            res = client.post(
                "/api/payments/",
                json={
                    "customer_id": cid,
                    "biller_service_id": "ELECTROCO",
                    "account_identifier": "MTR-900",
                    "bill_amount": "350.00",
                },
                headers={"Idempotency-Key": "k-timeout"},
            ).json()
            assert res["state"] == "Unknown"
            ref = res["reference"]
            assert len(rt.scheduler.scheduled) == 1
            assert rt.scheduler.scheduled[0][1] == 60

            bal_held = client.get(f"/api/wallets/{cid}").json()
            assert (bal_held["available_balance"], bal_held["held_balance"]) == ("647.50", "352.50")

            # Reconciliation resolves Unknown payment and captures real ledger hold
            gw = sqlalchemy_gateway(rt.payments)
            assert gw.confirm_paid(ref) == "Completed"
            bal_done = client.get(f"/api/wallets/{cid}").json()
            assert (bal_done["available_balance"], bal_done["held_balance"]) == ("647.50", "0.00")
