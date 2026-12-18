# Local verification

2026-12-18, Docker Compose 5.1.4, PostgreSQL 16.16, Python 3.12.16. The frozen image used FastAPI 0.162.5, Pydantic 2.14.3, SQLAlchemy 2.1.8, psycopg 3.3.9, Alembic 1.20.1, Uvicorn 0.54.0, HTTPX 0.28.1, OpenAI 2.54.0, pytest 9.2.0, Ruff 0.16.8 and mypy 2.1.0. The first run preceded the initial commit.

The README startup, migration on empty storage, readiness and seed succeeded. The initial test command passed 54 cases. After adding database integrity and admin recovery checks, the final verification command passed 56 tests without warnings. This includes C01–C20 and 20 additional repetitions of C02–C04. Each stress iteration compares settled charges and open commitments against the counters, and checks provider calls. Twenty $1 jobs admitted six and rejected fourteen. A duplicate-key burst dispatched once.

The sandbox denied Docker socket access when invoked through make verify. Running its Compose recipe directly succeeded.

```sh
docker compose --profile test run --rm --build test sh -ec 'ruff format --check . && ruff check . && mypy app examples && python -m alembic upgrade head && python -m pytest -q && export HMAC_SECRET=$(python -c "import secrets;print(secrets.token_hex(32))") && python -m examples.naive_vs_atomic'
```

Observed output (timing omitted)

```text
29 files already formatted
All checks passed!
Success: no issues found in 20 source files
56 passed
Unsafe accepted=2 spent=102
Atomic accepted=1 denied=1 calls=1 held=4.00 spent=98.00 reserved=0.00
```

The unsafe barrier forces both initial reads. The atomic latch inspects committed holds while the provider waits. Synthetic results establish the tested accounting behavior only. No paid API traffic, remote CI run, load benchmark or deployment was performed.

A fresh local clone of 4dcba6a passed the README setup and Compose commands on empty database volumes. The test profile passed all 56 cases. A separate HTTP smoke check against Uvicorn returned ok from both probes. Two matching POST requests returned replayed=false followed by replayed=true. The budget moved from $94 to $98 once. The API log contained only startup messages.
