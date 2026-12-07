from decimal import Decimal, InvalidOperation
from uuid import UUID

from rest_framework.response import Response
from rest_framework.views import APIView

from payments.container import payment_service
from payments.domain.ports import IdempotencyConflict, PayRequest, ValidationError
from payments.models import PaymentModel


def _body(p):
    return {"reference": p.reference, "state": p.state.value, "bill_amount": str(p.bill_amount),
            "service_fee": str(p.service_fee), "total_amount": str(p.total_amount), "reason": p.failure_reason}


class PaymentCreateView(APIView):
    """POST /api/payments/  (header Idempotency-Key). FR-9, FR-10."""

    def post(self, request):
        try:
            req = PayRequest(
                customer_id=UUID(str(request.data["customer_id"])),
                idempotency_key=request.headers.get("Idempotency-Key", ""),
                biller_service_id=str(request.data["biller_service_id"]),
                account_identifier=str(request.data["account_identifier"]),
                bill_amount=Decimal(str(request.data["bill_amount"])),
                agent_id=UUID(str(request.data["agent_id"])) if request.data.get("agent_id") else None)
        except (KeyError, ValueError, InvalidOperation):
            return Response({"error": "invalid or missing fields"}, status=400)
        try:
            payment = payment_service().pay(req)
        except ValidationError as e:
            return Response({"error": str(e)}, status=400)
        except IdempotencyConflict as e:
            return Response({"error": str(e)}, status=409)
        return Response(_body(payment), status=200)


class PaymentDetailView(APIView):
    """GET /api/payments/<reference>/  FR-20: payment with full state history (support role)."""

    def get(self, request, reference):
        try:
            m = PaymentModel.objects.prefetch_related("history").get(reference=reference)
        except PaymentModel.DoesNotExist:
            return Response({"error": "payment not found"}, status=404)
        return Response({
            "reference": m.reference, "state": m.state, "customer_id": str(m.customer_id),
            "bill_amount": str(m.bill_amount), "service_fee": str(m.service_fee), "total_amount": str(m.total_amount),
            "history": [{"old_state": h.old_state, "new_state": h.new_state, "event": h.event,
                         "reason": h.reason, "at": h.created_at} for h in m.history.all()]})
