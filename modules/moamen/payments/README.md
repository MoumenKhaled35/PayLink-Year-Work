# Moamen — Payment Processing & Audit

This folder contains only Moamen's Payment Processing module. The domain layer is plain Python and is independent of Django, FastAPI, and SQLAlchemy.

## Structure

- `payments/domain/`: entities, commands, ports, service, and payment state machine.
- `payments/adapters/`: in-memory test adapters and SQLAlchemy/PostgreSQL payment repository.
- `audit/`: SQLAlchemy audit model and adapter. Audit rows are append-only; ORM hooks prevent updates/deletes and PostgreSQL installs a database trigger as a second guard.
- `payments/api.py`: FastAPI router (`POST /api/payments/`, `GET /api/payments/{reference}/`).
- `payments/container.py`: composition root; uses `DATABASE_URL` for SQLAlchemy/PostgreSQL persistence and in-memory adapters when it is unset.
- `docs/`: SQL trigger and supporting design/TDD/quality notes.

## Tests

Run from the repository root:

```bash
python -m pytest -q modules/moamen/payments/payments/tests
```

## Shared application integration

The router is intentionally not registered in the shared `app/main.py`, because that file belongs to the project integration/root layer and is outside Moamen's module. The owning integration change is:

```python
from modules.moamen.payments.payments.api import router as payments_router
app.include_router(payments_router)
```

Do not paste this into the repository unless the team authorizes the shared `app/main.py` change.

## ADR location

`docs/adr/ADR-001..004` belongs at the repository-level `docs/adr/` path. ADR-004 is retained as shared project documentation; only ADR-001 through ADR-003 are Moamen's authored decisions.
