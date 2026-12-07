-- Run in a migration (RunSQL) after audit_logs and ledger_entries exist. Enforces immutability at DB level (US-25).
CREATE OR REPLACE FUNCTION forbid_change() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME; END; $$ LANGUAGE plpgsql;

CREATE TRIGGER audit_logs_immutable BEFORE UPDATE OR DELETE ON audit_auditlog
  FOR EACH ROW EXECUTE FUNCTION forbid_change();
-- Also for the wallet module's ledger table:
-- CREATE TRIGGER ledger_immutable BEFORE UPDATE OR DELETE ON <ledger_table> FOR EACH ROW EXECUTE FUNCTION forbid_change();
-- Money safety nets: ALTER TABLE <wallet_table> ADD CONSTRAINT available_non_negative CHECK (available_balance >= 0);
