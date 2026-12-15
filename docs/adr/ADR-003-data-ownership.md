# ADR-003: Who owns which data

**Status:** Accepted · **Owner:** Moamen · **Date:** 2026-12-07

## Context
The Phase 1 ER diagram has 12 tables in one PostgreSQL database. Two modules (Notifications, Reconciliation) will later be separable.

## Options
| Option | Pros | Cons |
|---|---|---|
| A. One shared schema, any module reads/writes any table | Easy joins | Hidden coupling; impossible to split later; audit/ledger can be bypassed |
| **B. One database, each table owned by exactly one module; others use that module's port; no cross-module ORM imports** | Clear ownership; real FKs allowed inside a module; easy to test | Needs discipline; some joins become two calls |
| C. Database per service | Full isolation | Cross-service consistency problems; overkill now |

## Decision
**Option B.** Ownership:

| Module | Tables |
|---|---|
| Accounts & Wallet | customers, agents, wallets, ledger_entries |
| Biller Catalog | billers, biller_services, config_settings |
| **Payment Processing** | **payments, payment_state_history**, refund_requests |
| Notifications | notifications |
| Reconciliation | reconciliation_records |
| **Audit** | **audit_logs** (written by all through `AuditPort`) |

Rules: (1) cross-module references are plain ids (UUID/reference), with no DB foreign key for Notifications and Reconciliation so they can be split out; FKs stay inside a module. (2) `ledger_entries` and `audit_logs` are append-only, enforced by a PostgreSQL trigger (`docs/audit_trigger.sql`) and by the Django model. (3) `wallets.available_balance >= 0` is a CHECK constraint as a last safety net for hard case 4. (4) `UNIQUE(customer_id, idempotency_key)` on `payments` is the lock that makes hard case 1 safe under concurrency.

## Consequences
+ Splitting Notifications/Reconciliation later needs no data migration of foreign keys.
- Support search (FR-20) assembles data from several modules through ports rather than one SQL join.
