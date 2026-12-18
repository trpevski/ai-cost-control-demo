import os
from datetime import UTC, datetime
from uuid import UUID

TENANT = UUID(int=1)


def now() -> datetime:
    return datetime.now(UTC)


def secret(name: str) -> str:
    value = os.environ.get(name, "")
    if len(value) < 32 or not value.isascii():
        raise RuntimeError(f"Configure {name}")
    return value
