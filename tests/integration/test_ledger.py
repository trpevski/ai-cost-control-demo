import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import event
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.cli import request, seed
from app.config import now
from app.db import engine, one, query, sessions
from app.domain import Outcome, Problem
from app.main import app
from app.services.accounting import budget
from app.services.generation import admit, claim, generate, metadata
from app.services.settlement import finish
from examples.naive_vs_atomic import Spy, clock, ledger, race
from examples.unsafe import unsafe


@pytest.fixture(autouse=True)
def isolated():
    assert engine.url.database == "ledger_test" and engine.url.username == "tester"


def account(opening=94):
    return seed(uuid4(), clock, opening)


def call(t, p=None, key=None, r=None, **kw):
    return generate(t, key or uuid4().hex, r or request(), p or Spy(), clock, **kw)


def count(t, table, where="true"):
    with sessions() as s:
        return query(
            s, f"select count(*) from {table} where tenant_id=:t and {where}", t=t
        ).scalar_one()


def pending(t):
    oid, _ = admit(t, t, uuid4().hex, request(), Spy(), clock(), 60, uuid4())
    return oid, claim(oid)


def parallel(*jobs):
    barrier = Barrier(len(jobs), timeout=10)

    def run(fn):
        barrier.wait()
        try:
            return fn()
        except Problem as exc:
            return exc.code

    with ThreadPoolExecutor(len(jobs)) as pool:
        return list(pool.map(run, jobs))


def test_c01():
    assert unsafe() == (2, 102)


def test_c02():
    race()


def test_c03():
    race(20)


def test_c04():
    t, _ = race(8, True)
    with pytest.raises(Problem) as e:
        call(t, key="same", r=request(41))
    assert e.value.code == "IDEMPOTENCY_CONFLICT"
    assert call(t, key="same")["replayed"]
    assert ledger(t).entries == 2


@pytest.mark.stress
@pytest.mark.parametrize("iteration", range(20))
def test_stress(iteration):
    test_c02()
    test_c03()
    test_c04()


def test_c05():
    a, b = account(), account()
    x, y = [call(t, key="shared") for t in (a, b)]
    assert (
        x["operation_id"] != y["operation_id"]
        and ledger(a).spent == ledger(b).spent == 98
    )
    with pytest.raises(Problem):
        metadata(x["operation_id"], b)


def test_c06():
    t = account()
    p = Spy("discount")
    row = call(t, p)
    assert row["estimated_cost"] - row["actual_cost"] == Decimal("1.30")
    finish(
        row["operation_id"],
        row["attempt_id"],
        Spy("discount").generate(request(), uuid4()),
    )
    assert (
        ledger(t).spent == Decimal("96.70") and ledger(t).reserved == 0 and p.calls == 1
    )


def test_c07():
    t = account()
    call(t, Spy("overrun"))
    b = ledger(t)
    assert b.spent == 101 and b.reserved == 0 and b.spent - b.budget_limit == 1
    assert call(t)["error"] == "BUDGET_EXCEEDED"
    assert count(t, "alert_events", "type in ('OVERRUN','HARD')") == 2


def test_c08():
    t = account(0)
    call(t, Spy("overrun"))
    assert count(t, "alert_events", "type='OVERRUN'") == 1 and ledger(t).spent == 7
    assert call(t)["status"] == "SUCCEEDED"


def test_c09():
    t = account()
    assert call(t, Spy("free"))["status"] == "FAILED_NO_CHARGE"
    assert ledger(t).entries == 1 and ledger(t).reserved == 0
    assert call(t, Spy("charged"))["status"] == "FAILED_SETTLED"
    assert ledger(t).spent == 98 and ledger(t).entries == 2


@pytest.mark.parametrize("profile", ["timeout", "missing", "stale"])
def test_c10(profile):
    t = account()
    if profile == "stale":
        oid, aid = pending(t)
        with sessions.begin() as s:
            query(
                s,
                "update provider_attempts set created_at=now()-interval '6 minutes' where id=:id",
                id=aid,
            )
    else:
        p = Spy(profile)
        row = call(t, p, "same")
        oid, aid = row["operation_id"], row["attempt_id"]
        assert call(t, p, "same")["status"] == "UNKNOWN" and p.calls == 1
        assert count(t, "alert_events", "type='UNKNOWN'") == 1
    assert ledger(t).reserved == 4
    args = (oid, aid, Spy().generate(request(), aid), uuid4(), str(uuid4()))
    finish(*args)
    finish(*args)
    assert ledger(t).spent == 98 and count(t, "reconciliation_events") == 1


def test_c11():
    t = account()
    oid, aid = pending(t)
    with sessions.begin() as s:
        query(
            s,
            "update provider_attempts set created_at=now()-interval '6 minutes' where id=:id",
            id=aid,
        )
    success = Spy().generate(request(), aid)
    free = Outcome(status="FAILED_NO_CHARGE")
    rows = parallel(
        lambda: finish(oid, aid, success),
        lambda: finish(oid, aid, free, uuid4(), "ticket"),
        lambda: finish(oid, None, None, uuid4(), "ticket"),
    )
    assert rows.count("INVALID_TRANSITION") == 2
    assert ledger(t).reserved == 0 and ledger(t).spent in (94, 98)
    with pytest.raises(Problem):
        finish(oid, aid, Spy("discount").generate(request(), aid))


def test_c12():
    t = account(0)
    budget(t, clock().date(), Decimal(4))

    def fail(conn, cursor, statement, *args):
        if statement.startswith(
            ("INSERT INTO reservations", "INSERT INTO usage_records")
        ):
            raise RuntimeError("rollback")

    p = Spy()
    event.listen(engine, "before_cursor_execute", fail)
    try:
        with pytest.raises(RuntimeError):
            call(t, p)
        assert (
            ledger(t).reserved == 0
            and count(t, "alert_events") == count(t, "tenant_rate_windows") == 0
        )
    finally:
        event.remove(engine, "before_cursor_execute", fail)
    oid, aid = pending(t)
    out = p.generate(request(), aid)
    event.listen(engine, "before_cursor_execute", fail)
    try:
        with pytest.raises(RuntimeError):
            finish(oid, aid, out)
    finally:
        event.remove(engine, "before_cursor_execute", fail)
    assert ledger(t).reserved == 4 and ledger(t).entries == 0
    finish(oid, aid, out)
    assert ledger(t).spent == 4 and p.calls == 1


def test_c13():
    t = account(0)
    budget(t, clock().date(), Decimal(8))
    parallel(lambda: call(t, Spy("overrun")), lambda: call(t, Spy("overrun")))
    assert (
        count(t, "alert_events", "type='SOFT'")
        == count(t, "alert_events", "type='HARD'")
        == 1
    )
    assert count(t, "alert_events", "type='OVERRUN'") == ledger(t).entries
    assert ledger(t).spent >= 7


def test_c14():
    t = account(0)
    rows = parallel(*(lambda: call(t, rpm=2) for _ in range(5)))
    assert sum(x["error"] == "RATE_LIMITED" for x in rows) == 3
    other = account(0)
    assert not call(other, key="once", rpm=1)["error"]
    assert call(other, key="once", rpm=1)["replayed"]
    assert (
        generate(
            t, "next", request(), Spy(), lambda: clock() + timedelta(minutes=1), rpm=2
        )["status"]
        == "SUCCEEDED"
    )
    with sessions() as s:
        assert (
            query(
                s,
                "select sum(request_count) from tenant_rate_windows where tenant_id=:t",
                t=t,
            ).scalar_one()
            == 3
        )


def test_c15():
    t = account()
    oid, aid = pending(t)
    with sessions.begin() as s:
        query(
            s,
            "insert into pricing_versions(provider,model,version,output_rate,source_url) values('mock','demo',:v,500000,'local')",
            v=str(uuid4()),
        )
    finish(oid, aid, Spy().generate(request(), aid))
    assert ledger(t).spent == 98
    p = Spy()
    p.version = "missing"
    assert call(t, p)["error"] == "PRICING_UNAVAILABLE" and p.calls == 0


def test_c16():
    t = account()
    oid, aid = pending(t)

    def later():
        return clock().replace(month=2)

    assert (
        generate(t, "missing", request(), Spy(), later)["error"] == "BUDGET_UNAVAILABLE"
    )
    budget(t, later().date(), Decimal(5))
    finish(oid, aid, Spy().generate(request(), aid))
    assert ledger(t).spent == 98
    with sessions() as s:
        assert (
            one(
                s,
                "select spent from tenant_budgets where tenant_id=:t and billing_period=:p",
                t=t,
                p=later().date(),
            ).spent
            == 0
        )


@pytest.fixture
async def client():
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as session:
        yield session


@pytest.mark.anyio
async def test_c17(monkeypatch, client):
    local = seed(uuid4(), now, 0)
    token = uuid4().hex
    monkeypatch.setenv("EXTRA_TENANTS", f"{local}={token}")
    t = account()
    foreign = call(t)["operation_id"]
    auth = {
        "Authorization": "Bearer " + token,
        "Idempotency-Key": str(uuid4()),
    }
    admin = {"Authorization": "Bearer " + os.environ["ADMIN_TOKEN"]}
    url = "/v1/generate"
    body = request().model_dump(mode="json")
    assert (await client.get("/v1/budget")).status_code == 401
    assert (
        await client.get("/v1/admin/reconciliation", headers=auth)
    ).status_code == 403
    assert (
        await client.post(
            url, headers=admin | {"Idempotency-Key": str(uuid4())}, json=body
        )
    ).status_code == 403
    assert (
        await client.get(f"/v1/operations/{foreign}", headers=auth)
    ).status_code == 404
    assert (
        await client.post(url, headers=auth, json=body | {"retry_of": str(foreign)})
    ).status_code == 404
    for invalid in (
        {"tenant_id": str(t)},
        {"input": "a" * 5000},
        {"max_output_tokens": 0},
        {"model": "wrong"},
    ):
        assert (
            await client.post(url, headers=auth, json=body | invalid)
        ).status_code == 422
    for path in ("usage", "alerts"):
        resp = await client.get("/v1/" + path + "?period=2026-01", headers=auth)
        assert resp.status_code == 200 and str(t) not in resp.text
    monkeypatch.setattr(app.state, "rpm", 1)

    result = await client.post(url, headers=auth, json=body)
    assert result.status_code == 200 and isinstance(result.json()["actual_cost"], str)
    replay = await client.post(url, headers=auth, json=body)
    assert replay.json()["replayed"] and "output" not in replay.json()
    assert (
        await client.post(url, headers=auth, json=body | {"input": "different"})
    ).status_code == 409
    denied = await client.post(
        url, headers=auth | {"Idempotency-Key": str(uuid4())}, json=body
    )
    assert denied.status_code == 429 and "Retry-After" in denied.headers


def test_c18():
    t = account(0)
    parent = call(t, Spy("charged"))["operation_id"]
    retry = call(t, r=request().model_copy(update={"retry_of": parent}))
    assert retry["retry_of"] == parent and ledger(t).entries == 2
    unknown = call(t, Spy("timeout"))["operation_id"]
    with pytest.raises(Problem):
        call(t, r=request().model_copy(update={"retry_of": unknown}))


def test_c19():
    t = account()
    result, changed = parallel(
        lambda: call(t), lambda: budget(t, clock().date(), Decimal(95))
    )
    b = ledger(t)
    assert b.spent + b.reserved <= b.budget_limit
    assert (result["status"] == "SUCCEEDED") == (changed == "BELOW_EXPOSURE")


def test_database_boundaries():
    t = account()
    foreign = ledger(account()).id
    with pytest.raises(IntegrityError), sessions.begin() as s:
        query(
            s,
            "update reservations set budget_id=:other where tenant_id=:t",
            other=foreign,
            t=t,
        )
    with pytest.raises(DBAPIError), sessions.begin() as s:
        query(s, "update usage_records set cost=0 where tenant_id=:t", t=t)
    assert ledger(t).spent == 94


@pytest.mark.anyio
async def test_admin(client):
    headers = {"Authorization": "Bearer " + os.environ["ADMIN_TOKEN"]}
    base = "/v1/admin"
    create = await client.post(
        base + "/tenants", headers=headers, json={"name": "sample"}
    )
    tid = create.json()["id"]
    updated = await client.put(
        f"{base}/tenants/{tid}/budgets/2026-01",
        headers=headers,
        json={"budget_limit": "8.50"},
    )
    assert Decimal(updated.json()["remaining"]) == Decimal("8.50")
    t = account(0)
    oid, _ = admit(t, t, uuid4().hex, request(), Spy(), clock(), 60, uuid4())
    evidence = {"evidence": str(uuid4()), "resolution_key": str(uuid4())}
    cancelled = await client.post(
        f"{base}/operations/{oid}/cancel", headers=headers, json=evidence
    )
    assert (
        cancelled.json()["status"] == "CANCELLED"
        and claim(oid) is None
        and ledger(t).reserved == 0
    )
    row = call(t, Spy("missing"))
    oid = row["operation_id"]
    url = f"{base}/operations/{oid}/resolve"
    payload = {
        "decision": "FAILED_NO_CHARGE",
        "attempt_id": str(row["attempt_id"]),
        "resolution_key": str(uuid4()),
        "evidence": str(uuid4()),
    }
    for _ in range(2):
        resolved = await client.post(url, headers=headers, json=payload)
        assert resolved.json()["status"] == "FAILED_NO_CHARGE"
    assert ledger(t).reserved == 0 and count(t, "reconciliation_events") == 2
