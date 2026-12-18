from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from app.db import query, sessions


def unsafe():
    # A unique disposable relation keeps this experiment away from the ledger.
    table = "race_" + uuid4().hex
    barrier = Barrier(2, timeout=10)
    with sessions.begin() as s:
        query(s, f"create table {table}(spent numeric,cap numeric)")
        query(s, f"insert into {table} values (94,100)")

    def job(_):
        with sessions.begin() as s:
            allowed = query(s, f"select spent+4<=cap from {table}").scalar_one()
            barrier.wait()
            if allowed:
                query(s, f"update {table} set spent=spent+4")
            return allowed

    try:
        with ThreadPoolExecutor(2) as pool:
            accepted = sum(pool.map(job, range(2)))
        with sessions() as s:
            return accepted, query(s, f"select spent from {table}").scalar_one()
    finally:
        with sessions.begin() as s:
            query(s, f"drop table {table}")
