"""AuditPort implementation backed by SQLAlchemy and PostgreSQL."""

from decimal import Decimal
from typing import Optional
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from .models import AuditBase, AuditLogRow


class SQLAlchemyAuditAdapter:
    """Persists AuditPort records; PostgreSQL trigger also protects rows outside the ORM."""

    def __init__(self, database_url: str):
        self.engine = create_engine(database_url, pool_pre_ping=True)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        AuditBase.metadata.create_all(self.engine)
        if self.engine.dialect.name == "postgresql":
            self._install_postgresql_immutability_trigger()

    def record(
        self,
        actor_id: Optional[UUID],
        actor_role: str,
        action_type: str,
        entity_id: str,
        amount: Optional[Decimal],
        reason: str,
    ) -> None:
        with self.sessions.begin() as session:
            session.add(
                AuditLogRow(
                    actor_id=actor_id,
                    actor_role=actor_role,
                    action_type=action_type,
                    entity_id=entity_id,
                    amount=amount,
                    reason=reason,
                )
            )

    def _install_postgresql_immutability_trigger(self) -> None:
        function_sql = """CREATE OR REPLACE FUNCTION paylink_forbid_audit_change()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
        END;
        $$ LANGUAGE plpgsql"""
        trigger_sql = """CREATE TRIGGER payment_audit_logs_immutable
        BEFORE UPDATE OR DELETE ON payment_audit_logs
        FOR EACH ROW EXECUTE FUNCTION paylink_forbid_audit_change()"""
        with self.engine.begin() as connection:
            connection.execute(text(function_sql))
            connection.execute(
                text("DROP TRIGGER IF EXISTS payment_audit_logs_immutable ON payment_audit_logs")
            )
            connection.execute(text(trigger_sql))
