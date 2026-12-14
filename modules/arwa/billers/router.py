from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field

from modules.arwa.billers.domain.factory import BillerAdapterFactory
from modules.arwa.billers.domain.service import (
    BillerIntegrationConfig,
    BillerIntegrationService,
    InMemoryPaymentStateSink,
    TopUpNetCallbackPayload,
    UnauthorizedCallbackError,
    UnknownPaymentReferenceError,
)

router = APIRouter(tags=["Billers & Callbacks"])

# Default standalone instances; overridden when wired into root app/main.py
_default_sink = InMemoryPaymentStateSink()
_default_service = BillerIntegrationService(
    factory=BillerAdapterFactory(),
    sink=_default_sink,
    config=BillerIntegrationConfig(),
)


def get_biller_service() -> BillerIntegrationService:
    return _default_service


class BillerMetadataResponse(BaseModel):
    biller_code: str
    name: str
    service_type: str
    required_fields: list[str]
    min_amount: str
    max_amount: str
    is_active: bool


class InquiryResponse(BaseModel):
    biller_code: str
    service_type: str
    account_identifier: str
    bill_amount: Decimal
    customer_name: str | None = None
    due_date: str | None = None


class RetryResponse(BaseModel):
    payment_ref: str
    state: str
    retry_count: int
    next_retry_in_minutes: int | None = None
    waiting_for_reconciliation: bool
    message: str


class TopUpNetWebhookRequest(BaseModel):
    payment_ref: str = Field(..., min_length=1)
    status: str = Field(..., pattern="^(success|failed)$")
    biller_tx_id: str | None = None
    reason: str | None = None


class WebhookAckResponse(BaseModel):
    payment_ref: str
    action: str
    state: str
    message: str


BILLER_CATALOG_METADATA: list[BillerMetadataResponse] = [
    BillerMetadataResponse(
        biller_code="ELECTROCO",
        name="ElectroCo Electricity",
        service_type="ELECTRICITY",
        required_fields=["meter_number"],
        min_amount="5.00",
        max_amount="10000.00",
        is_active=True,
    ),
    BillerMetadataResponse(
        biller_code="AQUACO",
        name="AquaCo Water Utility",
        service_type="WATER",
        required_fields=["account_id"],
        min_amount="5.00",
        max_amount="10000.00",
        is_active=True,
    ),
    BillerMetadataResponse(
        biller_code="TOPUPNET",
        name="TopUpNet Mobile Top-Up",
        service_type="MOBILE_TOPUP",
        required_fields=["phone_number"],
        min_amount="5.00",
        max_amount="10000.00",
        is_active=True,
    ),
]


@router.get("/billers", response_model=list[BillerMetadataResponse])
def list_billers() -> list[BillerMetadataResponse]:
    """List active billers and required input fields (FR-7)."""
    return [b for b in BILLER_CATALOG_METADATA if b.is_active]


@router.get("/billers/{biller_code}/inquiry", response_model=InquiryResponse)
def run_bill_inquiry(
    biller_code: str,
    account_identifier: str,
    service_type: str | None = None,
    service: BillerIntegrationService = Depends(get_biller_service),
) -> InquiryResponse:
    """Inquire about a bill from the target biller adapter (FR-8)."""
    try:
        result = service.inquire_bill(
            biller_code=biller_code,
            account_identifier=account_identifier,
            service_type=service_type,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Biller inquiry failed: {exc}",
        ) from exc

    return InquiryResponse(
        biller_code=result.biller_code,
        service_type=result.service_type,
        account_identifier=result.account_identifier,
        bill_amount=result.bill_amount,
        customer_name=result.customer_name,
        due_date=result.due_date,
    )


@router.post(
    "/billers/payments/{payment_ref}/retry",
    response_model=RetryResponse,
)
def retry_unknown_payment(
    payment_ref: str,
    service: BillerIntegrationService = Depends(get_biller_service),
) -> RetryResponse:
    """Re-query an Unknown payment up to 3 times using original payment_ref (FR-13)."""
    try:
        res = service.retry_unknown_payment(payment_ref)
    except UnknownPaymentReferenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc

    return RetryResponse(
        payment_ref=res.payment_ref,
        state=res.state,
        retry_count=res.retry_count,
        next_retry_in_minutes=res.next_retry_in_minutes,
        waiting_for_reconciliation=res.waiting_for_reconciliation,
        message=res.message,
    )


@router.post("/callbacks/topupnet", response_model=WebhookAckResponse)
def receive_topupnet_callback(
    payload: TopUpNetWebhookRequest,
    x_callback_secret: str | None = Header(default=None),
    service: BillerIntegrationService = Depends(get_biller_service),
) -> WebhookAckResponse:
    """Receive asynchronous TopUpNet callback and ignore duplicates (FR-14)."""
    try:
        result = service.handle_topupnet_callback(
            payload=TopUpNetCallbackPayload(
                payment_ref=payload.payment_ref,
                status=payload.status,
                biller_tx_id=payload.biller_tx_id,
                reason=payload.reason,
            ),
            provided_secret=x_callback_secret,
        )
    except UnauthorizedCallbackError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)
        ) from exc
    except UnknownPaymentReferenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    return WebhookAckResponse(
        payment_ref=result.payment_ref,
        action=result.action,
        state=result.state,
        message=result.message,
    )


def get_default_sink() -> Any:
    return _default_sink