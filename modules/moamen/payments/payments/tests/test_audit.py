import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select

from modules.moamen.payments.payments.adapters.sqlalchemy_audit import (
    AuditLogRow,
    ImmutableError,
    SQLAlchemyAuditAdapter,
)


class AuditAdapterTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        database_url = f"sqlite:///{Path(self.temp_dir.name) / 'audit.db'}"
        self.adapter = SQLAlchemyAuditAdapter(database_url)

    def tearDown(self):
        self.adapter.engine.dispose()
        self.temp_dir.cleanup()

    def test_record_persists_audit_fields(self):
        actor_id = uuid4()
        self.adapter.record(
            actor_id, "customer", "PAYMENT_COMPLETED", "PAY-1", Decimal("12.50"), "approved"
        )

        with self.adapter.sessions() as session:
            row = session.scalar(select(AuditLogRow))

        self.assertEqual(row.actor_id, actor_id)
        self.assertEqual(row.actor_role, "customer")
        self.assertEqual(row.action_type, "PAYMENT_COMPLETED")
        self.assertEqual(row.entity_id, "PAY-1")
        self.assertEqual(row.amount, Decimal("12.50"))
        self.assertEqual(row.reason, "approved")
        self.assertIsNotNone(row.created_at)

    def test_existing_audit_record_cannot_be_updated_or_deleted(self):
        self.adapter.record(None, "system", "PAYMENT_PENDING", "PAY-2", None, "waiting")

        with self.assertRaises(ImmutableError):
            with self.adapter.sessions.begin() as session:
                row = session.scalar(select(AuditLogRow))
                row.reason = "changed"

        with self.assertRaises(ImmutableError):
            with self.adapter.sessions.begin() as session:
                row = session.scalar(select(AuditLogRow))
                session.delete(row)


if __name__ == "__main__":
    unittest.main()
