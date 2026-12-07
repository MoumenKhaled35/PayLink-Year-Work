# ADR-001: Architecture style

**Status:** Accepted · **Owner:** Moamen (Architecture Lead) · **Date:** 2026-12-07

## Context
PayLink must be correct with money, easy to extend with billers, and fast on peak days (target 100 payments/s). A team of four builds it in three weeks. Notifications and Reconciliation must later become event-driven (brief section 3.4).

## Options
| Option | Pros | Cons |
|---|---|---|
| A. Classic Django MVC (fat models, apps import each other) | Fastest start | Modules coupled; adding a biller touches many files; hard to unit-test without DB |
| **B. Hexagonal modular monolith** (domain + ports + adapters per module, one deployable) | One transaction across wallet+payment+audit; simple deploy; strict module boundaries; domain tests run without DB (20 tests in < 0.01 s) | Boundaries rely on discipline (enforce with import-lint) |
| C. Microservices from day one | Independent scaling and failure | Distributed transactions for hold/capture are risky; 4 students, 3 weeks, heavy ops cost |

## Decision
**Option B.** Each module is a Django app with `domain/` (pure Python), `ports.py` (Protocols) and `adapters/` (Django ORM, HTTP). Payment Processing depends only on ports. Notifications and Reconciliation are then evolved to event consumers behind a broker (ADR-002), the first slice that can be split into services.

## Consequences
+ Money-critical steps (hold, state change, audit) share one DB transaction.
+ ElectroCo v2 and new billers change only the Biller Integration adapter.
- Needs a rule (import-linter / ruff `TID`) so `payments.domain` never imports Django or other modules.
- One deployable: a bug in one module can take the process down; mitigated by worker separation (ADR-002).
