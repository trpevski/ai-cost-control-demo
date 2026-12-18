from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db import one, sessions
from app.domain import Problem
from app.models import Alert


def snapshot(b):
    exposure = b.spent + b.reserved
    return dict(
        b,
        exposure=exposure,
        remaining=max(Decimal(0), b.budget_limit - exposure),
        monetary_overage=max(Decimal(0), b.spent - b.budget_limit),
        exposure_overage=max(Decimal(0), exposure - b.budget_limit),
    )


def alerts(s: Session, b, denied=False, event=None, attempt=None, **details):
    exposure = b.spent + b.reserved

    def emit(kind, scope, data):
        row = s.execute(
            insert(Alert)
            .values(
                tenant_id=b.tenant_id,
                budget_id=b.id,
                type=kind,
                dedupe_key=f"{scope}:{kind}",
                exposure=exposure,
                details=data,
            )
            .on_conflict_do_nothing()
            .returning(Alert.id)
        ).scalar()
        if row:
            s.info.setdefault("alerts", []).append((kind, str(row)))

    if exposure * 10000 >= b.budget_limit * b.soft_limit_bps:
        emit("SOFT", b.id, {})
    if denied or exposure >= b.budget_limit:
        emit("HARD", b.id, {"reason": "insufficient" if denied else "reached"})
    if event:
        emit(event, attempt, dict(details, attempt_id=str(attempt)))


def budget(t: UUID, period: date, amount: Decimal, bps: int = 8000):
    with sessions.begin() as s:
        if not one(s, "select id from tenants where id=:t", t=t):
            raise Problem("NOT_FOUND", 404)
        b = one(
            s,
            """insert into tenant_budgets(tenant_id,billing_period,budget_limit,soft_limit_bps)
  values(:t,:period,:amount,:bps) on conflict(tenant_id,billing_period) do update
  set budget_limit=excluded.budget_limit,soft_limit_bps=excluded.soft_limit_bps,updated_at=now()
  where tenant_budgets.spent+tenant_budgets.reserved<=excluded.budget_limit returning *""",
            t=t,
            period=period,
            amount=amount,
            bps=bps,
        )
        if not b:
            raise Problem("BELOW_EXPOSURE")
        alerts(s, b)
        return snapshot(b)


def reserve(s, t, period, amount):
    # The predicate is rechecked after a competing writer releases the row.
    b = one(
        s,
        """update tenant_budgets set reserved=reserved+:amount,updated_at=now()
 where tenant_id=:t and billing_period=:period and :amount>0
 and spent+reserved+:amount<=budget_limit returning *""",
        amount=amount,
        t=t,
        period=period,
    )
    if b:
        alerts(s, b)
        return b.id, None
    b = one(
        s,
        "select * from tenant_budgets where tenant_id=:t and billing_period=:period for update",
        t=t,
        period=period,
    )
    if not b:
        return None, "BUDGET_UNAVAILABLE"
    alerts(s, b, denied=True)
    return None, "BUDGET_EXCEEDED"


def post(s, h, actual):
    b = one(
        s,
        """update tenant_budgets set spent=spent+:cost,reserved=reserved-:amount,updated_at=now()
 where id=:id and reserved>=:amount returning *""",
        id=h.budget_id,
        cost=actual,
        amount=h.estimated_cost,
    )
    if not b:
        raise Problem("INCONSISTENT_LEDGER")
    return b
