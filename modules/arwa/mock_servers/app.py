import asyncio
import uuid
import xml.etree.ElementTree as ET
from decimal import Decimal
from typing import Any
import hmac
import hashlib

import httpx
from fastapi import FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel

mock_app = FastAPI(
    title="PayLink Mock Billers Server",
    description="Simulates ElectroCo (JSON), AquaCo (SOAP/XML), and TopUpNet (Async)",
    version="0.1.0",
)

# In-memory store for mock biller transactions (supports FR-13 status re-queries)
MOCK_TRANSACTIONS: dict[str, dict[str, Any]] = {}

# Sample bills for inquiry testing
MOCK_BILLS: dict[str, dict[str, Any]] = {
    "MTR-1001": {
        "biller": "ELECTROCO",
        "amount": "350.00",
        "customer_name": "Sara Ahmed",
        "due_date": "2026-12-25",
    },
    "WTR-2001": {
        "biller": "AQUACO",
        "amount": "200.00",
        "customer_name": "Omar Hassan",
        "due_date": "2026-12-28",
    },
    "01012345678": {
        "biller": "TOPUPNET",
        "amount": "100.00",
        "customer_name": "Mona Ali",
        "due_date": "2026-12-30",
    },
}


class ElectroCoPayPayload(BaseModel):
    payment_ref: str
    meter_number: str
    amount: str


class TopUpNetPayPayload(BaseModel):
    payment_ref: str
    phone_number: str
    amount: str
    callback_url: str | None = None


class TopUpNetCallbackTrigger(BaseModel):
    payment_ref: str
    status: str  # "success" or "failed"
    reason: str | None = None
    callback_secret: str = "topupnet-secret-key"


# ---------------------------------------------------------------------------
# 1. ElectroCo (Electricity - REST / JSON)
# ---------------------------------------------------------------------------


@mock_app.get("/mock/electroco/bills/{meter_number}")
async def electroco_inquiry(
    meter_number: str,
    x_simulate_delay: float = Header(default=0.0),
) -> dict[str, Any]:
    if x_simulate_delay > 0:
        await asyncio.sleep(x_simulate_delay)

    bill = MOCK_BILLS.get(meter_number)
    if not bill or bill["biller"] != "ELECTROCO":
        raise HTTPException(status_code=404, detail="METER_NOT_FOUND")

    return {
        "meter_number": meter_number,
        "amount_due": bill["amount"],
        "customer_name": bill["customer_name"],
        "due_date": bill["due_date"],
    }


@mock_app.post("/mock/electroco/pay")
async def electroco_pay(
    payload: ElectroCoPayPayload,
    x_simulate_delay: float = Header(default=0.0),
    x_simulate_fail: str | None = Header(default=None),
) -> dict[str, Any]:
    if x_simulate_delay > 0:
        await asyncio.sleep(x_simulate_delay)

    if x_simulate_fail:
        record = {
            "status": "REFUSED",
            "payment_ref": payload.payment_ref,
            "error_code": x_simulate_fail,
        }
        MOCK_TRANSACTIONS[payload.payment_ref] = record
        return record

    if payload.payment_ref in MOCK_TRANSACTIONS:
        return MOCK_TRANSACTIONS[payload.payment_ref]

    biller_tx_id = f"ELC-{uuid.uuid4().hex[:8].upper()}"
    record = {
        "status": "CONFIRMED",
        "payment_ref": payload.payment_ref,
        "biller_tx_id": biller_tx_id,
        "amount": payload.amount,
    }
    MOCK_TRANSACTIONS[payload.payment_ref] = record
    return record


@mock_app.get("/mock/electroco/payments/{payment_ref}")
async def electroco_query_status(payment_ref: str) -> dict[str, Any]:
    record = MOCK_TRANSACTIONS.get(payment_ref)
    if not record:
        return {"status": "NOT_FOUND", "payment_ref": payment_ref}
    return record


# ---------------------------------------------------------------------------
# 2. AquaCo (Water - SOAP-style XML over HTTP)
# ---------------------------------------------------------------------------


def _build_aquaco_xml(fields: dict[str, str]) -> str:
    root = ET.Element("Envelope")
    body = ET.SubElement(root, "Body")
    resp = ET.SubElement(body, "AquaCoResponse")
    for key, value in fields.items():
        child = ET.SubElement(resp, key)
        child.text = value
    return ET.tostring(root, encoding="unicode")


@mock_app.post("/mock/aquaco/soap/inquiry")
async def aquaco_inquiry(
    request: Request,
    x_simulate_delay: float = Header(default=0.0),
) -> Response:
    if x_simulate_delay > 0:
        await asyncio.sleep(x_simulate_delay)

    raw_xml = await request.body()
    try:
        tree = ET.fromstring(raw_xml.decode("utf-8"))
    except ET.ParseError:
        xml_err = _build_aquaco_xml(
            {"Status": "ERROR", "ErrorCode": "ERR_MALFORMED_XML"}
        )
        return Response(content=xml_err, media_type="application/xml", status_code=400)

    account_id = (tree.findtext(".//AccountId") or "").strip()
    bill = MOCK_BILLS.get(account_id)
    if not bill or bill["biller"] != "AQUACO":
        xml_err = _build_aquaco_xml(
            {"Status": "ERROR", "ErrorCode": "ERR_SUBSCRIBER_NOT_FOUND"}
        )
        return Response(content=xml_err, media_type="application/xml", status_code=404)

    xml_ok = _build_aquaco_xml(
        {
            "Status": "OK",
            "AccountId": account_id,
            "BillAmount": bill["amount"],
            "CustomerName": bill["customer_name"],
            "DueDate": bill["due_date"],
        }
    )
    return Response(content=xml_ok, media_type="application/xml")


@mock_app.post("/mock/aquaco/soap/pay")
async def aquaco_pay(
    request: Request,
    x_simulate_delay: float = Header(default=0.0),
    x_simulate_error: str | None = Header(default=None),
) -> Response:
    if x_simulate_delay > 0:
        await asyncio.sleep(x_simulate_delay)

    raw_xml = await request.body()
    try:
        tree = ET.fromstring(raw_xml.decode("utf-8"))
    except ET.ParseError:
        xml_err = _build_aquaco_xml(
            {"Status": "REFUSED", "ErrorCode": "ERR_MALFORMED_XML"}
        )
        return Response(content=xml_err, media_type="application/xml", status_code=400)

    payment_ref = (tree.findtext(".//PaymentRef") or "").strip()
    amount_str = (tree.findtext(".//Amount") or "0").strip()
    bill_amount_str = (tree.findtext(".//BillAmount") or "0").strip()

    if x_simulate_error:
        MOCK_TRANSACTIONS[payment_ref] = {
            "status": "REFUSED",
            "error_code": x_simulate_error,
        }
        xml_err = _build_aquaco_xml(
            {
                "Status": "REFUSED",
                "PaymentRef": payment_ref,
                "ErrorCode": x_simulate_error,
            }
        )
        return Response(content=xml_err, media_type="application/xml")

    if Decimal(amount_str) > Decimal(bill_amount_str):
        MOCK_TRANSACTIONS[payment_ref] = {
            "status": "REFUSED",
            "error_code": "ERR_OVERPAY",
        }
        xml_err = _build_aquaco_xml(
            {
                "Status": "REFUSED",
                "PaymentRef": payment_ref,
                "ErrorCode": "ERR_OVERPAY",
            }
        )
        return Response(content=xml_err, media_type="application/xml")

    biller_tx_id = f"AQC-{uuid.uuid4().hex[:8].upper()}"
    MOCK_TRANSACTIONS[payment_ref] = {
        "status": "CONFIRMED",
        "biller_tx_id": biller_tx_id,
    }
    xml_ok = _build_aquaco_xml(
        {
            "Status": "CONFIRMED",
            "PaymentRef": payment_ref,
            "TransactionId": biller_tx_id,
        }
    )
    return Response(content=xml_ok, media_type="application/xml")


@mock_app.post("/mock/aquaco/soap/status")
async def aquaco_query_status(request: Request) -> Response:
    raw_xml = await request.body()
    tree = ET.fromstring(raw_xml.decode("utf-8"))
    payment_ref = (tree.findtext(".//PaymentRef") or "").strip()
    record = MOCK_TRANSACTIONS.get(payment_ref)
    if not record:
        xml_not_found = _build_aquaco_xml(
            {"Status": "NOT_FOUND", "PaymentRef": payment_ref}
        )
        return Response(content=xml_not_found, media_type="application/xml")

    payload = {"Status": record["status"], "PaymentRef": payment_ref}
    if "biller_tx_id" in record:
        payload["TransactionId"] = record["biller_tx_id"]
    if "error_code" in record:
        payload["ErrorCode"] = record["error_code"]
    return Response(content=_build_aquaco_xml(payload), media_type="application/xml")


# ---------------------------------------------------------------------------
# 3. TopUpNet (Mobile Top-Up - Asynchronous REST / JSON + Callback)
# ---------------------------------------------------------------------------


@mock_app.get("/mock/topupnet/subscribers/{phone_number}")
async def topupnet_inquiry(phone_number: str) -> dict[str, Any]:
    bill = MOCK_BILLS.get(phone_number)
    amount = bill["amount"] if bill and bill["biller"] == "TOPUPNET" else "50.00"
    return {
        "phone_number": phone_number,
        "amount_due": amount,
        "operator": "TopUpNet",
    }


@mock_app.post("/mock/topupnet/topup", status_code=202)
async def topupnet_pay(payload: TopUpNetPayPayload) -> dict[str, Any]:
    biller_tx_id = f"TOP-{uuid.uuid4().hex[:8].upper()}"
    record = {
        "status": "accepted",
        "payment_ref": payload.payment_ref,
        "biller_tx_id": biller_tx_id,
        "phone_number": payload.phone_number,
        "amount": payload.amount,
        "callback_url": payload.callback_url,
    }
    MOCK_TRANSACTIONS[payload.payment_ref] = record
    return {
        "status": "accepted",
        "payment_ref": payload.payment_ref,
        "biller_tx_id": biller_tx_id,
        "message": "Top-up accepted for asynchronous processing",
    }


@mock_app.post("/mock/topupnet/simulate-callback")
async def topupnet_simulate_callback(trigger: TopUpNetCallbackTrigger) -> dict[str, Any]:
    """Helper endpoint to fire TopUpNet's async webhook to PayLink during tests/demos."""
    record = MOCK_TRANSACTIONS.get(trigger.payment_ref)
    if not record:
        raise HTTPException(status_code=404, detail="PAYMENT_REF_NOT_FOUND")

    record["status"] = "CONFIRMED" if trigger.status == "success" else "REFUSED"
    if trigger.reason:
        record["error_code"] = trigger.reason

    callback_url = record.get("callback_url")
    if not callback_url:
        return {"dispatched": False, "record": record}

    webhook_body = {
        "payment_ref": trigger.payment_ref,
        "status": trigger.status,
        "biller_tx_id": record.get("biller_tx_id"),
        "reason": trigger.reason,
    }
    async with httpx.AsyncClient(timeout=5.0) as client:
        resp = await client.post(
            callback_url,
            json=webhook_body,
            headers={"X-Callback-Secret": trigger.callback_secret},
        )
    return {
        "dispatched": True,
        "callback_status_code": resp.status_code,
        "record": record,
    }


@mock_app.get("/mock/topupnet/topup/{payment_ref}")
async def topupnet_query_status(payment_ref: str) -> dict[str, Any]:
    record = MOCK_TRANSACTIONS.get(payment_ref)
    if not record:
        return {"status": "NOT_FOUND", "payment_ref": payment_ref}
    return record



# ---------------------------------------------------------------------------
# 1b. ElectroCo API v2 (Change Request: new field names, piasters, HMAC-SHA256)
# ---------------------------------------------------------------------------

ELECTROCO_V2_SECRET = "electroco-v2-secret"


class ElectroCoV2PayPayload(BaseModel):
    transaction_reference: str
    meter_id: str
    amount_piasters: int


def _verify_electroco_v2_sig(message: str, signature: str | None) -> None:
    if not signature:
        raise HTTPException(status_code=401, detail="INVALID_SIGNATURE")
    expected = hmac.new(
        ELECTROCO_V2_SECRET.encode("utf-8"),
        message.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise HTTPException(status_code=401, detail="INVALID_SIGNATURE")


@mock_app.get("/mock/electroco/v2/bills/{meter_id}")
async def electroco_v2_inquiry(
    meter_id: str,
    x_signature: str | None = Header(default=None),
    x_simulate_delay: float = Header(default=0.0),
) -> dict[str, Any]:
    _verify_electroco_v2_sig(f"GET:/mock/electroco/v2/bills/{meter_id}", x_signature)
    if x_simulate_delay > 0:
        await asyncio.sleep(x_simulate_delay)

    bill = MOCK_BILLS.get(meter_id)
    if not bill or bill["biller"] != "ELECTROCO":
        raise HTTPException(status_code=404, detail="METER_NOT_FOUND")

    piasters = int(Decimal(bill["amount"]) * Decimal("100"))
    return {
        "meter_id": meter_id,
        "total_due_piasters": piasters,
        "subscriber_full_name": bill["customer_name"],
        "due_date": bill["due_date"],
    }


@mock_app.post("/mock/electroco/v2/payments")
async def electroco_v2_pay(
    request: Request,
    payload: ElectroCoV2PayPayload,
    x_signature: str | None = Header(default=None),
    x_simulate_delay: float = Header(default=0.0),
    x_simulate_fail: str | None = Header(default=None),
) -> dict[str, Any]:
    raw_body = (await request.body()).decode("utf-8")
    _verify_electroco_v2_sig(raw_body, x_signature)

    if x_simulate_delay > 0:
        await asyncio.sleep(x_simulate_delay)

    if payload.amount_piasters <= 0:
        return {
            "result": "REFUSED",
            "transaction_reference": payload.transaction_reference,
            "rejection_code": "INVALID_AMOUNT",
        }

    if x_simulate_fail:
        record = {
            "result": "REFUSED",
            "transaction_reference": payload.transaction_reference,
            "rejection_code": x_simulate_fail,
        }
        MOCK_TRANSACTIONS[payload.transaction_reference] = record
        return record

    if payload.transaction_reference in MOCK_TRANSACTIONS:
        return MOCK_TRANSACTIONS[payload.transaction_reference]

    provider_tx_id = f"ELC-V2-{uuid.uuid4().hex[:8].upper()}"
    record = {
        "result": "CONFIRMED",
        "transaction_reference": payload.transaction_reference,
        "provider_tx_id": provider_tx_id,
        "amount_piasters": payload.amount_piasters,
    }
    MOCK_TRANSACTIONS[payload.transaction_reference] = record
    return record


@mock_app.get("/mock/electroco/v2/payments/{transaction_reference}")
async def electroco_v2_query_status(
    transaction_reference: str,
    x_signature: str | None = Header(default=None),
) -> dict[str, Any]:
    _verify_electroco_v2_sig(
        f"GET:/mock/electroco/v2/payments/{transaction_reference}", x_signature
    )
    record = MOCK_TRANSACTIONS.get(transaction_reference)
    if not record:
        return {
            "result": "NOT_FOUND",
            "transaction_reference": transaction_reference,
        }
    return record