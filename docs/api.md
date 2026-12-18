# HTTP contract

The API listens on 127.0.0.1 port 8000. Use JSON, Content-Length and at most 16 KiB per write. Every call gets an X-Request-ID. Operation metadata retains the original request ID across replays. IDs below stand for UUIDs. Response fragments show selected fields. [Executable examples](../examples/requests.http) cover every endpoint.

| Request | Access and input | Success example | Behavior and errors |
|---|---|---|---|
| GET /healthz | Public | `{"ok":true}` | Process only |
| GET /readyz | Public | `{"ok":true}` | Queries the tenants table, 503 if unavailable |
| POST /v1/generate | Tenant bearer, UUID v4 Idempotency-Key, body below | `{"status":"SUCCEEDED","output":"Demo summary","replayed":false,"actual_cost":"4.000000000"}` | Admission, claim, provider, settlement. See statuses below |
| GET /v1/budget?period=2026-01 | Tenant | `{"spent":"94.000000000","reserved":"4.000000000","remaining":"2.000000000","unknown_attempts":0}` | One snapshot. 404 absent |
| GET /v1/usage?group=feature | Tenant | `[{"category":"summary","cost":"4.000000000","calls":1}]` | Read settled entries. Filter by feature/model. Group by day, feature, model or provider. Day uses UTC settlement time |
| GET /v1/alerts?limit=10 | Tenant | `[{"type":"HARD","details":{"reason":"insufficient"}}]` | Read committed SOFT, HARD, OVERRUN and UNKNOWN events |
| GET /v1/operations/{id} | Tenant | `{"status":"UNKNOWN","actual_cost":null}` | Read metadata without output. 404 absent or foreign |
| POST /v1/admin/tenants | Admin, `{"name":"lab"}` | `{"id":"<tenant>"}` | One insert. Use an opaque label of 1–64 letters, digits, underscores or hyphens |
| PUT /v1/admin/tenants/{tenant_id}/budgets/{period} | Admin, `{"budget_limit":"100","currency":"USD","soft_limit_bps":8000}` | `{"budget_limit":"100.000000000"}` | Upsert serializes with reservations. 404 absent tenant, 409 below exposure. Decimal string 0–1 billion, up to 9 fractional digits, 1–9999 bps |
| GET /v1/admin/reconciliation?state=UNKNOWN | Admin | `[{"id":"<operation>","attempt_id":"<attempt>","status":"UNKNOWN"}]` | Read unknown work immediately or ADMITTED and DISPATCHING after five minutes |
| POST /v1/admin/operations/{id}/cancel | Admin, evidence and resolution_key UUIDs | `{"status":"CANCELLED"}` | Lock and release only ADMITTED. 409 once claimed |
| POST /v1/admin/operations/{id}/resolve | Admin, evidence, resolution_key, attempt_id, decision and optional usage | `{"status":"FAILED_NO_CHARGE"}` | T3 plus audit. 404 missing, 409 conflicting decision, 422 inconsistent usage |

Period is YYYY-MM and defaults to the current UTC month on reads. Usage and alert lists take period. All lists use limit 1–100 (default 50) and cursor as a zero-based offset up to 100000. Concurrent writes may move offsets. New tenants need a server-side mapping. Set EXTRA_TENANTS in .env to comma-separated UUID=token pairs, with independent random hex tokens of at least 32 characters, then recreate the API. Keep the admin credential separate.

## Generation

```json
{"feature":"summary","model":"demo","input":"Example","max_output_tokens":40}
```

Input must be nonblank and at most 4096 UTF-8 bytes. Output cap is an integer from 1 through 4096 for mock. Optional run_id groups work. Optional retry_of must reference a terminal failed or cancelled operation of this tenant and requires a new key. No client pricing or tenant fields. A UUID collision with changed semantics returns 409 IDEMPOTENCY_CONFLICT. Exact replay returns replayed=true without output or another invocation. A stable rejection requires a new key for a new attempt.

200 means success. 202 means ADMITTED, DISPATCHING or UNKNOWN. Poll the operation. 502 distinguishes FAILED_SETTLED from FAILED_NO_CHARGE. 409 covers cancellation, BUDGET_EXCEEDED and invalid transitions. 429 RATE_LIMITED includes Retry-After in seconds. 503 covers missing budget, unavailable pricing or transient database failures. After a lost response look up the original operation by replaying the same key. Invalid credentials return 401, wrong role 403, invalid data 422, missing length 411 and oversized body 413.

Errors include `{"code":"INVALID_REQUEST","message":"invalid request","request_id":"<uuid>"}` plus operation_id when a durable decision is available.

## Manual recovery

Use the shell variables from the README. Inspect the provider record first. Staleness alone says nothing about whether a charge occurred. Ensure a stale worker has stopped. Keep evidence outside this system and pass its UUID. Use the same resolution key and payload after a lost response.

```sh
admin="Authorization: Bearer $ADMIN_TOKEN"
curl -sS -H "$admin" "$base/admin/reconciliation"
# Set op, attempt and evidence to verified IDs from the incident.
resolution=$(uuidgen)
curl -sS -H "$admin" -H 'Content-Type: application/json' "$base/admin/operations/$op/resolve" \
  -d "{\"attempt_id\":\"$attempt\",\"evidence\":\"$evidence\",\"resolution_key\":\"$resolution\",\"decision\":\"FAILED_NO_CHARGE\"}"
```

Only choose FAILED_NO_CHARGE with explicit evidence. For confirmed use, choose SUCCEEDED or FAILED_SETTLED and include e.g. `"usage":{"input_tokens":10,"cached_input_tokens":2,"output_tokens":27}`. Use actual verified counts, including zero where confirmed. If the model or charge categories cannot be represented, keep the hold open. For undispatched work use /cancel with just evidence and resolution_key.
