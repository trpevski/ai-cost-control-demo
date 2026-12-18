# Where spending decisions happen

```mermaid
sequenceDiagram
  participant API
  participant DB as PostgreSQL
  participant P as Provider
  API->>DB: T1 insert operation, consume rate slot, reserve and commit
  API->>DB: T2 lock admitted operation, insert unique claim and commit
  API->>P: One bounded request
  P-->>API: Usage, no charge or uncertain
  API->>DB: T3 lock operation, reservation, attempt, budget
  API->>DB: Post ledger and events together or retain hold
```

The authenticated tenant and user, validation model and provider are selected server-side. The demo uses the tenant UUID as its single user ID. The HMAC covers that ID and the validated body, including optional run and retry links. A unique tenant/key insert elects the only caller allowed to proceed. PostgreSQL READ COMMITTED gives the losing caller a new snapshot on the following SELECT. Matching keys return current metadata, including prior denials. Different input conflicts.

The fixed UTC minute counter allows 60 distinct attempts by default (RPM). Budget denials consume a slot. Up to twice the limit can arrive across a minute boundary. The budget update in app/services/accounting.py checks positive amount and spent + reserved + amount <= budget_limit on the row it changes. PostgreSQL [rechecks the condition after waiting](https://www.postgresql.org/docs/current/transaction-iso.html). Admin updates use the same row and reject a limit below exposure. There is no automatic rollover. Provision the next UTC month before it starts. Late charges follow the admission budget even when invoice dates differ.

## Pricing and evidence

The mock charges $100,000 per million output tokens and zero for input. A cap of 40 reserves $4. The discount profile returns 27 tokens for $2.70, releasing $1.30. The overrun profile reports 70 tokens deliberately, independent of the cap.

For rates per million, sum (input minus cached) × input rate, cached × cached rate and output × output rate. Divide once by a million and round upward to nine decimal places. Reasoning is included in output. Reserve at the larger input rate plus the full output cap. The reservation pins an immutable version. Settlement removes the whole hold, adds uncapped actual cost and inserts unique usage. Zero confirmed usage is valid. No-charge evidence releases without invented tokens. The immutable ledger sum equals spent. Open holds sum to reserved.

Exposure equals spent plus reserved. Remaining floors limit minus exposure at zero. Monetary and exposure overages separately measure positive excess of spent and exposure. Soft (default 8000 basis points) and hard events deduplicate per budget. A hard event can mean a denied estimate even with money remaining. Overrun and unknown events deduplicate by attempt. The API reads persisted events. Logging occurs after commit. There is no notification service.

## Optional OpenAI adapter

Compose intentionally supplies no live credentials. Review the [snapshot](https://developers.openai.com/api/docs/models/gpt-5.4-mini), [Responses contract](https://developers.openai.com/api/reference/resources/responses/methods/create), [pricing](https://developers.openai.com/api/docs/pricing), [caching](https://developers.openai.com/api/docs/guides/prompt-caching) and [SDK retries](https://github.com/openai/openai-python#retries) before any paid use. Verify access and category definitions. Only the default tier, text input, no tools and no prior conversation are supported. SDK 2.54.0 sends store=false with a 20-second HTTP timeout and zero retries. Provider retention policies still apply.

For an isolated opt-in environment migrate a fresh database, provision a small budget with the admin API and insert a new immutable schedule using psql variables set to verified decimal rates, version and UTC effective instant.

```sql
INSERT INTO pricing_versions(provider,model,version,input_rate,cached_rate,output_rate,effective_at,source_url)
VALUES ('openai','gpt-5.4-mini-2026-03-17',:'version',:'input',:'cached',:'output',:'effective','https://developers.openai.com/api/docs/pricing');
```

Supply DATABASE_URL and the three auth secrets to the API process. Set OPENAI_MODEL=gpt-5.4-mini-2026-03-17, PRICE_VERSION matching that row, PRICE_VERIFIED=1, ENABLE_OPENAI=1 and inject OPENAI_API_KEY through your secret manager. Start with `uv run --frozen uvicorn app.main:app --no-access-log`. The generation example must use this model and a cap of 16–4096. No real prices ship here.

The estimator uses UTF-8 byte length plus 256 tokens of framing allowance for a single text input. This is a heuristic, not exact tokenization. Missing fields, unrecognized usage categories, cache writes or mismatched model/tier leave funds held. Resolve only representable charges. Discounts, taxes and adjustments are outside this ledger.
