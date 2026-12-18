from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import Field

from app.auth import admin, tenant
from app.config import now
from app.db import one, query, sessions
from app.domain import Outcome, Problem, RequestData, Schema, Tokens
from app.models import Tenant
from app.services.accounting import budget, snapshot
from app.services.generation import generate, metadata
from app.services.settlement import finish

routes = APIRouter(prefix="/v1")
management = APIRouter(prefix="/v1/admin", dependencies=[Depends(admin)])
Period = Annotated[str, Field(pattern=r"^[1-9][0-9]{3}-(0[1-9]|1[0-2])$")]
Limit = Annotated[int, Query(ge=1, le=100)]
Cursor = Annotated[int, Query(ge=0, le=100000)]


def month(period):
    return date.fromisoformat(period + "-01") if period else now().date().replace(day=1)


class NewTenant(Schema):
    name: str = Field(pattern="^[a-zA-Z0-9_-]{1,64}$")


class LimitData(Schema):
    budget_limit: str = Field(pattern=r"^(0|[1-9][0-9]{0,9})(\.[0-9]{1,9})?$")
    currency: Literal["USD"] = "USD"
    soft_limit_bps: int = Field(default=8000, strict=True, ge=1, le=9999)


class Evidence(Schema):
    resolution_key: UUID
    evidence: UUID


class Resolution(Evidence):
    attempt_id: UUID
    decision: Literal["SUCCEEDED", "FAILED_SETTLED", "FAILED_NO_CHARGE"]
    usage: Tokens | None = None


@management.post("/tenants")
def create(data: NewTenant):
    t = uuid4()
    with sessions.begin() as s:
        s.add(Tenant(id=t, name=data.name))
    return {"id": t}


@management.put("/tenants/{tenant_id}/budgets/{period}")
def provision(tenant_id: UUID, period: Period, data: LimitData):
    amount = Decimal(data.budget_limit)
    if amount > 1000000000:
        raise Problem("INVALID_LIMIT", 422)
    return budget(tenant_id, month(period), amount, data.soft_limit_bps)


@routes.get("/budget")
def balance(period: Period | None = None, t=Depends(tenant)):
    with sessions() as s:
        b = one(
            s,
            """select b.*,(select count(*) from reservations r join provider_attempts a using(operation_id)
  where r.budget_id=b.id and a.status='UNKNOWN') as unknown_attempts
  from tenant_budgets b where tenant_id=:t and billing_period=:p""",
            t=t,
            p=month(period),
        )
        if not b:
            raise Problem("NOT_FOUND", 404)
        return snapshot(b)


@routes.get("/usage")
def usage(
    period: Period | None = None,
    feature: str | None = None,
    model: str | None = None,
    group: Literal["day", "provider", "model", "feature"] | None = None,
    limit: Limit = 50,
    cursor: Cursor = 0,
    t=Depends(tenant),
):
    fields = "u.*,o.feature,o.run_id,o.retry_of,o.id as operation_id"
    ordering = "order by u.recorded_at desc,u.id"
    if group:
        expr = {
            "day": "u.recorded_at::date",
            "feature": "o.feature",
            "provider": "u.provider",
            "model": "u.model",
        }[group]
        fields = f"{expr} as category,sum(u.cost) as cost,count(*) as calls"
        ordering = "group by 1 order by 1"
    with sessions() as s:
        return (
            query(
                s,
                f"""select {fields} from usage_records u join reservations r on r.id=u.reservation_id
  join operations o on o.id=r.operation_id join tenant_budgets b on b.id=u.budget_id
  where u.tenant_id=:t and b.billing_period=:p and o.feature=coalesce(:feature,o.feature)
  and u.model=coalesce(:model,u.model) {ordering} limit :lim offset :off""",
                t=t,
                p=month(period),
                feature=feature,
                model=model,
                lim=limit,
                off=cursor,
            )
            .mappings()
            .all()
        )


@routes.get("/alerts")
def events(
    period: Period | None = None,
    limit: Limit = 50,
    cursor: Cursor = 0,
    t=Depends(tenant),
):
    with sessions() as s:
        return (
            query(
                s,
                """select a.* from alert_events a join tenant_budgets b on b.id=a.budget_id
  where a.tenant_id=:t and b.billing_period=:p order by a.created_at desc,a.id limit :lim offset :off""",
                t=t,
                p=month(period),
                lim=limit,
                off=cursor,
            )
            .mappings()
            .all()
        )


@routes.get("/operations/{id}")
def operation(id: UUID, t=Depends(tenant)):
    return metadata(id, t)


@routes.post(
    "/generate",
    responses={
        202: {"description": "Pending or unknown"},
        409: {"description": "Rejected or cancelled"},
        429: {"description": "Rate limited"},
        502: {"description": "FAILED_SETTLED or FAILED_NO_CHARGE"},
        503: {"description": "Unavailable"},
    },
)
def run(
    data: RequestData,
    request: Request,
    response: Response,
    key: Annotated[UUID, Header(alias="Idempotency-Key")],
    t=Depends(tenant),
):
    if key.version != 4:
        raise Problem("INVALID_KEY", 422)
    row = generate(
        t,
        str(key),
        data,
        request.app.state.provider,
        rpm=request.app.state.rpm,
        request_id=request.state.id,
    )
    error = row["error"]
    if row["status"] in ("ADMITTED", "DISPATCHING", "UNKNOWN"):
        response.status_code = 202
    if error or row["status"] in ("FAILED_SETTLED", "FAILED_NO_CHARGE", "CANCELLED"):
        code = error or row["status"]
        response.status_code = {
            "RATE_LIMITED": 429,
            "PRICING_UNAVAILABLE": 503,
            "BUDGET_UNAVAILABLE": 503,
            "FAILED_SETTLED": 502,
            "FAILED_NO_CHARGE": 502,
        }.get(code, 409)
        if code == "RATE_LIMITED":
            response.headers["Retry-After"] = str(60 - now().second)
        row.update(code=code, message=code.replace("_", " ").lower())
    return row


@management.get("/reconciliation")
def pending(
    state: Literal["UNKNOWN", "ADMITTED", "DISPATCHING"] | None = None,
    limit: Limit = 50,
    cursor: Cursor = 0,
):
    with sessions() as s:
        return (
            query(
                s,
                """select o.id,o.tenant_id,o.status,a.id as attempt_id,o.created_at,r.estimated_cost,a.provider_request_id
  from operations o join reservations r on r.operation_id=o.id left join provider_attempts a on a.operation_id=o.id
  where r.status='OPEN' and o.status=coalesce(:state,o.status)
  and (o.status='UNKNOWN' or coalesce(a.created_at,o.created_at)<=now()-interval '5 minutes')
  order by o.created_at,o.id limit :lim offset :off""",
                state=state,
                lim=limit,
                off=cursor,
            )
            .mappings()
            .all()
        )


@management.post("/operations/{id}/cancel")
def cancel(id: UUID, data: Evidence):
    return {"status": finish(id, None, None, data.resolution_key, str(data.evidence))}


@management.post("/operations/{id}/resolve")
def resolve(id: UUID, data: Resolution):
    try:
        out = Outcome(status=data.decision, usage=data.usage)
    except ValueError:
        raise Problem("INVALID_USAGE", 422) from None
    return {
        "status": finish(
            id, data.attempt_id, out, data.resolution_key, str(data.evidence)
        )
    }
