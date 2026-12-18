import argparse
from datetime import UTC, datetime
from uuid import UUID

from app.config import TENANT, now
from app.db import one, query, sessions
from app.domain import RequestData
from app.providers.mock import Mock
from app.services.generation import generate


def seed(t: UUID = TENANT, clock=now, opening: int = 94):
    period = clock().date().replace(day=1)
    with sessions.begin() as s:
        query(
            s,
            "insert into tenants(id,name) values(:t,'Demo') on conflict do nothing",
            t=t,
        )
        query(
            s,
            """insert into pricing_versions(provider,model,version,output_rate,effective_at,source_url)
  values('mock','demo','synthetic-v1',100000,:start,'local:synthetic') on conflict do nothing""",
            start=datetime(2000, 1, 1, tzinfo=UTC),
        )
        query(
            s,
            "insert into tenant_budgets(tenant_id,billing_period,budget_limit) values(:t,:period,100) on conflict do nothing",
            t=t,
            period=period,
        )
    if opening:
        row = generate(
            t, "opening-" + str(period), request(opening * 10), Mock(), clock
        )
        if row["status"] != "SUCCEEDED":
            raise RuntimeError("Opening entry unavailable")
    return t


def request(cap: int = 40):
    return RequestData(
        feature="summary", model="demo", input="demo", max_output_tokens=cap
    )


def reset():
    from app.db import engine

    if engine.url.database != "ledger_test" or engine.url.username != "tester":
        raise RuntimeError("Dedicated test database required")
    with sessions.begin() as s:
        if not one(
            s,
            "select 1 where current_database()='ledger_test' and current_user='tester'",
        ):
            raise RuntimeError()
        query(
            s,
            "truncate reconciliation_events,alert_events,tenant_rate_windows,usage_records,provider_attempts,reservations,operations,tenant_budgets,pricing_versions,tenants",
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["seed-demo", "reset-test"])
    if parser.parse_args().action == "seed-demo":
        print(seed())
    else:
        reset()
