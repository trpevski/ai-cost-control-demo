import hmac
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy.dialects.postgresql import insert

from app.config import now, secret
from app.db import one, query, sessions
from app.domain import Outcome, Problem, Provider, Rates, RequestData
from app.models import Attempt, Hold, Operation
from app.services.accounting import reserve


def rates(row):
    return Rates.model_validate({k: row[k] for k in Rates.model_fields})


def admit(
    t: UUID,
    user: UUID,
    key: str,
    r: RequestData,
    p: Provider,
    when: datetime,
    rpm: int,
    request_id: UUID,
):
    fingerprint = hmac.digest(
        secret("HMAC_SECRET").encode(),
        user.bytes + r.model_dump_json().encode(),
        "sha256",
    ).hex()
    with sessions.begin() as s:
        if r.retry_of:
            parent = one(
                s,
                "select status from operations where id=:id and tenant_id=:t",
                id=r.retry_of,
                t=t,
            )
            if not parent:
                raise Problem("NOT_FOUND", 404)
            if parent.status not in ("FAILED_SETTLED", "FAILED_NO_CHARGE", "CANCELLED"):
                raise Problem("INVALID_TRANSITION")
        oid = s.execute(
            insert(Operation)
            .values(
                tenant_id=t,
                idempotency_key=key,
                request_fingerprint=fingerprint,
                status="ADMITTED",
                feature=r.feature,
                user_id=user,
                run_id=r.run_id,
                retry_of=r.retry_of,
                model=r.model,
                provider=p.name,
                request_id=request_id,
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "idempotency_key"])
            .returning(Operation.id)
        ).scalar()
        if not oid:
            old = one(
                s,
                "select id,request_fingerprint from operations where tenant_id=:t and idempotency_key=:key",
                t=t,
                key=key,
            )
            if not hmac.compare_digest(old.request_fingerprint, fingerprint):
                raise Problem("IDEMPOTENCY_CONFLICT")
            return old.id, True

        def reject(state, error):
            query(
                s,
                "update operations set status=:state,error=:error where id=:id",
                id=oid,
                state=state,
                error=error,
            )
            return oid, False

        price = one(
            s,
            "select * from pricing_versions where provider=:p and model=:m and version=:v and effective_at<=:at",
            p=p.name,
            m=r.model,
            v=p.version,
            at=when,
        )
        if not price or p.model != r.model:
            return reject("REJECTED_POLICY", "PRICING_UNAVAILABLE")
        try:
            amount = p.estimate(r, rates(price))
        except (ValueError, Problem):
            return reject("REJECTED_POLICY", "PRICING_UNAVAILABLE")
        slot = one(
            s,
            """insert into tenant_rate_windows(tenant_id,window_start,request_count) values(:t,:window,1)
  on conflict(tenant_id,window_start) do update set request_count=tenant_rate_windows.request_count+1
  where tenant_rate_windows.request_count<:rpm returning request_count""",
            t=t,
            window=when.replace(second=0, microsecond=0),
            rpm=rpm,
        )
        if not slot:
            return reject("REJECTED_RATE", "RATE_LIMITED")
        bid, error = reserve(s, t, when.date().replace(day=1), amount)
        if error:
            return reject("REJECTED_BUDGET", error)
        s.add(
            Hold(
                tenant_id=t,
                operation_id=oid,
                budget_id=bid,
                pricing_version_id=price.id,
                estimated_cost=amount,
            )
        )
        return oid, False


def claim(oid):
    with sessions.begin() as s:
        op = one(
            s,
            """select o.tenant_id from operations o join tenants t on t.id=o.tenant_id
  join reservations r on r.operation_id=o.id where o.id=:id and t.active and o.status='ADMITTED' and r.status='OPEN' for update of o""",
            id=oid,
        )
        if not op:
            return None
        query(s, "update operations set status='DISPATCHING' where id=:id", id=oid)
        return s.execute(
            insert(Attempt)
            .values(tenant_id=op.tenant_id, operation_id=oid)
            .returning(Attempt.id)
        ).scalar_one()


def metadata(oid, t):
    with sessions() as s:
        row = one(
            s,
            """select o.id as operation_id,o.request_id,o.status,o.error,o.retry_of,o.run_id,o.model,o.provider,
  r.estimated_cost,r.actual_cost,r.pricing_version_id,a.id as attempt_id,u.input_tokens,u.cached_input_tokens,u.output_tokens
  from operations o left join reservations r on r.operation_id=o.id left join provider_attempts a on a.operation_id=o.id
  left join usage_records u on u.attempt_id=a.id where o.id=:id and o.tenant_id=:t""",
            id=oid,
            t=t,
        )
        if not row:
            raise Problem("NOT_FOUND", 404)
        return dict(row)


def generate(
    t: UUID,
    key: str,
    r: RequestData,
    p: Provider,
    clock=now,
    rpm: int = 60,
    request_id: UUID | None = None,
    user: UUID | None = None,
):
    from app.services.settlement import finish

    oid, replayed = admit(t, user or t, key, r, p, clock(), rpm, request_id or uuid4())
    output = None
    if not replayed and (aid := claim(oid)):
        # Both transactions have committed. A lost result must leave funds held.
        try:
            out = p.generate(r, aid)
        except Exception:
            out = Outcome(status="UNKNOWN")
        finish(oid, aid, out)
        if out.status == "SUCCEEDED":
            output = out.output
    result = dict(metadata(oid, t), replayed=replayed)
    if output is not None:
        result["output"] = output
    return result
