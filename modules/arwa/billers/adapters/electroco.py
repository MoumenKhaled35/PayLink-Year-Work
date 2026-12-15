import hashlib
import hmac
import json
from decimal import ROUND_HALF_UP, Decimal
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
    "INVALID_SIGNATURE": "BILLER_AUTH_ERROR",
}


class ElectroCoAdapter:
    """Adapter for ElectroCo API v2 (new field names, integer piasters, HMAC-SHA256)."""

    biller_code = "ELECTROCO"

    def __init__(
        self,
        base_url: str = "",
        client: Any | None = None,
        timeout: float = 10.0,
        signing_secret: str = "electroco-v2-secret",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.signing_secret = signing_secret
        self._client = client if client is not None else httpx.Client(timeout=timeout)

    @staticmethod
    def pounds_to_piasters(amount_egp: Decimal) -> int:
        """Convert exact EGP Decimal to integer piasters without floating-point."""
        piasters = (amount_egp * Decimal("100")).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
        return int(piasters)

    @staticmethod
    def piasters_to_pounds(amount_piasters: int) -> Decimal:
        """Convert integer piasters back to exact EGP Decimal (2 decimal places)."""
        return (Decimal(amount_piasters) / Decimal("100")).quantize(Decimal("0.01"))

    def sign_message(self, message: str) -> str:
        """Generate HMAC-SHA256 hex digest for request authentication."""
        return hmac.new(
            self.signing_secret.encode("utf-8"),
            message.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def inquire(
        self,
        account_identifier: str,
        service_type: str | None = None,
    ) -> BillerInquiryResult:
        path = f"/mock/electroco/v2/bills/{account_identifier}"
        url = f"{self.base_url}{path}"
        signature = self.sign_message(f"GET:{path}")

        response = self._client.get(url, headers={"X-Signature": signature})
        response.raise_for_status()
        data = response.json()

        bill_egp = self.piasters_to_pounds(int(data["total_due_piasters"]))
        return BillerInquiryResult(
            biller_code=self.biller_code,
            service_type=service_type or "ELECTRICITY",
            account_identifier=data["meter_id"],
            bill_amount=bill_egp,
            customer_name=data.get("subscriber_full_name"),
            due_date=data.get("due_date"),
        )

    def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        path = "/mock/electroco/v2/payments"
        url = f"{self.base_url}{path}"
        payload = {
            "transaction_reference": request.payment_ref,
            "meter_id": request.account_identifier,
            "amount_piasters": self.pounds_to_piasters(request.amount),
        }
        raw_body = json.dumps(payload, separators=(",", ":"), sort_keys=True)
        signature = self.sign_message(raw_body)

        try:
            response = self._client.post(
                url,
                content=raw_body,
                headers={
                    "Content-Type": "application/json",
                    "X-Signature": signature,
                },
            )
        except httpx.TimeoutException:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN_TIMEOUT,
                payment_ref=request.payment_ref,
                failure_reason="BILLER_TIMEOUT",
            )

        data = response.json()
        return self._map_response(request.payment_ref, data)

    def query_status(self, payment_ref: str) -> BillerPaymentResult:
        path = f"/mock/electroco/v2/payments/{payment_ref}"
        url = f"{self.base_url}{path}"
        signature = self.sign_message(f"GET:{path}")

        try:
            response = self._client.get(url, headers={"X-Signature": signature})
        except httpx.TimeoutException:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN_TIMEOUT,
                payment_ref=payment_ref,
                failure_reason="BILLER_TIMEOUT",
            )

        data = response.json()
        if data.get("result") == "NOT_FOUND":
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN_TIMEOUT,
                payment_ref=payment_ref,
                failure_reason="STATUS_NOT_FOUND",
            )
        return self._map_response(payment_ref, data)

    def _map_response(
        self, payment_ref: str, data: dict[str, Any]
    ) -> BillerPaymentResult:
        result_status = data.get("result")
        if result_status == "CONFIRMED":
            return BillerPaymentResult(
                outcome=BillerOutcome.CONFIRMED,
                payment_ref=payment_ref,
                biller_tx_id=data.get("provider_tx_id"),
            )

        raw_code = str(data.get("rejection_code") or "BILLER_REFUSED")
        translated = ELECTROCO_ERROR_MAP.get(raw_code, raw_code)
        return BillerPaymentResult(
            outcome=BillerOutcome.REFUSED,
            payment_ref=payment_ref,
            failure_reason=translated,
        )