# Design pattern notes (Moamen): State and Command

Fill the **AI prompt / AI answer / critique** parts yourself with your real prompts (also add them to `docs/prompt-log.md`). They must be honest; do not copy the text below as if an AI had written it.

## 1. State pattern  (`payments/domain/states.py`, `entities.py`)
- **Problem:** the 9 allowed transitions must be enforced everywhere; `if state == ...` chains spread across the service allow illegal moves (Unknown -> Refunded).
- **Before (typical first version):** a `status` string and `if/elif` in `PaymentService`, any code could assign `payment.status = "Refunded"`.
- **AI refactoring prompt:** _<paste your prompt>_ **AI answer:** _<paste>_
- **Critique (what to check in the AI answer):** does it add a class per state *and* a separate transition table (duplication)? does it allow transitions that are not in section 2.5? does it let callers set `state` directly? does `Unknown` get a path to `Refunded`?
- **Final code:** one class per state, each owning its `transitions` dict; `Payment.apply(event)` is the only way to change state and appends a history entry; tests check all 8x8 pairs.

## 2. Command pattern  (`payments/domain/commands.py`)
- **Problem:** "send to biller" and "re-query after 1/5/15 min" must be executable now or later, by a worker, and retried without duplicating logic.
- **Before:** `time.sleep` / ad-hoc scheduling inside the service.
- **Final code:** `SendToBillerCommand` and `RequeryBillerCommand(reference, attempt)`; each only calls a service method with ids (serializable, so a Celery task can carry it). Delays come from `PaymentConfig` (configuration, not code).
- **Critique points:** commands hold the service object, so for Celery serialize `(name, reference, attempt)` and rebuild the command in the task; commands must be idempotent (they re-check the state under lock).

## Pattern -> folders
| Pattern | Folders / files |
|---|---|
| State | `payments/domain/states.py`, `payments/domain/entities.py` |
| Command | `payments/domain/commands.py`, `payments/domain/service.py` |
