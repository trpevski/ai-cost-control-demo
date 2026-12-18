from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import UTC, datetime
from threading import Barrier, Event, Lock
from uuid import uuid4

from app.cli import request, seed
from app.db import one, sessions
from app.providers.mock import Mock
from app.services.generation import generate
from examples.unsafe import unsafe


def clock():
    return datetime(2026, 1, 1, tzinfo=UTC)


class Spy(Mock):
    def __init__(self, profile="success"):
        super().__init__(profile)
        self.calls = 0
        self.lock = Lock()
        self.started = Event()
        self.release = Event()
        self.release.set()

    def generate(self, r, attempt_id):
        with self.lock:
            self.calls += 1
        self.started.set()
        if not self.release.wait(20):
            raise TimeoutError()
        return super().generate(r, attempt_id)


def ledger(t):
    with sessions() as s:
        b = one(
            s,
            """select b.*,
  (select coalesce(sum(cost),0) from usage_records where budget_id=b.id) as charges,
  (select coalesce(sum(estimated_cost),0) from reservations where budget_id=b.id and status='OPEN') as holds,
  (select count(*) from reservations where budget_id=b.id) as reservations,
  (select count(*) from usage_records where budget_id=b.id) as entries,
  (select count(*) from operations where tenant_id=b.tenant_id) as operations
  from tenant_budgets b where tenant_id=:t and billing_period=:period""",
            t=t,
            period=clock().date(),
        )
        assert b.spent == b.charges and b.reserved == b.holds
        return b


def race(n=2, duplicate=False):
    t = seed(uuid4(), clock)
    p = Spy()
    p.release.clear()
    barrier = Barrier(n, timeout=15)

    def job(i):
        barrier.wait()
        return generate(
            t, "same" if duplicate else str(i), request(10 if n == 20 else 40), p, clock
        )

    with ThreadPoolExecutor(n) as pool:
        futures = [pool.submit(job, i) for i in range(n)]
        try:
            assert p.started.wait(15)
            if n == 2:
                assert wait(futures, timeout=15, return_when=FIRST_COMPLETED).done
            before = ledger(t)
            if n == 2:
                assert (before.spent, before.reserved) == (94, 4)
        finally:
            p.release.set()
        rows = [f.result(timeout=25) for f in futures]
    after = ledger(t)
    expected = 6 if n == 20 else 1
    accepted = sum(r["status"] == "SUCCEEDED" and not r["replayed"] for r in rows)
    denied = sum(r["status"] == "REJECTED_BUDGET" for r in rows)
    assert (
        accepted == expected == p.calls == after.entries - 1 == after.reservations - 1
    )
    assert denied == (0 if duplicate else n - expected)
    assert after.operations == 1 + (1 if duplicate else n)
    assert after.spent == (100 if n == 20 else 98) and after.reserved == 0
    return t, dict(
        accepted=accepted,
        denied=denied,
        calls=p.calls,
        held=before.reserved,
        spent=after.spent,
        reserved=after.reserved,
    )


if __name__ == "__main__":
    accepted, spent = unsafe()
    print(f"Unsafe accepted={accepted} spent={spent}")
    assert (accepted, spent) == (2, 102)
    print(
        "Atomic",
        " ".join(
            f"{k}={v:.2f}" if k in ("held", "spent", "reserved") else f"{k}={v}"
            for k, v in race()[1].items()
        ),
    )
