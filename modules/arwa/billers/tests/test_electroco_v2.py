import json
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from modules.arwa.billers.adapters.electroco import ElectroCoAdapter
from modules.arwa.billers.domain.factory import BillerAdapterFactory
from modules.arwa.billers.domain.models import BillerPaymentRequest
from modules.arwa.billers.domain.service import (
    BillerIntegrationService,
    InMemoryPaymentStateSink,
    TrackedPaymentRecord,
)
from modules.arwa.mock_servers.app import MOCK_TRANSACTIONS, mock_app


@pytest.fixture(autouse=True)
def clear_mock_records() -> None:
    MOCK_TRANSACTIONS.clear()


def test_electroco_v2_piasters_conversion_and_hmac_signing() -> None:
    adapter = ElectroCoAdapter(signing_secret="test-secret")

    assert adapter.pounds_to_piasters(Decimal("350.00")) == 35000
    assert adapter.pounds_to_piasters(Decimal("123.45")) == 12345
    assert adapter.piasters_to_pounds(35000) == Decimal("350.00")

    # Mock server rejects unsigned v2 requests with 401
    client = TestClient(mock_app)
    unsigned_resp = client.get("/mock/electroco/v2/bills/MTR-1001")
    assert unsigned_resp.status_code == 401


def test_electroco_v2_absorbed_without_changing_core_service() -> None:
    """Core service still passes EGP Decimals; adapter handles v2 fields, piasters, HMAC."""
    client = TestClient(mock_app)
    sink = InMemoryPaymentStateSink()
    sink.seed(
        TrackedPaymentRecord(
            payment_ref="PAY-V2-001",
            biller_code="ELECTROCO",
            amount=Decimal("352.50"),
            state="FundsHeld",
        )
    )

    service = BillerIntegrationService(
        factory=BillerAdapterFactory(),
        sink=sink,
        adapter_kwargs={"ELECTROCO": {"base_url": "", "client": client}},
    )

    inquiry = service.inquire_bill("ELECTROCO", "MTR-1001")
    assert inquiry.bill_amount == Decimal("350.00")

    res = service.dispatch_payment(
        BillerPaymentRequest(
            payment_ref="PAY-V2-001",
            biller_code="ELECTROCO",
            service_type="ELECTRICITY",
            account_identifier="MTR-1001",
            amount=Decimal("350.00"),
            bill_amount=Decimal("350.00"),
        )
    )
    assert res.state == "Completed"
    assert res.biller_tx_id is not None
    assert res.biller_tx_id.startswith("ELC-V2-")

    # Verify stored mock record actually received v2 field names and integer piasters
    stored = json.loads(json.dumps(MOCK_TRANSACTIONS["PAY-V2-001"]))
    assert stored["transaction_reference"] == "PAY-V2-001"
    assert stored["amount_piasters"] == 35000
