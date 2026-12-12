# Local deployment, health check and rollback

## What runs
`docker compose up` starts `db` (PostgreSQL), `redis` (broker), `api` (FastAPI, `/health`),
`notifications-worker` and `reconciliation-worker`. The three PayLink containers use one image,
`paylink-api:<tag>`, and every container has a Docker healthcheck (the workers touch a heartbeat file
only after a successful poll of Redis, so a worker that cannot reach the broker becomes `unhealthy`).

## Automatic deployment (CI)
`ci.yml` runs three jobs: **test** (ruff, shellcheck, compose validation, all tests, coverage gate 70%)
-> **build-images** (builds the image and runs the tests inside it) -> **deploy-local**, only on a push
to `main`:

1. `scripts/deploy-local.sh $GITHUB_SHA` builds `paylink-api:<first 12 chars of the commit>`,
   runs `docker compose up -d`, then waits (up to 30 x 2 s) until `curl /health` answers **and** the api and both workers report `healthy`.
2. Success: the tag is written to `.deploy/last-good-tag` (the old one moves to `.deploy/previous-tag`) and old images are
   pruned (the 3 newest plus the last-good and previous tags are always kept).
3. Failure: the logs are printed, the previous good tag is started again (`up -d --no-build`),
   and the job **still fails** so the team notices.

"Local" means the machine that runs the job. For a real local deployment register a **self-hosted
runner** on that machine and set the repository variable `DEPLOY_RUNNER_LABEL` to its label. Without the
variable the job runs on a GitHub-hosted runner: it proves the pipeline end to end, but the containers
disappear with the runner. Do not attach a self-hosted runner to a public repository that accepts
pull requests from strangers; the deploy job only runs on pushes to `main`.

## Rollback
| Situation | Action |
|---|---|
| The deploy failed its health check | Nothing to do: `deploy-local.sh` already restored the previous version. Fix forward and push again. |
| The deploy passed but the release is bad (found later) | `scripts/rollback-local.sh` (goes to `.deploy/previous-tag`) or `scripts/rollback-local.sh <tag>` for a specific older image. It runs `docker compose up -d --no-build` with that tag and checks health again. |
| Scripts unavailable | `PAYLINK_TAG=<old tag> docker compose up -d --no-build` and then `curl -f http://localhost:8000/health`. List tags with `docker images paylink-api`. |
| Events piled up during the incident | They are safe in Redis (AOF). Workers continue where they stopped. Messages that failed 5 times are in the stream `paylink.events.dlq` (`docker compose exec redis redis-cli XRANGE paylink.events.dlq - +`). |

Limits: database schema changes are not rolled back by these scripts (there are no migrations in the
repository yet). A rollback is only safe while the old code works with the current schema, so write
backward-compatible migrations (add first, remove later).
Tested: `tests/test_deploy_scripts.py` runs the scripts against fake `docker`/`curl` commands (success,
automatic rollback, first deploy failing, manual rollback, missing image). It has **not** been run
against a real Docker daemon by the author of this document; do one real run before the demo.

## Secrets and configuration
Compose contains the development database password only. Real gateway keys (`SMS_GATEWAY_KEY`, ...)
must come from an `.env` file that is not committed (`.env` is already in `.gitignore`) or from the CI
secret store.
