from sqlalchemy import (
    UUID,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


def uid():
    return Column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))


def timestamp():
    return Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


def field(t=Text, **kw):
    return Column(t, nullable=False, **kw)


def money():
    return field(Numeric(24, 9), server_default="0")


def link(column, table):
    return ForeignKeyConstraint(
        ["tenant_id", column], [table + ".tenant_id", table + ".id"]
    )


def scoped():
    return UniqueConstraint("tenant_id", "id")


class Tenant(Base):
    __tablename__ = "tenants"
    id = uid()
    name = field()
    active = field(Boolean, server_default="true")
    created_at = timestamp()


class Owned:
    tenant_id = Column(UUID, ForeignKey("tenants.id"), nullable=False)


class Budget(Owned, Base):
    __tablename__ = "tenant_budgets"
    id = uid()
    billing_period = field(Date)
    currency = field(server_default="USD")
    budget_limit = money()
    spent = money()
    reserved = money()
    soft_limit_bps = field(Integer, server_default="8000")
    updated_at = timestamp()
    __table_args__ = (
        scoped(),
        UniqueConstraint("tenant_id", "billing_period"),
        CheckConstraint(
            "currency='USD' and extract(day from billing_period)=1 and budget_limit between 0 and 1000000000 and spent>=0 and reserved>=0 and soft_limit_bps between 1 and 9999"
        ),
    )


class Price(Base):
    __tablename__ = "pricing_versions"
    id = uid()
    provider = field()
    model = field()
    version = field()
    input_rate = money()
    cached_rate = money()
    output_rate = money()
    effective_at = timestamp()
    source_url = field()
    created_at = timestamp()
    __table_args__ = (
        UniqueConstraint("provider", "model", "version"),
        CheckConstraint("input_rate>=0 and cached_rate>=0 and output_rate>=0"),
    )


class Operation(Owned, Base):
    __tablename__ = "operations"
    id = uid()
    idempotency_key = field()
    request_fingerprint = field()
    status = field()
    error = Column(Text)
    feature = field()
    user_id = field(UUID)
    run_id = Column(UUID)
    retry_of = Column(UUID)
    model = field()
    provider = field()
    request_id = field(UUID)
    created_at = timestamp()
    __table_args__ = (
        scoped(),
        link("retry_of", "operations"),
        UniqueConstraint("tenant_id", "idempotency_key"),
        Index("work_age", "status", "created_at"),
    )


class Hold(Owned, Base):
    __tablename__ = "reservations"
    id = uid()
    operation_id = field(UUID, unique=True)
    budget_id = field(UUID, index=True)
    pricing_version_id = Column(UUID, ForeignKey("pricing_versions.id"), nullable=False)
    estimated_cost = money()
    actual_cost = Column(Numeric(24, 9))
    status = field(server_default="OPEN")
    created_at = timestamp()
    updated_at = timestamp()
    __table_args__ = (
        scoped(),
        link("operation_id", "operations"),
        link("budget_id", "tenant_budgets"),
        CheckConstraint("estimated_cost>0 and (actual_cost is null or actual_cost>=0)"),
    )


class Attempt(Owned, Base):
    __tablename__ = "provider_attempts"
    id = uid()
    operation_id = field(UUID, unique=True)
    status = field(server_default="CLAIMED")
    provider_request_id = Column(Text)
    provider_response_id = Column(Text)
    error = Column(Text)
    created_at = timestamp()
    updated_at = timestamp()
    __table_args__ = (scoped(), link("operation_id", "operations"))


class Usage(Owned, Base):
    __tablename__ = "usage_records"
    id = uid()
    attempt_id = field(UUID, unique=True)
    reservation_id = field(UUID, unique=True)
    budget_id = field(UUID, index=True)
    provider = field()
    model = field()
    pricing_version_id = Column(UUID, ForeignKey("pricing_versions.id"), nullable=False)
    input_tokens = field(Integer)
    cached_input_tokens = field(Integer)
    output_tokens = field(Integer)
    usage_details = field(JSONB)
    cost = money()
    currency = field(server_default="USD")
    recorded_at = timestamp()
    __table_args__ = (
        link("attempt_id", "provider_attempts"),
        link("reservation_id", "reservations"),
        link("budget_id", "tenant_budgets"),
        CheckConstraint(
            "cost>=0 and cached_input_tokens between 0 and input_tokens and output_tokens>=0 and currency='USD'"
        ),
        Index("usage_time", "tenant_id", "recorded_at"),
    )


class Window(Base):
    __tablename__ = "tenant_rate_windows"
    tenant_id = Column(UUID, ForeignKey("tenants.id"), primary_key=True)
    window_start = Column(DateTime(timezone=True), primary_key=True)
    request_count = field(Integer)
    __table_args__ = (CheckConstraint("request_count>=0"),)


class Alert(Owned, Base):
    __tablename__ = "alert_events"
    id = uid()
    budget_id = field(UUID)
    type = field()
    dedupe_key = field(unique=True)
    exposure = money()
    details = field(JSONB)
    created_at = timestamp()
    __table_args__ = (link("budget_id", "tenant_budgets"),)


class Audit(Owned, Base):
    __tablename__ = "reconciliation_events"
    id = uid()
    attempt_id = Column(UUID)
    reservation_id = field(UUID, unique=True)
    actor = field()
    evidence = field()
    decision = field()
    resolution_key = field(UUID, unique=True)
    created_at = timestamp()
    __table_args__ = (
        link("attempt_id", "provider_attempts"),
        link("reservation_id", "reservations"),
    )
