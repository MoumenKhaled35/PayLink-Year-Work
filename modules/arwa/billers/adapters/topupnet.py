from decimal import Decimal
from typing import Any

import httpx

from modules.arwa.billers.domain.models import (
    BillerInquiryResult,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPaymentResult,
)


class TopUpNetAdapter:
    """Adapter for TopUpNet asynchronous mobile top-up biller."""

    biller_code = "TOPUPNET"

    def __init__(
        self,
        base_url: str = "",
        callback_url: str = "http://localhost:8000/callbacks/topupnet",
        client: Any | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.callback_url = callback_url
        self.timeout = timeout
        self._client = client if client is not None else httpx.Client(timeout=timeout)

    def inquire(
        self,
        account_identifier: str,
        service_type: str | None = None,
    ) -> BillerInquiryResult:
        url = f"{self.base_url}/mock/topupnet/subscribers/{account_identifier}"
        response = self._client.get(url)
        response.raise_for_status()
        data = response.json()

        return BillerInquiryResult(
            biller_code=self.biller_code,
            service_type=service_type or "MOBILE_TOPUP",
            account_identifier=data["phone_number"],
            bill_amount=Decimal(str(data["amount_due"])),
        )

    def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        url = f"{self.base_url}/mock/topupnet/topup"
        payload = {
            "payment_ref": request.payment_ref,
            "phone_number": request.account_identifier,
            "amount": str(request.amount),
            "callback_url": self.callback_url,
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
        if response.status_code == 202 or data.get("status") == "accepted":
            return BillerPaymentResult(
                outcome=BillerOutcome.ACCEPTED_ASYNC,
                payment_ref=request.payment_ref,
                biller_tx_id=data.get("biller_tx_id"),
            )

        return BillerPaymentResult(
            outcome=BillerOutcome.REFUSED,
            payment_ref=request.payment_ref,
            failure_reason=str(data.get("error_code") or "TOPUP_REFUSED"),
        )

    def query_status(self, payment_ref: str) -> BillerPaymentResult:
        url = f"{self.base_url}/mock/topupnet/topup/{payment_ref}"
        try:
            response = self._client.get(url)
        except httpx.TimeoutException:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN_TIMEOUT,
                payment_ref=payment_ref,
                failure_reason="BILLER_TIMEOUT",
            )

        data = response.json()
        status = data.get("status")
        if status == "CONFIRMED":
            return BillerPaymentResult(
                outcome=BillerOutcome.CONFIRMED,
                payment_ref=payment_ref,
                biller_tx_id=data.get("biller_tx_id"),
            )
        if status == "REFUSED":
            return BillerPaymentResult(
                outcome=BillerOutcome.REFUSED,
                payment_ref=payment_ref,
                failure_reason=str(data.get("error_code") or "TOPUP_REFUSED"),
            )
        if status == "accepted":
            return BillerPaymentResult(
                outcome=BillerOutcome.ACCEPTED_ASYNC,
                payment_ref=payment_ref,
                biller_tx_id=data.get("biller_tx_id"),
            )
        return BillerPaymentResult(
            outcome=BillerOutcome.UNKNOWN_TIMEOUT,
            payment_ref=payment_ref,
            failure_reason="STATUS_NOT_FOUND",
        )
