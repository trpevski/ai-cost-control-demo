import logging
import os
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

engine = create_engine(
    os.environ["DATABASE_URL"],
    hide_parameters=True,
    isolation_level="READ COMMITTED",
    pool_size=24,
    connect_args={
        "connect_timeout": 5,
        "options": "-c timezone=UTC -c statement_timeout=15000",
    },
)
sessions = sessionmaker(engine)


def query(s: Session, sql: str, **values: Any):
    return s.execute(text(sql), values)


def one(s: Session, sql: str, **values: Any):
    return query(s, sql, **values).mappings().one_or_none()


@event.listens_for(Session, "after_commit")
def committed(s):
    for kind, identifier in s.info.pop("alerts", []):
        logging.getLogger("uvicorn.error").info(
            '{"alert":"%s","id":"%s"}', kind, identifier
        )
