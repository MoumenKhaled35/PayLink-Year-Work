# PayLink

PayLink is a payment and bill-settlement backend system built with FastAPI, PostgreSQL, Redis, and Docker.

## Modules

- **Accounts:** User accounts, balances, and account management.
- **Payments:** Payment processing, transactions, and callback handling.
- **Billers:** Biller integrations (ElectroCo, AquaCo SOAP, TopUpNet) and mock servers.
- **Notifications & Reconciliation:** Background workers for sending notifications and reconciling settlement files.

## Quick Start

git clone https://github.com/MoumenKhaled35/PayLink-Year-Work.git && cd PayLink-Year-Work
docker compose up --build -d

Check that all services are running and healthy:

docker compose ps

## Services & Ports

| Service | Container Name | Port | Description |
| --- | --- | --- | --- |
| `api` | `paylink-api` | `8000` | Main PayLink FastAPI server |
| `mock-billers` | `paylink-mock-billers` | `8001` | Mock external biller servers |
| `db` | `paylink-db` | `5432` | PostgreSQL 16 database |
| `redis` | `paylink-redis` | `6379` | Redis 7 message broker/cache |
| `notifications-worker` | `paylink-notifications-worker` | — | Background notifications worker |
| `reconciliation-worker` | `paylink-reconciliation-worker` | — | Background settlement reconciliation worker |

## API Documentation

- **Swagger UI:** http://localhost:8000/docs
- **Mock Billers Docs:** http://localhost:8001/docs

## Running Tests

Run the test suite with coverage:

pytest --cov=app --cov=modules -v