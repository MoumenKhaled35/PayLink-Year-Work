# ADR-002: How modules communicate

**Status:** Accepted · **Owner:** Moamen · **Date:** 2026-12-07

## Context
The payment path needs an immediate answer and strong consistency (hold before biller). Notifications and reconciliation can be late but must never block or fail a payment (hard case 5).

## Options
| Option | Pros | Cons |
|---|---|---|
| A. Direct imports of other modules' classes | Simple | Tight coupling; cannot test with fakes; breaks modifiability target |
| **B. Synchronous calls through ports (in-process) for the payment path** | Atomic, testable with fakes, fast | Caller waits |
| **C. Asynchronous events through a broker (Redis Streams or RabbitMQ) for Notifications and Reconciliation** | Payment never waits for SMS; independent retry; scalable consumers | Eventual consistency; at-least-once delivery means consumers must be idempotent; needs outbox |
| D. REST between services | Language independence | Latency, network failures inside the payment path |

## Decision
**B for the payment path** (Wallet, Fees, Fraud, Biller adapter, Audit are called through ports), **C for Notifications and Reconciliation** (`PaymentCompleted`, `PaymentFailed`, `PaymentPending` events). Phase 2 step 1 uses an in-process event bus, step 2 swaps it for the broker without changing publishers (`EventBusPort`).

## Consequences
+ Hard case 5 holds by construction: a dead SMS provider cannot affect payment state.
+ Event payloads are small and carry the reference; consumers load details by reference.
- Publishing after commit can lose an event on a crash: use a **transactional outbox** table written in the same transaction, relayed to the broker (planned for the broker step).
- Consumers must deduplicate by (event name, payment reference).
