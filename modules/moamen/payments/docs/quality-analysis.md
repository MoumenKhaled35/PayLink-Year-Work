# Quality analysis: performance, availability, modifiability (one page)

Choice: hexagonal modular monolith + events for Notifications/Reconciliation (ADR-001..003). Numbers below are **targets or reasoning, not measurements**; replace with Locust/k6 results before submission.

**Performance (target 100 payments/s for 60 s).**
- A payment costs about 8 short SQL statements (insert payment, lock/update, wallet hold, history, audit, capture). The biller call happens *outside* the row lock (`send_to_biller` releases the lock before `adapter.pay`), so a 2–4 s AquaCo call occupies no database row.
- Throughput by Little's law: 100/s x 3 s (slow biller) = ~300 requests in flight. A synchronous worker per request would need ~300 workers, so the biller call should run in a worker pool (Celery/threads) rather than in the HTTP worker. Idempotent retry makes this safe.
- Contention exists only per wallet row (`select_for_update`), different customers do not block each other. Hot spot: agent wallets with many payments (commission credits) — measure.
- Measure: p95 latency of the PayLink part (< 500 ms), error rate < 1 %, using Locust against mock billers.

**Availability.**
- Per-biller isolation: every biller has its own adapter, timeout (10 s) and re-query; one biller down cannot fail payments to others (NFR-3). Add a circuit breaker per biller so a dead biller fails fast.
- A timeout never loses money: state Unknown keeps the hold; 3 re-queries (1/5/15 min) then reconciliation decides. No automatic refund from Unknown.
- Notification or reconciliation outage does not touch the payment path (events + retry).
- Single deployable and single PostgreSQL are the single points of failure; mitigation: health check, restart policy, documented rollback, backups. Not highly available by design (cost/complexity trade-off).

**Modifiability.**
- New biller: one adapter class + one configuration entry; Payment Processing is unchanged (it sees only `BillerAdapterPort`). ElectroCo v2 (field names, piasters, signing) is absorbed inside the ElectroCo adapter, proven by `git diff --stat` in the report.
- New fee rule: new Strategy class (Mohamed's module). New channel: new Observer/consumer.
- Weakness: payment orchestration in `PaymentService` is the single place that knows the whole flow; keep it free of biller- or fee-specific code.
