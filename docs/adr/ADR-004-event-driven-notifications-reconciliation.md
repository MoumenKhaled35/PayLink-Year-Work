# ADR-004: Notifications and Reconciliation become event-driven (Redis Streams)

**Status:** Accepted · **Owner:** Student 4 (Ahmed) · **Date:** 2026-12-12 · **Builds on:** ADR-002 (option C)

## Context
In the monolith-style first version, the payment service would call the SMS/Push/Email code
and the reconciliation code directly (same process, same call stack). That has three problems:

1. **Hard case 5.** A slow or dead SMS provider blocks the payment thread, or an exception in
   the notification code can roll back a payment that the biller already confirmed.
2. **Hard case 7 and A-13.** Reconciliation needs the nightly files and a long-running job; it
   does not belong in the request path at all.
3. **Modifiability (NFR-4).** Adding a new reaction to a payment (for example an ops e-mail)
   would mean editing `PaymentService`.

## Options for the broker
| Option | Pros | Cons |
|---|---|---|
| In-process bus only | Zero infrastructure; good for tests | Same process: a crash or a slow subscriber still affects the payment service; no retry after restart |
| RabbitMQ | Rich routing, per-message ack, mature | One more heavy service, more concepts (exchanges, bindings) than we need |
| **Redis Streams** (chosen) | One small container; consumer groups give one copy of every event per module; ack, pending list and re-claim give at-least-once; AOF keeps unread events across restarts | No built-in routing or dead-letter (we add a DLQ stream ourselves); less tooling than RabbitMQ |
| Kafka | Very high throughput, replay | Far too heavy for this project |

## Decision
* `docker-compose.yml` gets a `redis` service and two worker services built from the same image:
  `notifications-worker` and `reconciliation-worker`.
* The payment service keeps publishing through `EventBusPort.publish(name, payload)` (no change
  to Moamen's domain code). `payments/container.py` now uses `broker.publisher.build_publisher()`:
  with `REDIS_URL` it is a `ResilientPublisher(RedisStreamsPublisher)`, otherwise an
  `InProcessEventBus` (tests, development).
* One stream `paylink.events`, one **consumer group per module** (`notifications`,
  `reconciliation`). Each module sees every event and ignores the ones it does not handle.
* **At-least-once delivery.** A message is acknowledged only after its handler succeeds. A failed
  message stays pending and is re-claimed after `MIN_IDLE_MS`. After `MAX_DELIVERIES` (5) it goes to
  `paylink.events.dlq` with the error. **Consumers are idempotent**: notifications deduplicate on
  `(event name, payment reference, channel)`; reconciliation deduplicates on the file checksum and
  every state change goes through the payment state machine, which ignores repeats.
* The publisher **never raises** into the payment path: `ResilientPublisher` buffers (bounded)
  and re-sends in order, and the Redis client uses 1 s socket timeouts.

## Event contract
| Event | Published by | Consumed by |
|---|---|---|
| `PaymentCompleted`, `PaymentFailed`, `PaymentPending` | Payment Processing | Notifications |
| `SettlementFileReceived` | Reconciliation inbox watcher (or any file-transfer job) | Reconciliation |
| `CriticalDiscrepancyDetected` | Reconciliation | Open: support dashboard / ops e-mail |

When reconciliation resolves an `Unknown` payment it calls `PaymentService.apply_biller_result`,
which publishes `PaymentCompleted`/`PaymentFailed`: the customer is notified through the same
event path, with no special code (US-26 criterion 1).

## Before and after
```
BEFORE (monolith call stack)                 AFTER (event-driven)
PaymentService.pay()                         PaymentService.pay()
  -> sms.send()        <- can block/fail       -> events.publish("PaymentCompleted")   (returns at once)
  -> push.send()                                          |
  -> reconciliation.x()                            Redis Streams  paylink.events
                                                     |                    |
                                          group notifications     group reconciliation
                                          (retry 3x, undelivered)  (files, Unknown, CRITICAL)
```

## Consequences
+ Hard case 5 holds by construction and is tested end to end (`notifications/tests/test_hard_case_5.py`).
+ Workers scale and restart independently; a worker outage only delays notifications.
- Eventual consistency: the SMS can arrive after the API response.
- **Known limit (planned):** the event is published after the payment transaction commits. If the
  API process dies between the commit and the publish, or during a Redis outage with a full or lost
  in-memory buffer, that event is lost. The fix is a **transactional outbox** (an `outbox` table
  written in the same transaction and relayed to Redis). Not built yet; needs a change in Moamen's
  repository layer.
- `STREAM_START_ID` defaults to `0`: a **new** consumer group replays the whole stream. That is
  right for the first deployment, but set it to `$` when adding a group to a stream that already has
  history, or customers would get old messages.
