# Change Request Report — ElectroCo API v2 (Section 2.4 & NFR-4)

## Summary of Requirement Change
In Phase 2, ElectroCo upgraded its API contract with three breaking changes:
1. **Renamed JSON fields:** `meter_number` -> `meter_id`, `payment_ref` -> `transaction_reference`, `amount_due` -> `total_due_piasters`, `biller_tx_id` -> `provider_tx_id`.
2. **Currency unit change:** Monetary amounts moved from EGP pounds to integer piasters (`350.00 EGP` -> `35000`).
3. **Request authentication:** Every request must include an `X-Signature` header containing an `HMAC-SHA256` digest signed with ElectroCo's shared secret.

## Architectural Isolation Proof (`git diff`)
Commit `9716fba` (`feat(billers): upgrade ElectroCo integration to API v2`) modified **only** the ElectroCo adapter, mock server, and v2 test suite:

```text
$ git diff --name-only 9716fba~1 9716fba
modules/arwa/billers/adapters/electroco.py
modules/arwa/billers/tests/test_electroco_v2.py
modules/arwa/mock_servers/app.py