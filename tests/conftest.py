import os
from secrets import token_hex

import pytest

os.environ.setdefault(
    "DATABASE_URL", "postgresql+psycopg://tester@localhost/ledger_test"
)
os.environ["ENABLE_OPENAI"] = "0"
os.environ["MOCK_PROFILE"] = "success"
for key in ("ADMIN_TOKEN", "TENANT_TOKEN", "HMAC_SECRET"):
    os.environ[key] = token_hex(32)


@pytest.fixture
def anyio_backend():
    return "asyncio"
