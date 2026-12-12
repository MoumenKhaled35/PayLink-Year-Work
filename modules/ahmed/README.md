# PayLink - Student 4 (Ahmed): Message Broker, Notifications, Reconciliation

Event-driven modules that run **outside** the payment path (ADR-004, `docs/adr/`).

## Run the tests (no Docker, no Redis, no Postgres needed)
    pip install -r requirements.txt
    pytest -v --cov           # all modules; coverage gate 70% from pyproject.toml

## Run the system
    docker compose up --build
    # drop a nightly file into deploy/settlement-inbox/ : settlement_<biller_service_id>_<YYYYMMDD>.csv
    # header: reference,amount,status[,settled_at]   status: PAID | FAILED
    docker compose logs -f notifications-worker reconciliation-worker

## Layout
    broker/            events.py (contract), in_process.py (Observer), redis_streams.py (publisher,
                       consumer group, DLQ), publisher.py (ResilientPublisher, build_publisher), worker.py
    notifications/     domain/ (templates, service: 3 retries then undelivered), adapters/ (SQL repo,
                       HTTP gateway, log sender, contacts), consumer.py, container.py
    reconciliation/    domain/ (parser, service: Unknown resolution, CRITICAL_DISCREPANCY),
                       adapters/ (payments adapter, alerts, report store), consumer.py (handler + inbox),
                       container.py

## Configuration (environment)
| Variable | Used by | Default |
|---|---|---|
| `REDIS_URL` | api (publisher), workers | unset = in-process bus |
| `DATABASE_URL` | notifications worker | `sqlite:///notifications.db` |
| `CONTACTS_FILE` | notifications worker | `contacts.json` |
| `SMS_/PUSH_/EMAIL_GATEWAY_URL`, `_GATEWAY_KEY` | notifications worker | unset = log sender |
| `NOTIFY_MAX_RETRIES`, `NOTIFY_RETRY_DELAYS` | notifications worker | `3`, `30,120,600` seconds |
| `SETTLEMENT_INBOX`, `REPORTS_DIR`, `INBOX_SCAN_SECONDS`, `RECON_CUTOFF` | reconciliation worker | `/data/...`, `30`, `23:00` (Cairo) |
| `MAX_DELIVERIES`, `MIN_IDLE_MS`, `STREAM_START_ID` | both workers | `5`, `30000`, `0` |

## Assumptions to confirm with the team / TA
* **A-18** settlement file format and name (above) and the 23:00 Cairo cutoff: the brief does not define them.
* A settlement line that shows a `Failed`/`Refunded`/`Rejected` payment as `PAID` (or a `Completed` one as `FAILED`)
  is flagged `CRITICAL_DISCREPANCY` and never auto-corrected (US-26.3).
* Unknown payments missing from the file after the cutoff become `Failed` then `Refunded` (A-13).

## Integration notes for teammates
* `payments/container.py` now uses `build_publisher()` for `events` (the TODO that named Ahmed).
* `notifications` needs a contact directory: replace `JsonContactDirectory` with an adapter over Accounts (Student 1).
* Event payloads carry reference, total, state and reason only; to put biller name, fee or new balance in the SMS
  (US-22.1) the payment service must add those fields to `_payload`, or the worker must load them by reference.
* The Django project has no migrations yet and `paylink/settings.py` reads `POSTGRES_*` (not `DATABASE_URL`);
  compose passes both so the reconciliation worker can connect once the tables exist.
