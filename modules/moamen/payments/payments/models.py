import uuid

from django.db import models


class PaymentModel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    reference = models.CharField(max_length=64, unique=True)
    customer_id = models.UUIDField(db_index=True)
    agent_id = models.UUIDField(null=True, blank=True)
    biller_service_id = models.CharField(max_length=64)
    account_identifier = models.CharField(max_length=80)
    bill_amount = models.DecimalField(max_digits=12, decimal_places=2)
    service_fee = models.DecimalField(max_digits=12, decimal_places=2)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2)
    state = models.CharField(max_length=20, db_index=True)
    failure_reason = models.CharField(max_length=255, blank=True)
    idempotency_key = models.CharField(max_length=100)
    request_fingerprint = models.CharField(max_length=64)
    retry_count = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["customer_id", "idempotency_key"], name="uniq_customer_idem_key")]


class PaymentStateHistoryModel(models.Model):
    payment = models.ForeignKey(PaymentModel, on_delete=models.PROTECT, related_name="history")
    old_state = models.CharField(max_length=20, null=True)
    new_state = models.CharField(max_length=20)
    event = models.CharField(max_length=50)
    reason = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField()

    class Meta:
        ordering = ["id"]
