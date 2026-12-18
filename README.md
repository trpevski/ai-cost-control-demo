# AI cost control per tenant

A runnable companion to [Per-Tenant AI Cost Control With Limits, Budgets and Alerts](https://trpevski.com/blog/ai-cost-control-per-tenant). Two workers each want to spend $4. Their tenant has $6 left. Run both approaches on PostgreSQL and inspect what happens before either provider response arrives.

## Quick start

Use Docker with Compose v2 or newer, Make and OpenSSL. The first build downloads images and Python dependencies. The mock provider runs locally without a paid key.

```sh
cp .env.example .env
make setup
docker compose up -d --build
curl -fsS --retry 10 --retry-connrefused http://127.0.0.1:8000/readyz
docker compose run --rm api python -m app.cli seed-demo
docker compose run --rm api python -m examples.naive_vs_atomic
docker compose --profile test run --rm test
```

Setup fills empty fields with independent random hex values. Keep .env private. Preserve HMAC_SECRET for the lifetime of the ledger or matching replays will conflict. The demo tenant ends in 0001. Its seed posts a synthetic $94 usage record once per UTC month and leaves existing balances intact. The race uses a separate fresh tenant each time and a fixed January 2026 clock. See [measured results](docs/demo-results.md).

| Command | Effect |
|---|---|
| make setup / make up | Configure secrets / configure, build, migrate and start |
| make seed / make demo | Seed the running demo / run both races |
| make lint / make typecheck | Check Ruff format and lint / run mypy |
| make test-unit | Domain and offline SDK tests |
| make test-integration | Migrate isolated PostgreSQL and run single-pass cases |
| make test-stress | Repeat three concurrency tests 20 times |
| make verify | Build the test image, check quality, migrate, run all tests and both races |
| make down | Stop services and discard temporary test storage, keeping the demo volume |

Run setup before individual test targets. Use `docker compose --profile test run --rm test python -m app.cli reset-test` only to erase fixtures in the migrated tester database. Rebuild after source changes. Check `docker compose ps -a` and `docker compose logs migrate` if readiness fails. Exit 0 is normal for the migration job. If port 8000 is busy change the host port in compose.yaml. For a database authentication failure restore the password used to initialize the volume. Verify Docker is running with `docker ps` if the socket is inaccessible.

## Follow a request

```mermaid
flowchart LR
  A[Bearer identity] --> B[T1 Deduplicate and reserve]
  B -->|new hold| C[T2 Claim attempt]
  B -->|duplicate or denial| D[Return status]
  C --> E[Provider outside SQL]
  E --> F[T3 Settle or release]
  E -->|uncertain| G[Hold for evidence]
  G --> F
```

| Unsafe read then spend | Atomic reservation |
|---|---|
| Both sessions read $94 before a barrier lets either update. Each approves $4. | The first conditional UPDATE reserves $4. The other sees $98 of exposure and fails. |
| Adding both charges produces $102. | The provider latch exposes $94 spent and $4 reserved. A $4 charge leaves $98 spent and $0 reserved. |

**Admission controls estimates.** A real $7 charge against that $4 hold leaves $101 spent. An unknown result keeps the entire hold until manual review. The database cannot guarantee exactly-once external effects or a strict invoice ceiling.

Open [Swagger](http://127.0.0.1:8000/docs). Use one UUID v4 per logical request. Running the same curl twice returns metadata on replay. Output is transient.

```sh
. ./.env
base=http://127.0.0.1:8000/v1
auth="Authorization: Bearer $TENANT_TOKEN"
key=$(uuidgen)
curl -sS "$base/generate" -H "$auth" -H "Idempotency-Key: $key" -H 'Content-Type: application/json' -d '{"feature":"summary","model":"demo","input":"Example","max_output_tokens":40}'
curl -sS -H "$auth" "$base/budget"
curl -sS -H "$auth" "$base/usage?group=day"
curl -sS -H "$auth" "$base/alerts"
```

For failure examples start the API with `MOCK_PROFILE=timeout docker compose up -d api`. Other profiles are success, free, charged, missing, discount and overrun. Restore with `docker compose up -d api`. A charged failure consumes budget. A confirmed free failure releases it. Follow [API and reconciliation](docs/api.md) for uncertain work and retry links.

[Architecture and pricing](docs/architecture.md) covers the fixed UTC minute burst, versioned prices, period attribution, and optional live settings. Each agent step can use its own key with a shared run_id. Whole-run top-ups, automated recovery, invoice matching and alert delivery remain future work. Use this local demo behind loopback only. Production would need TLS, real identity management, least-privilege database roles and operational monitoring. License selection is pending.
