# Deployment options: local Docker Compose vs VM vs managed container service

PayLink after Student 4's work is **five containers** (api, notifications worker, reconciliation worker,
PostgreSQL, Redis) with two properties that decide the comparison: the **workers must run all the time**
(they poll the broker and retry notifications) and **money data needs backups and a rollback path**.
No prices are quoted: they change, so fill the cost row from each provider's calculator on the day you present.

| Criterion | A. Local (Docker Compose on one machine) | B. Cloud VM (e.g. AWS EC2, Azure VM, DigitalOcean droplet) | C. Managed containers (e.g. AWS ECS Fargate, Google Cloud Run, Azure Container Apps) |
|---|---|---|---|
| What we run | Same `docker-compose.yml` | Same `docker-compose.yml` on a rented Linux machine | One service per container image; DB and Redis usually become managed services |
| Setup effort | Lowest: already done | Low-medium: create VM, install Docker, firewall, DNS, TLS, runner/SSH | Medium-high: registry, service definitions, networking, IAM, secrets, managed DB/Redis |
| Cost shape | Hardware and electricity we already have | Fixed monthly price for the VM, runs 24/7 whether busy or not | Pay per CPU/memory-second or per request, plus managed DB/Redis; can be higher for always-on workers, lower for bursty APIs |
| Availability | One machine = single point of failure; offline when the laptop sleeps | One VM = single point of failure unless we add a second; provider SLA covers the host only | Health checks, restarts and multi-instance spread are built in; best of the three |
| Scaling | Manual, limited by the machine | Vertical (bigger VM) or a second VM by hand | Horizontal by setting instance counts or rules; notification workers scale without touching the API |
| Deploy / rollback | Our scripts: `deploy-local.sh` + `rollback-local.sh` (tested with fakes) | Same scripts over SSH or a self-hosted runner; rollback = old image tag | Platform keeps revisions: roll back by shifting traffic to the previous revision, no scripts to maintain |
| Data (PostgreSQL, Redis AOF) | Docker volumes on one disk; backups are our job | Volumes on the VM disk plus snapshots; backups are our job | Managed PostgreSQL gives automatic backups and point-in-time recovery; managed Redis is a separate paid service |
| Secrets | `.env` file | `.env` or the provider's secret store | Native secret manager integrated with IAM |
| Security / compliance | Network is ours; nothing is exposed unless we publish ports | We own OS patching, firewall and SSH hardening | Provider patches the platform; we own IAM and image scanning. Payment data needs a documented control either way |
| Observability | `docker compose logs` | Same + install an agent | Central logs and metrics out of the box |
| Fit for PayLink | **Best for Phase 2 demo and grading**: free, reproducible, shows the pipeline | **Good first "real" step**: cheapest way to get a public URL, keeps Compose unchanged | **Best for production**, because the money path needs backups, health-based restarts and revisions; needs the most work |

## Specific points for our design
* **Always-on workers.** On Cloud Run-style platforms a worker that only polls Redis needs a
  minimum-instance setting (or a different trigger), otherwise it is scaled to zero and nothing reads the
  stream. On ECS/Container Apps it is simply a service with a desired count of 1.
* **Redis.** In Compose it is a container with AOF. In the cloud, use the provider's managed Redis if it
  supports Streams and persistence; check the durability settings before trusting it with payment events.
* **Settlement files.** The inbox is a bind mount locally. In the cloud it becomes object storage or an
  SFTP drop plus a small job that publishes `SettlementFileReceived`; the reconciliation worker already
  works from that event.
* **Outbox.** Cloud failures (instance killed mid-request) make the transactional outbox from ADR-004
  more important than it is on one local machine.

## Recommendation
Keep **A** for the course demo (fully scripted, health-checked, with rollback). Document **B** as the
cheapest path to a public URL (same Compose file, add TLS and backups). Recommend **C** for a real launch,
with managed PostgreSQL first because that is where the money data and the backup risk are.
