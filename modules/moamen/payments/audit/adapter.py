from audit.models import AuditLog


class DjangoAuditAdapter:
    """Implements AuditPort. Runs inside the caller's transaction, so audit and money change commit together."""

    def record(self, actor_id, actor_role, action_type, entity_id, amount, reason):
        AuditLog.objects.create(actor_id=actor_id, actor_role=actor_role, action_type=action_type,
                                entity_id=entity_id, amount=amount, reason=reason)
