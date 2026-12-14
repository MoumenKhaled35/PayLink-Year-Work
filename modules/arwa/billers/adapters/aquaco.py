import xml.etree.ElementTree as ET
from decimal import Decimal
from typing import Any

import httpx

from modules.arwa.billers.domain.models import (
    BillerInquiryResult,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPaymentResult,
)

AQUACO_ERROR_MAP: dict[str, str] = {
    "ERR_OVERPAY": "AMOUNT_ABOVE_BILL",
    "ERR_SUBSCRIBER_NOT_FOUND": "INVALID_ACCOUNT",
    "ERR_MALFORMED_XML": "PROTOCOL_ERROR",
}


class AquaCoAdapter:
    """Adapter for AquaCo water biller (SOAP-style XML over HTTP)."""

    biller_code = "AQUACO"

    def __init__(
        self,
        base_url: str = "",
        client: Any | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._client = client if client is not None else httpx.Client(timeout=timeout)

    @staticmethod
    def _build_soap_xml(operation: str, fields: dict[str, str]) -> str:
        envelope = ET.Element("Envelope")
        body = ET.SubElement(envelope, "Body")
        op_node = ET.SubElement(body, operation)
        for key, value in fields.items():
            child = ET.SubElement(op_node, key)
            child.text = value
        return ET.tostring(envelope, encoding="unicode")

    def inquire(
        self,
        account_identifier: str,
        service_type: str | None = None,
    ) -> BillerInquiryResult:
        xml_body = self._build_soap_xml(
            "InquiryRequest", {"AccountId": account_identifier}
        )
        url = f"{self.base_url}/mock/aquaco/soap/inquiry"
        response = self._client.post(
            url,
            content=xml_body,
            headers={"Content-Type": "application/xml"},
        )
        response.raise_for_status()

        tree = ET.fromstring(response.text)
        bill_amount = Decimal((tree.findtext(".//BillAmount") or "0").strip())
        customer_name = (tree.findtext(".//CustomerName") or "").strip() or None
        due_date = (tree.findtext(".//DueDate") or "").strip() or None

        return BillerInquiryResult(
            biller_code=self.biller_code,
            service_type=service_type or "WATER",
            account_identifier=account_identifier,
            bill_amount=bill_amount,
            customer_name=customer_name,
            due_date=due_date,
        )

    def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        # Decision A-16 & US-15: stop overpayment before calling AquaCo
        if request.amount > request.bill_amount:
            return BillerPaymentResult(
                outcome=BillerOutcome.REFUSED,
                payment_ref=request.payment_ref,
                failure_reason="AMOUNT_ABOVE_BILL",
            )

        xml_body = self._build_soap_xml(
            "PayRequest",
            {
                "PaymentRef": request.payment_ref,
                "AccountId": request.account_identifier,
                "Amount": str(request.amount),
                "BillAmount": str(request.bill_amount),
            },
        )
        url = f"{self.base_url}/mock/aquaco/soap/pay"
        try:
            response = self._client.post(
                url,
                content=xml_body,
                headers={"Content-Type": "application/xml"},
            )
        except httpx.TimeoutException:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN_TIMEOUT,
                payment_ref=request.payment_ref,
                failure_reason="BILLER_TIMEOUT",
            )

        return self._parse_xml_result(request.payment_ref, response.text)

    def query_status(self, payment_ref: str) -> BillerPaymentResult:
        xml_body = self._build_soap_xml(
            "StatusRequest", {"PaymentRef": payment_ref}
        )
        url = f"{self.base_url}/mock/aquaco/soap/status"
        try:
            response = self._client.post(
                url,
                content=xml_body,
                headers={"Content-Type": "application/xml"},
            )
        except httpx.TimeoutException:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN_TIMEOUT,
                payment_ref=payment_ref,
                failure_reason="BILLER_TIMEOUT",
            )

        return self._parse_xml_result(payment_ref, response.text)

    def _parse_xml_result(
        self, payment_ref: str, xml_text: str
    ) -> BillerPaymentResult:
        tree = ET.fromstring(xml_text)
        status = (tree.findtext(".//Status") or "").strip()

        if status == "CONFIRMED":
            tx_id = (tree.findtext(".//TransactionId") or "").strip() or None
            return BillerPaymentResult(
                outcome=BillerOutcome.CONFIRMED,
                payment_ref=payment_ref,
                biller_tx_id=tx_id,
            )

        if status == "NOT_FOUND":
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN_TIMEOUT,
                payment_ref=payment_ref,
                failure_reason="STATUS_NOT_FOUND",
            )

        raw_code = (tree.findtext(".//ErrorCode") or "BILLER_REFUSED").strip()
        translated = AQUACO_ERROR_MAP.get(raw_code, raw_code)
        return BillerPaymentResult(
            outcome=BillerOutcome.REFUSED,
            payment_ref=payment_ref,
            failure_reason=translated,
        )