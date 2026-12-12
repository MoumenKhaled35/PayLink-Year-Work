# Design pattern notes (Student 4): Observer / Event-Driven

Fill the **AI prompt / AI answer / critique** lines with your real prompts (also add them to
`docs/prompt-log.md`). They must be honest; the text below is the engineering analysis, not an AI log.

## Observer / Event-Driven
* **Problem:** payment code must not know who reacts to a payment (SMS, push, e-mail, reconciliation
  mirror, a future dashboard), and a reaction must never change the payment (hard case 5).
* **Before:** `PaymentService` calls notification code directly (same call stack, same transaction).
  A provider timeout blocks the payment; an exception can roll it back; adding a reaction means editing
  the payment service.
* **After:** the payment service publishes a small event through `EventBusPort`. Subscribers register
  themselves: `InProcessEventBus.subscribe(name, handler)` in one process, a Redis consumer group
  across processes. Publisher and subscribers share only the event name and payload (ADR-004).
* **What the pattern guarantees here:** the publisher never sees a subscriber's exception
  (`InProcessEventBus` catches and records it; `ResilientPublisher` buffers broker failures; the Redis
  consumer retries and dead-letters). Tests: `test_hard_case_5.py`, `test_publisher.py`,
  `test_redis_streams.py`.
* **AI refactoring prompt:** _<paste your prompt>_ **AI answer:** _<paste>_
* **Critique (what to check in an AI answer for this pattern):** does the subscriber run inside the
  payment transaction? does an exception in a subscriber reach the publisher? is delivery idempotent
  when the broker repeats a message? is there a poison-message path (DLQ) or an endless retry loop?
  does the "event" carry the whole payment (coupling) or only the reference?
* **Real defects found while testing (honest list):**
  1. A hand-built `redis.Redis(...)` kept redis-py's default retry/backoff and needed ~4 s to fail
     against a dead server; that would have stalled payments. Fixed with the `redis_client()` factory
     (the test uses the factory).
  2. A reconciliation file with unreadable lines could have refunded a payment only because its (unreadable)
     line looked "missing". The "absent from file" rule is now skipped for such files
     (`test_file_with_unreadable_lines_never_refunds_...`).

## Supporting patterns used
| Pattern | Where | Why |
|---|---|---|
| Ports and adapters (hexagonal) | `notifications/domain/ports.py`, `reconciliation/domain/ports.py` | domain code never imports Redis, SQLAlchemy, HTTP or Django |
| Adapter | `reconciliation/adapters/payments_adapter.py` | the only file that knows Moamen's `PaymentService` |
| Decorator | `broker/publisher.py::ResilientPublisher` | adds "never raise, buffer, resend in order" to any publisher |
| Template (message templates) | `notifications/domain/templates.py` | event x channel x locale, no text in code paths |
| Composite | `reconciliation/adapters/alerts.py::CompositeAlertSink` | log + broker alert, one failing sink does not hide the other |

## Pattern -> folders
| Pattern | Folders / files |
|---|---|
| Observer / Event-Driven | `modules/ahmed/broker/`, `notifications/consumer.py`, `reconciliation/consumer.py` |
