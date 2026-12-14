from decimal import Decimal
from typing import Any

import httpx

from modules.arwa.billers.domain.models import (
    BillerInquiryResult,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPaymentResult,
)

ELECTROCO_ERROR_MAP: dict[str, str] = {
    "METER_NOT_FOUND": "INVALID_ACCOUNT",
    "METER_SUSPENDED": "ACCOUNT_SUSPENDED",
    "BILLER_BUSY": "BILLER_UNAVAILABLE",
}


class ElectroCoAdapter:
    """Adapter for ElectroCo electricity biller (REST / JSON)."""

    biller_code = "ELECTROCO"

    def __init__(
        self,
        base_url: str = "",
        client: Any | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._client = client if client is not None else httpx.Client(timeout=timeout)

    def inquire(
        self,
        account_identifier: str,
        service_type: str | None = None,
    ) -> BillerInquiryResult:
        url = f"{self.base_url}/mock/electroco/bills/{account_identifier}"
        response = self._client.get(url)
        response.raise_for_status()
        data = response.json()

        return BillerInquiryResult(
            biller_code=self.biller_code,
            service_type=service_type or "ELECTRICITY",
            account_identifier=data["meter_number"],
            bill_amount=Decimal(str(data["amount_due"])),
            customer_name=data.get("customer_name"),
            due_date=data.get("due_date"),
        )

    def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        url = f"{self.base_url}/mock/electroco/pay"
        payload = {
            "payment_ref": request.payment_ref,
            "meter_number": request.account_identifier,
            "amount": str(request.amount),
        }
        try:
            response = self._client.post(url, json=payload)
        except httpx.TimeoutException:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN_TIMEOUT,
                payment_ref=request.payment_ref,
                failure_reason="BILLER_TIMEOUT",
            )

        data = response.json()
        return self._map_response(request.payment_ref, data)

    def query_status(self, payment_ref: str) -> BillerPaymentResult:
        url = f"{self.base_url}/mock/electroco/payments/{payment_ref}"
        try:
            response = self._client.get(url)
        except httpx.TimeoutException:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN_TIMEOUT,
                payment_ref=payment_ref,
                failure_reason="BILLER_TIMEOUT",
            )

        data = response.json()
        if data.get("status") == "NOT_FOUND":
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN_TIMEOUT,
                payment_ref=payment_ref,
                failure_reason="STATUS_NOT_FOUND",
            )
        return self._map_response(payment_ref, data)

    def _map_response(
        self, payment_ref: str, data: dict[str, Any]
    ) -> BillerPaymentResult:
        status = data.get("status")
        if status == "CONFIRMED":
            return BillerPaymentResult(
                outcome=BillerOutcome.CONFIRMED,
                payment_ref=payment_ref,
                biller_tx_id=data.get("biller_tx_id"),
            )

        raw_code = str(data.get("error_code") or "BILLER_REFUSED")
        translated = ELECTROCO_ERROR_MAP.get(raw_code, raw_code)
        return BillerPaymentResult(
            outcome=BillerOutcome.REFUSED,
            payment_ref=payment_ref,
            failure_reason=translated,
        )