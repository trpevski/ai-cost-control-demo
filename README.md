# AI cost control per tenant

A tenant has **$6 left** in a $100 monthly budget. Two workers each request a $4 AI operation at the same time. How do you prevent both from spending the same balance?

This demo runs two Python threads against **real PostgreSQL**. A deterministic mock provider simulates AI usage. All prices are synthetic. You can run the full demo without an API key or a paid request.

Companion to [Per-Tenant AI Cost Control With Limits, Budgets and Alerts](https://trpevski.com/blog/ai-cost-control-per-tenant).

## Run the demo

Install Docker with Compose v2 or newer, Make and OpenSSL. From the repository root, run

```sh
make up
make seed
make demo
make verify
```

`make up` creates a private `.env`, fills empty credentials, builds the containers and applies migrations. The first build downloads images and dependencies. Keep `HMAC_SECRET` stable so the service can recognize replays.

`make seed` records $94 of synthetic usage once per UTC month for the API tenant. **Each demo run uses a separate tenant** and a fixed January 2026 clock, so you can repeat the race without changing the API tenant’s balance.

### Observed results

```text
Unsafe accepted=2 spent=102
Atomic accepted=1 denied=1 calls=1 held=4.00 spent=98.00 reserved=0.00
```

| Outcome | Read, then spend | Atomic reservation |
|---|---:|---:|
| Requests accepted | 2 | 1 |
| Requests denied | 0 | 1 |
| Final spending | $102 | $98 |
| Over budget | $2 | $0 |

The [verification report](docs/demo-results.md) includes the PostgreSQL version, test results and repeated concurrency checks.

## Why the two approaches differ

The [unsafe example](examples/unsafe.py) makes both workers finish reading the balance before either can write. Both see $6 available and approve their own $4 charge.

The [atomic example](examples/naive_vs_atomic.py) checks the balance and reserves funds in one conditional PostgreSQL `UPDATE`. Either worker can win. The diagram shows worker A winning.

```mermaid
sequenceDiagram
    participant A as Worker A
    participant DB as PostgreSQL
    participant B as Worker B
    participant P as Mock provider
    Note over A,B: $100 limit, $94 spent, $6 available
    A->>DB: Reserve $4
    DB-->>A: Committed, $2 available
    A->>DB: Claim the provider attempt
    DB-->>A: Claim committed
    A->>P: Generate
    Note over DB,P: Pause before settlement
    B->>DB: Reserve $4
    DB-->>B: Denied, only $2 available
    Note over A,B: $94 spent, $4 reserved
    P-->>A: Confirm $4 of usage
    A->>DB: Settle the reservation
    Note over A,B: $98 spent, $0 reserved, $2 available
```

The demo pauses the mock provider so another connection can inspect the committed reservation. In the output, `held` is the amount observed during that pause. `reserved` is the balance after settlement.

## How a generation request works

```mermaid
flowchart TD
    A[Authenticate and validate] --> B{Existing idempotency key?}
    B -->|Yes| C[Return status or payload conflict]
    B -->|No| D[T1 Check rate and reserve estimated cost]
    D -->|Denied| E[Record rejection]
    D -->|Admitted| F[T2 Claim one provider attempt]
    F --> G[Call provider outside the transaction]
    G --> H{Charge known?}
    H -->|Usage confirmed| I[T3 Record actual cost and close hold]
    H -->|No charge confirmed| J[T3 Release hold]
    H -->|Uncertain| K[Keep hold and alert operator]
    K --> L[Review evidence]
    L -->|Usage confirmed| I
    L -->|No charge confirmed| J
```

**A reservation limits estimated spending at admission.** If the provider reports a $7 charge against the $4 hold, the ledger records $101 spent and a $1 overage. A timeout leaves the hold open until an administrator supplies evidence. The service cannot guarantee an absolute invoice ceiling or exactly-once external execution.

See [architecture and pricing](docs/architecture.md) for versioned rates, UTC billing periods, fixed-minute rate limits, alerts and the optional OpenAI adapter.

## Try the API

Open [Swagger UI](http://127.0.0.1:8000/docs) or run these commands after `make seed`. The shell example uses `curl` and `uuidgen`.

```sh
. ./.env
base=http://127.0.0.1:8000/v1
auth="Authorization: Bearer $TENANT_TOKEN"
key=$(uuidgen)

curl -sS "$base/generate" \
  -H "$auth" \
  -H "Idempotency-Key: $key" \
  -H 'Content-Type: application/json' \
  -d '{"feature":"summary","model":"demo","input":"Example","max_output_tokens":40}'
```

Repeat **only the POST command** with the same key and body. The replay returns `replayed: true` and operation metadata. It skips the provider call and leaves the balance unchanged. Generated text is available only in the first successful response.

```sh
curl -sS -H "$auth" "$base/budget"
curl -sS -H "$auth" "$base/usage?group=day"
curl -sS -H "$auth" "$base/alerts"
```

### Simulate a timeout

```sh
MOCK_PROFILE=timeout docker compose up -d api
```

Run the generation example with a fresh key and sufficient budget. Inspect the `UNKNOWN` operation, reserved balance and alert. Follow the [manual recovery instructions](docs/api.md#manual-recovery) to resolve it. Restoring the default provider leaves existing holds intact.

```sh
docker compose up -d api
```

Other mock profiles include `success`, `free`, `charged`, `missing`, `discount` and `overrun`. See the [API contract](docs/api.md) and [HTTP examples](examples/requests.http) for all endpoints.

## Development commands

| Command | What it does |
|---|---|
| `make setup` | Create local credentials before running individual test targets |
| `make up` | Run setup, build, migrate and start the API |
| `make seed` | Seed the API tenant for the current UTC month |
| `make demo` | Run both concurrency examples |
| `make lint` | Check formatting and lint with Ruff |
| `make typecheck` | Run mypy |
| `make test-unit` | Test domain logic and the SDK with simulated HTTP responses |
| `make test-integration` | Migrate isolated PostgreSQL and run the single-pass cases |
| `make test-stress` | Repeat three concurrency scenarios 20 times |
| `make verify` | Run quality checks, migrations, all tests and both examples |
| `make down` | Stop services and discard temporary test storage while keeping the demo volume |

<details>
<summary>Compose commands and troubleshooting</summary>

After `make setup`, the equivalent startup, seed, demo and test commands are

```sh
docker compose up -d --build
curl -fsS --retry 10 --retry-connrefused http://127.0.0.1:8000/readyz
docker compose run --rm api python -m app.cli seed-demo
docker compose run --rm api python -m examples.naive_vs_atomic
docker compose --profile test run --rm test
```

- **API unavailable** — Check `docker compose ps -a` and `docker compose logs migrate`. Exit code 0 is normal for the one-shot migration job.
- **Docker socket inaccessible** — Check that `docker ps` works in your shell.
- **Port 8000 busy** — Change the host port in `compose.yaml` and update the example URLs.
- **Database authentication failed** — Restore the password used to initialize the volume.
- **Stale code** — Rebuild with `make up` after source changes.

To erase fixtures only in the migrated test database, run `docker compose --profile test run --rm test python -m app.cli reset-test`.

</details>

## Scope

This demo is for local use on loopback. Production deployments would need TLS, managed identities, least-privilege database roles and monitoring. Agent steps can share a `run_id` while using independent keys. Whole-run reservations, automatic recovery, invoice matching and external alert delivery are outside the demo.

License selection is pending.
