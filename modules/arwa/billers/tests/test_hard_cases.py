from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

from modules.arwa.billers.domain.factory import BillerAdapterFactory
from modules.arwa.billers.domain.models import (
    BillerInquiryResult,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPaymentResult,
)
from modules.arwa.billers.domain.service import (
    BillerIntegrationConfig,
    BillerIntegrationService,
    InMemoryPaymentStateSink,
    TopUpNetCallbackPayload,
    TrackedPaymentRecord,
)
from modules.arwa.mock_servers.app import MOCK_TRANSACTIONS, mock_app


@pytest.fixture(autouse=True)
def reset_mock_transactions() -> None:
    MOCK_TRANSACTIONS.clear()


def test_hard_case_2_electroco_timeout_sets_unknown_and_retries_without_refund() -> None:
    """Hard Case #2: 12s ElectroCo delay hits 10s timeout -> Unknown, funds stay held."""
    timeout_client = httpx.Client(base_url="http://mock-electroco")

    def simulate_12s_timeout(*args, **kwargs):
        raise httpx.ReadTimeout("ElectroCo exceeded 10s timeout (took 12s)")

    timeout_client.post = simulate_12s_timeout  # type: ignore[method-assign]

    sink = InMemoryPaymentStateSink()
    sink.seed(
        TrackedPaymentRecord(
            payment_ref="PAY-HC2-001",
            biller_code="ELECTROCO",
            amount=Decimal("352.50"),
            state="FundsHeld",
        )
    )

    service = BillerIntegrationService(
        factory=BillerAdapterFactory(),
        sink=sink,
        config=BillerIntegrationConfig(biller_timeout_seconds=10.0, max_retries=3),
        adapter_kwargs={"ELECTROCO": {"base_url": "", "client": timeout_client}},
    )

    dispatch_res = service.dispatch_payment(
        BillerPaymentRequest(
            payment_ref="PAY-HC2-001",
            biller_code="ELECTROCO",
            service_type="ELECTRICITY",
            account_identifier="MTR-1001",
            amount=Decimal("350.00"),
            bill_amount=Decimal("350.00"),
        )
    )

    assert dispatch_res.state == "Unknown"
    assert dispatch_res.message == "Payment is being processed"
    record = sink.get_payment("PAY-HC2-001")
    assert record is not None
    assert record.state == "Unknown"
    assert sink.notifications_sent == []

    # Re-query up to 3 times (1, 5, 15 min) while still Unknown -> waits for reconciliation
    mock_client = TestClient(mock_app)
    service.adapter_kwargs["ELECTROCO"] = {"base_url": "", "client": mock_client}

    r1 = service.retry_unknown_payment("PAY-HC2-001")
    assert r1.state == "Unknown" and r1.retry_count == 1 and r1.next_retry_in_minutes == 5

    r2 = service.retry_unknown_payment("PAY-HC2-001")
    assert r2.state == "Unknown" and r2.retry_count == 2 and r2.next_retry_in_minutes == 15

    r3 = service.retry_unknown_payment("PAY-HC2-001")
    assert r3.state == "Unknown" and r3.retry_count == 3
    assert r3.waiting_for_reconciliation is True


def test_hard_case_3_aquaco_refusal_releases_hold_and_notifies_customer() -> None:
    """Hard Case #3: AquaCo XML refusal -> Failed -> Refunded + clear SMS reason."""
    mock_client = TestClient(mock_app)
    sink = InMemoryPaymentStateSink()
    sink.seed(
        TrackedPaymentRecord(
            payment_ref="PAY-HC3-001",
            biller_code="AQUACO",
            amount=Decimal("252.50"),
            state="FundsHeld",
        )
    )

    service = BillerIntegrationService(
        factory=BillerAdapterFactory(),
        sink=sink,
        adapter_kwargs={"AQUACO": {"base_url": "", "client": mock_client}},
    )

    res = service.dispatch_payment(
        BillerPaymentRequest(
            payment_ref="PAY-HC3-001",
            biller_code="AQUACO",
            service_type="WATER",
            account_identifier="WTR-2001",
            amount=Decimal("250.00"),
            bill_amount=Decimal("200.00"),
        )
    )

    assert res.state == "Refunded"
    assert res.failure_reason == "AMOUNT_ABOVE_BILL"
    assert len(sink.notifications_sent) == 1
    assert sink.notifications_sent[0]["type"] == "FAILED_REFUNDED"
    assert sink.notifications_sent[0]["reason"] == "AMOUNT_ABOVE_BILL"


def test_hard_case_6_topupnet_duplicate_success_callback_is_ignored() -> None:
    """Hard Case #6: TopUpNet sends 'success' callback twice -> completes once."""
    sink = InMemoryPaymentStateSink()
    sink.seed(
        TrackedPaymentRecord(
            payment_ref="PAY-HC6-001",
            biller_code="TOPUPNET",
            amount=Decimal("101.50"),
            state="SentToBiller",
        )
    )

    config = BillerIntegrationConfig(topupnet_callback_secret="topupnet-secret-key")
    service = BillerIntegrationService(
        factory=BillerAdapterFactory(),
        sink=sink,
        config=config,
    )

    payload = TopUpNetCallbackPayload(
        payment_ref="PAY-HC6-001",
        status="success",
        biller_tx_id="TOP-99887766",
    )

    first_res = service.handle_topupnet_callback(
        payload=payload, provided_secret="topupnet-secret-key"
    )
    assert first_res.action == "COMPLETED"
    assert first_res.state == "Completed"
    assert len(sink.notifications_sent) == 1

    second_res = service.handle_topupnet_callback(
        payload=payload, provided_secret="topupnet-secret-key"
    )
    assert second_res.action == "IGNORED_DUPLICATE"
    assert second_res.state == "Completed"
    assert len(sink.notifications_sent) == 1


def test_hard_case_8_adding_new_biller_requires_only_adapter_and_config() -> None:
    """Hard Case #8: Add GasCo biller via adapter + config without touching core modules."""

    class GasCoAdapter:
        biller_code = "GASCO"

        def __init__(self, timeout: float = 10.0) -> None:
            self.timeout = timeout

        def inquire(
            self, account_identifier: str, service_type: str | None = None
        ) -> BillerInquiryResult:
            return BillerInquiryResult(
                biller_code=self.biller_code,
                service_type=service_type or "GAS",
                account_identifier=account_identifier,
                bill_amount=Decimal("120.00"),
            )

        def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
            return BillerPaymentResult(
                outcome=BillerOutcome.CONFIRMED,
                payment_ref=request.payment_ref,
                biller_tx_id="GAS-554433",
            )

        def query_status(self, payment_ref: str) -> BillerPaymentResult:
            return BillerPaymentResult(
                outcome=BillerOutcome.CONFIRMED,
                payment_ref=payment_ref,
                biller_tx_id="GAS-554433",
            )

    factory = BillerAdapterFactory()
    factory.register("gasco", GasCoAdapter)

    config = BillerIntegrationConfig(
        biller_adapter_map={
            "ELECTROCO": "electroco",
            "AQUACO": "aquaco",
            "TOPUPNET": "topupnet",
            "GASCO": "gasco",
        }
    )

    sink = InMemoryPaymentStateSink()
    sink.seed(
        TrackedPaymentRecord(
            payment_ref="PAY-HC8-001",
            biller_code="GASCO",
            amount=Decimal("122.50"),
            state="FundsHeld",
        )
    )

    service = BillerIntegrationService(factory=factory, sink=sink, config=config)
    inquiry = service.inquire_bill("GASCO", "GAS-7788")
    assert inquiry.bill_amount == Decimal("120.00")

    res = service.dispatch_payment(
        BillerPaymentRequest(
            payment_ref="PAY-HC8-001",
            biller_code="GASCO",
            service_type="GAS",
            account_identifier="GAS-7788",
            amount=Decimal("120.00"),
            bill_amount=Decimal("120.00"),
        )
    )
    assert res.state == "Completed"
    assert res.biller_tx_id == "GAS-554433"
