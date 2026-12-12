Drop nightly settlement files here, named `settlement_<biller_service_id>_<YYYYMMDD>.csv`
(header `reference,amount,status[,settled_at]`, status `PAID` or `FAILED`).
The reconciliation worker announces each new file on the broker and reconciles it.
