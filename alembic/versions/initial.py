from alembic import op

revision = "initial"
down_revision = None


def upgrade():
    op.execute("""CREATE TABLE tenants (
    id UUID DEFAULT gen_random_uuid() NOT NULL,
    name TEXT NOT NULL,
    active BOOLEAN DEFAULT 'true' NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (id)
)""")
    op.execute("""CREATE TABLE pricing_versions (
    id UUID DEFAULT gen_random_uuid() NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    version TEXT NOT NULL,
    input_rate NUMERIC(24, 9) DEFAULT '0' NOT NULL,
    cached_rate NUMERIC(24, 9) DEFAULT '0' NOT NULL,
    output_rate NUMERIC(24, 9) DEFAULT '0' NOT NULL,
    effective_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    source_url TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (provider, model, version),
    CHECK (input_rate>=0 and cached_rate>=0 and output_rate>=0)
)""")
    op.execute("""CREATE TABLE tenant_budgets (
    id UUID DEFAULT gen_random_uuid() NOT NULL,
    billing_period DATE NOT NULL,
    currency TEXT DEFAULT 'USD' NOT NULL,
    budget_limit NUMERIC(24, 9) DEFAULT '0' NOT NULL,
    spent NUMERIC(24, 9) DEFAULT '0' NOT NULL,
    reserved NUMERIC(24, 9) DEFAULT '0' NOT NULL,
    soft_limit_bps INTEGER DEFAULT '8000' NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    tenant_id UUID NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, billing_period),
    CHECK (currency='USD' and extract(day from billing_period)=1 and budget_limit between 0 and 1000000000 and spent>=0 and reserved>=0 and soft_limit_bps between 1 and 9999),
    FOREIGN KEY(tenant_id) REFERENCES tenants (id)
)""")
    op.execute("""CREATE TABLE operations (
    id UUID DEFAULT gen_random_uuid() NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_fingerprint TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    feature TEXT NOT NULL,
    user_id UUID NOT NULL,
    run_id UUID,
    retry_of UUID,
    model TEXT NOT NULL,
    provider TEXT NOT NULL,
    request_id UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    tenant_id UUID NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (tenant_id, id),
    FOREIGN KEY(tenant_id, retry_of) REFERENCES operations (tenant_id, id),
    UNIQUE (tenant_id, idempotency_key),
    FOREIGN KEY(tenant_id) REFERENCES tenants (id)
)""")
    op.execute("""CREATE INDEX work_age ON operations (status, created_at)""")
    op.execute("""CREATE TABLE tenant_rate_windows (
    tenant_id UUID NOT NULL,
    window_start TIMESTAMP WITH TIME ZONE NOT NULL,
    request_count INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, window_start),
    CHECK (request_count>=0),
    FOREIGN KEY(tenant_id) REFERENCES tenants (id)
)""")
    op.execute("""CREATE TABLE reservations (
    id UUID DEFAULT gen_random_uuid() NOT NULL,
    operation_id UUID NOT NULL,
    budget_id UUID NOT NULL,
    pricing_version_id UUID NOT NULL,
    estimated_cost NUMERIC(24, 9) DEFAULT '0' NOT NULL,
    actual_cost NUMERIC(24, 9),
    status TEXT DEFAULT 'OPEN' NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    tenant_id UUID NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (tenant_id, id),
    FOREIGN KEY(tenant_id, operation_id) REFERENCES operations (tenant_id, id),
    FOREIGN KEY(tenant_id, budget_id) REFERENCES tenant_budgets (tenant_id, id),
    CHECK (estimated_cost>0 and (actual_cost is null or actual_cost>=0)),
    UNIQUE (operation_id),
    FOREIGN KEY(pricing_version_id) REFERENCES pricing_versions (id),
    FOREIGN KEY(tenant_id) REFERENCES tenants (id)
)""")
    op.execute("""CREATE INDEX ix_reservations_budget_id ON reservations (budget_id)""")
    op.execute("""CREATE TABLE provider_attempts (
    id UUID DEFAULT gen_random_uuid() NOT NULL,
    operation_id UUID NOT NULL,
    status TEXT DEFAULT 'CLAIMED' NOT NULL,
    provider_request_id TEXT,
    provider_response_id TEXT,
    error TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    tenant_id UUID NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (tenant_id, id),
    FOREIGN KEY(tenant_id, operation_id) REFERENCES operations (tenant_id, id),
    UNIQUE (operation_id),
    FOREIGN KEY(tenant_id) REFERENCES tenants (id)
)""")
    op.execute("""CREATE TABLE alert_events (
    id UUID DEFAULT gen_random_uuid() NOT NULL,
    budget_id UUID NOT NULL,
    type TEXT NOT NULL,
    dedupe_key TEXT NOT NULL,
    exposure NUMERIC(24, 9) DEFAULT '0' NOT NULL,
    details JSONB NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    tenant_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(tenant_id, budget_id) REFERENCES tenant_budgets (tenant_id, id),
    UNIQUE (dedupe_key),
    FOREIGN KEY(tenant_id) REFERENCES tenants (id)
)""")
    op.execute("""CREATE TABLE usage_records (
    id UUID DEFAULT gen_random_uuid() NOT NULL,
    attempt_id UUID NOT NULL,
    reservation_id UUID NOT NULL,
    budget_id UUID NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    pricing_version_id UUID NOT NULL,
    input_tokens INTEGER NOT NULL,
    cached_input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    usage_details JSONB NOT NULL,
    cost NUMERIC(24, 9) DEFAULT '0' NOT NULL,
    currency TEXT DEFAULT 'USD' NOT NULL,
    recorded_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    tenant_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(tenant_id, attempt_id) REFERENCES provider_attempts (tenant_id, id),
    FOREIGN KEY(tenant_id, reservation_id) REFERENCES reservations (tenant_id, id),
    FOREIGN KEY(tenant_id, budget_id) REFERENCES tenant_budgets (tenant_id, id),
    CHECK (cost>=0 and cached_input_tokens between 0 and input_tokens and output_tokens>=0 and currency='USD'),
    UNIQUE (attempt_id),
    UNIQUE (reservation_id),
    FOREIGN KEY(pricing_version_id) REFERENCES pricing_versions (id),
    FOREIGN KEY(tenant_id) REFERENCES tenants (id)
)""")
    op.execute("""CREATE INDEX usage_time ON usage_records (tenant_id, recorded_at)""")
    op.execute(
        """CREATE INDEX ix_usage_records_budget_id ON usage_records (budget_id)"""
    )
    op.execute("""CREATE TABLE reconciliation_events (
    id UUID DEFAULT gen_random_uuid() NOT NULL,
    attempt_id UUID,
    reservation_id UUID NOT NULL,
    actor TEXT NOT NULL,
    evidence TEXT NOT NULL,
    decision TEXT NOT NULL,
    resolution_key UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    tenant_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(tenant_id, attempt_id) REFERENCES provider_attempts (tenant_id, id),
    FOREIGN KEY(tenant_id, reservation_id) REFERENCES reservations (tenant_id, id),
    UNIQUE (reservation_id),
    UNIQUE (resolution_key),
    FOREIGN KEY(tenant_id) REFERENCES tenants (id)
)""")

    op.execute("""CREATE FUNCTION protect_history() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION 'History is append only';
    END;
    $$""")
    for table in ("pricing_versions", "usage_records", "reconciliation_events"):
        op.execute(
            f"CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION protect_history()"
        )


def downgrade():
    raise RuntimeError("Ledger retention requires a separate archival migration")
