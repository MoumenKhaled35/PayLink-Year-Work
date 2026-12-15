-- FR-25: Audit records are append-only. The adapter creates payment_audit_logs.
-- SQLAlchemyAuditAdapter installs this protection automatically on PostgreSQL;
-- this script is also provided for deployments that manage DDL separately.
CREATE OR REPLACE FUNCTION paylink_forbid_audit_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS payment_audit_logs_immutable ON payment_audit_logs;
CREATE TRIGGER payment_audit_logs_immutable
    BEFORE UPDATE OR DELETE ON payment_audit_logs
    FOR EACH ROW EXECUTE FUNCTION paylink_forbid_audit_change();

-- Also for the wallet module's ledger table, once its table name is finalized:
-- CREATE TRIGGER ledger_immutable BEFORE UPDATE OR DELETE ON <ledger_table>
--     FOR EACH ROW EXECUTE FUNCTION paylink_forbid_audit_change();
-- Money safety net owned by the wallet module (do not apply from this module):
-- ALTER TABLE <wallet_table> ADD CONSTRAINT available_non_negative
--     CHECK (available_balance >= 0);
