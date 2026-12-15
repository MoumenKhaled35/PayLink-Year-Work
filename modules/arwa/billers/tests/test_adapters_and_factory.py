from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

from modules.arwa.billers.adapters.aquaco import AquaCoAdapter
from modules.arwa.billers.adapters.electroco import ElectroCoAdapter
from modules.arwa.billers.adapters.topupnet import TopUpNetAdapter
from modules.arwa.billers.domain.factory import BillerAdapterFactory
from modules.arwa.billers.domain.models import (
    BillerOutcome,
    BillerPaymentRequest,
    BillerPaymentResult,
)
from modules.arwa.mock_servers.app import MOCK_TRANSACTIONS, mock_app


@pytest.fixture(autouse=True)
def clear_mock_store() -> None:
    MOCK_TRANSACTIONS.clear()


@pytest.fixture
def mock_client() -> TestClient:
    return TestClient(mock_app)


def test_electroco_adapter_inquiry_and_confirmed_payment(
    mock_client: TestClient,
) -> None:
    adapter = ElectroCoAdapter(base_url="", client=mock_client)

    inquiry = adapter.inquire("MTR-1001")
    assert inquiry.biller_code == "ELECTROCO"
    assert inquiry.bill_amount == Decimal("350.00")

    req = BillerPaymentRequest(
        payment_ref="PAY-ELC-001",
        biller_code="ELECTROCO",
        service_type="ELECTRICITY",
        account_identifier="MTR-1001",
        amount=Decimal("350.00"),
        bill_amount=Decimal("350.00"),
    )
    result = adapter.pay(req)
    assert result.outcome == BillerOutcome.CONFIRMED
    assert result.payment_ref == "PAY-ELC-001"
    assert result.biller_tx_id is not None
    assert result.biller_tx_id.startswith("ELC-")


def test_electroco_adapter_timeout_returns_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def raise_timeout(*args, **kwargs):
        raise httpx.ReadTimeout("Simulated 12s timeout")

    client = httpx.Client(base_url="http://mock-electroco")
    monkeypatch.setattr(client, "post", raise_timeout)

    adapter = ElectroCoAdapter(base_url="http://mock-electroco", client=client)
    req = BillerPaymentRequest(
        payment_ref="PAY-ELC-TIMEOUT",
        biller_code="ELECTROCO",
        service_type="ELECTRICITY",
        account_identifier="MTR-1001",
        amount=Decimal("350.00"),
        bill_amount=Decimal("350.00"),
    )
    result = adapter.pay(req)
    assert result.outcome == BillerOutcome.UNKNOWN_TIMEOUT
    assert result.failure_reason == "BILLER_TIMEOUT"


def test_aquaco_adapter_soap_xml_and_overpay_refusal(
    mock_client: TestClient,
) -> None:
    adapter = AquaCoAdapter(base_url="", client=mock_client)

    inquiry = adapter.inquire("WTR-2001")
    assert inquiry.biller_code == "AQUACO"
    assert inquiry.bill_amount == Decimal("200.00")

    # Overpayment must be refused with standardized reason (FR-15 / A-16)
    overpay_req = BillerPaymentRequest(
        payment_ref="PAY-AQC-OVER",
        biller_code="AQUACO",
        service_type="WATER",
        account_identifier="WTR-2001",
        amount=Decimal("250.00"),
        bill_amount=Decimal("200.00"),
    )
    refused_result = adapter.pay(overpay_req)
    assert refused_result.outcome == BillerOutcome.REFUSED
    assert refused_result.failure_reason == "AMOUNT_ABOVE_BILL"

    # Valid payment succeeds via SOAP XML
    valid_req = BillerPaymentRequest(
        payment_ref="PAY-AQC-OK",
        biller_code="AQUACO",
        service_type="WATER",
        account_identifier="WTR-2001",
        amount=Decimal("200.00"),
        bill_amount=Decimal("200.00"),
    )
    ok_result = adapter.pay(valid_req)
    assert ok_result.outcome == BillerOutcome.CONFIRMED
    assert ok_result.biller_tx_id is not None
    assert ok_result.biller_tx_id.startswith("AQC-")


def test_topupnet_adapter_returns_accepted_async(mock_client: TestClient) -> None:
    adapter = TopUpNetAdapter(
        base_url="",
        callback_url="http://paylink/callbacks/topupnet",
        client=mock_client,
    )
    req = BillerPaymentRequest(
        payment_ref="PAY-TOP-001",
        biller_code="TOPUPNET",
        service_type="MOBILE_TOPUP",
        account_identifier="01012345678",
        amount=Decimal("100.00"),
        bill_amount=Decimal("100.00"),
    )
    result = adapter.pay(req)
    assert result.outcome == BillerOutcome.ACCEPTED_ASYNC
    assert result.payment_ref == "PAY-TOP-001"


def test_biller_adapter_factory_creates_from_config_and_supports_extension(
    mock_client: TestClient,
) -> None:
    factory = BillerAdapterFactory()
    electro = factory.create("electroco", base_url="", client=mock_client)
    aqua = factory.create("aquaco", base_url="", client=mock_client)
    topup = factory.create("topupnet", base_url="", client=mock_client)

    assert isinstance(electro, ElectroCoAdapter)
    assert isinstance(aqua, AquaCoAdapter)
    assert isinstance(topup, TopUpNetAdapter)

    with pytest.raises(ValueError, match="Unknown biller adapter"):
        factory.create("unknown_biller")

    # Extending with a new biller requires only registration + config (Hard Case #8)
    class GasCoAdapter:
        biller_code = "GASCO"

        def __init__(self, base_url: str = "", client=None) -> None:
            self.base_url = base_url

        def inquire(self, account_identifier: str, service_type: str | None = None):
            raise NotImplementedError

        def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
            return BillerPaymentResult(
                outcome=BillerOutcome.CONFIRMED,
                payment_ref=request.payment_ref,
                biller_tx_id="GAS-001",
            )

        def query_status(self, payment_ref: str) -> BillerPaymentResult:
            return BillerPaymentResult(
                outcome=BillerOutcome.CONFIRMED,
                payment_ref=payment_ref,
            )

    factory.register("gasco", GasCoAdapter)
    gas_adapter = factory.create("gasco", base_url="http://gasco")
    res = gas_adapter.pay(
        BillerPaymentRequest(
            payment_ref="PAY-GAS-1",
            biller_code="GASCO",
            service_type="GAS",
            account_identifier="G-99",
            amount=Decimal("80.00"),
            bill_amount=Decimal("80.00"),
        )
    )
    assert res.outcome == BillerOutcome.CONFIRMED
