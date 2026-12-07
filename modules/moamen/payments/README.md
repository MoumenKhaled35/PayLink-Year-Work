# PayLink (Django) - Payment Processing & Audit module (Moamen)

## Run the domain tests (no Django, no DB needed)
    python -m unittest discover -s payments/tests -t . -v        # 20 tests

## Run the full system (needs Docker; add to the team's docker-compose.yml)
    docker compose up --build
    docker compose exec api python manage.py makemigrations audit payments && python manage.py migrate
    # then apply docs/audit_trigger.sql through a RunSQL migration

## Layout
    payments/domain/   pure Python: states (State), commands (Command), service, ports
    payments/adapters/ django_repo.py (PostgreSQL), fakes.py (in-memory, for tests and until teammates merge)
    payments/container.py  composition root: swap fakes for Wallet/Fees/Fraud/Biller/Broker adapters
    audit/             immutable AuditLog + AuditPort adapter
    docs/adr/          ADR-001..003, docs/quality-analysis.md
API: POST /api/payments/ (header Idempotency-Key), GET /api/payments/<reference>/
