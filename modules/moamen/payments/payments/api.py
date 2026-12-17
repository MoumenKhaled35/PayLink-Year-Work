"""FastAPI routes for Payment Processing."""

from decimal import Decimal, InvalidOperation
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException

from modules.moamen.payments.payments.container import payment_service
from modules.moamen.payments.payments.domain.ports import (
    IdempotencyConflict,
    PayRequest,
    ValidationError,
)

router = APIRouter(prefix="/api", tags=["Payments"])


def _payment_body(payment):
    return {
        "reference": payment.reference,
        "state": payment.state.value,
        "bill_amount": str(payment.bill_amount),
        "service_fee": str(payment.service_fee),
        "total_amount": str(payment.total_amount),
        "reason": payment.failure_reason,
    }


@router.post("/payments/")
def create_payment(body: dict, idempotency_key: str = Header(default="", alias="Idempotency-Key")):
    try:
        request = PayRequest(
            customer_id=UUID(str(body["customer_id"])),
            idempotency_key=idempotency_key,
            biller_service_id=str(body["biller_service_id"]),
            account_identifier=str(body["account_identifier"]),
            bill_amount=Decimal(str(body["bill_amount"])),
            agent_id=UUID(str(body["agent_id"])) if body.get("agent_id") else None,
        )
    except (KeyError, ValueError, InvalidOperation):
        raise HTTPException(status_code=400, detail="invalid or missing fields") from None
    try:
        payment = payment_service().pay(request)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except IdempotencyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _payment_body(payment)


@router.get("/payments/{reference}/")
def get_payment(reference: str):
    try:
        payment = payment_service().repo.get(reference)
    except KeyError:
        raise HTTPException(status_code=404, detail="payment not found") from None
    return {
        **_payment_body(payment),
        "customer_id": str(payment.customer_id),
        "history": [
            {
                "old_state": entry.old_state.value if entry.old_state else None,
                "new_state": entry.new_state.value,
                "event": entry.event,
                "reason": entry.reason,
                "at": entry.at.isoformat(),
            }
            for entry in payment.history
        ],
    }
