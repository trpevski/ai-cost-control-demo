from decimal import Decimal
from uuid import UUID

from app.db import one, query, sessions
from app.domain import Outcome, Problem
from app.models import Audit, Usage
from app.services.accounting import alerts, post
from app.services.generation import rates


def finish(
    oid: UUID,
    aid: UUID | None,
    out: Outcome | None,
    resolution: UUID | None = None,
    evidence: str | None = None,
):
    # Cancellation, normal responses and manual resolution all lock in this order.
    with sessions.begin() as s:
        op = one(s, "select * from operations where id=:id for update", id=oid)
        if not op:
            raise Problem("NOT_FOUND", 404)
        h = one(
            s, "select * from reservations where operation_id=:id for update", id=oid
        )
        a = one(
            s,
            "select *,created_at<=now()-interval '5 minutes' as stale from provider_attempts where operation_id=:id for update",
            id=oid,
        )
        state = out.status if out else "CANCELLED"
        if not h or (a.id if a else None) != aid:
            raise Problem("INVALID_TRANSITION")
        if h.status != "OPEN":
            audit = one(
                s,
                "select * from reconciliation_events where reservation_id=:id",
                id=h.id,
            )
            if resolution and (
                not audit
                or audit.resolution_key != resolution
                or audit.evidence != evidence
            ):
                raise Problem("INVALID_TRANSITION")
            if op.status != state:
                raise Problem("INVALID_TRANSITION")
            if out and out.usage:
                usage = one(
                    s,
                    "select usage_details from usage_records where attempt_id=:id",
                    id=aid,
                )
                if usage.usage_details != out.usage.model_dump():
                    raise Problem("CONFLICTING_USAGE")
            return state
        if resolution:
            valid = (
                op.status == "ADMITTED"
                if out is None
                else (
                    op.status == "UNKNOWN"
                    or (op.status == "DISPATCHING" and a and a.stale)
                )
            )
            if not evidence or not valid or state == "UNKNOWN":
                raise Problem("INVALID_TRANSITION")
            s.add(
                Audit(
                    tenant_id=op.tenant_id,
                    reservation_id=h.id,
                    attempt_id=aid,
                    actor="admin",
                    decision=state,
                    evidence=evidence,
                    resolution_key=resolution,
                )
            )
        elif op.status != "DISPATCHING" or not a or out is None:
            raise Problem("INVALID_TRANSITION")
        query(
            s, "update operations set status=:state where id=:id", id=oid, state=state
        )
        if out:
            query(
                s,
                """update provider_attempts set status=:state,updated_at=now(),error=:err,
   provider_request_id=coalesce(:req,provider_request_id),provider_response_id=coalesce(:resp,provider_response_id) where id=:id""",
                id=aid,
                state="COMPLETED"
                if out.usage
                else ("UNKNOWN" if state == "UNKNOWN" else "KNOWN_NO_CHARGE"),
                err=None if state == "SUCCEEDED" else state,
                req=out.provider_request_id,
                resp=out.provider_response_id,
            )
        if state == "UNKNOWN":
            b = one(
                s,
                "select * from tenant_budgets where id=:id for update",
                id=h.budget_id,
            )
            alerts(s, b, event="UNKNOWN", attempt=aid)
            return state
        tokens = out.usage if out else None
        price = one(
            s,
            "select * from pricing_versions where id=:id and provider=:p and model=:m",
            id=h.pricing_version_id,
            p=op.provider,
            m=op.model,
        )
        if not price:
            raise Problem("PRICE_MISMATCH")
        actual = rates(price).cost(tokens) if tokens else Decimal(0)
        b = post(s, h, actual)
        query(
            s,
            "update reservations set status=:state,actual_cost=:cost,updated_at=now() where id=:id",
            id=h.id,
            state="SETTLED" if tokens else "RELEASED",
            cost=actual,
        )
        if tokens:
            s.add(
                Usage(
                    tenant_id=op.tenant_id,
                    attempt_id=aid,
                    reservation_id=h.id,
                    budget_id=b.id,
                    pricing_version_id=price.id,
                    provider=op.provider,
                    model=op.model,
                    **tokens.model_dump(),
                    usage_details=tokens.model_dump(),
                    cost=actual,
                )
            )
        alerts(
            s,
            b,
            event="OVERRUN" if actual > h.estimated_cost else None,
            attempt=aid,
            reserve=str(h.estimated_cost),
            actual=str(actual),
            difference=str(actual - h.estimated_cost),
        )
        return state
