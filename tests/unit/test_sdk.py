import json
from uuid import uuid4

import httpx
import pytest

from app.domain import LIVE, RequestData
from app.providers.openai import Responses, configured


@pytest.mark.parametrize("mode", ["ok", "timeout", "bad", "write", "tier", "missing"])
def test_sdk(mode):
    calls = []

    def respond(req):
        calls.append(json.loads(req.content))
        if mode == "timeout":
            raise httpx.ReadTimeout("lost")
        if mode == "bad":
            return httpx.Response(500, json={})
        u = dict(
            input_tokens=10,
            input_tokens_details=dict(
                cached_tokens=2, cache_write_tokens=int(mode == "write")
            ),
            output_tokens=8,
            output_tokens_details=dict(reasoning_tokens=3),
            total_tokens=18,
        )
        return httpx.Response(
            200,
            json=dict(
                id="resp_demo",
                object="response",
                status="completed",
                model=LIVE,
                output=[],
                service_tier="flex" if mode == "tier" else "default",
                usage=None if mode == "missing" else u,
            ),
        )

    p = Responses("test", uuid4().hex, httpx.MockTransport(respond))
    r = RequestData(feature="summary", model=LIVE, input="demo", max_output_tokens=32)
    result = p.generate(r, uuid4())
    assert result.status == ("SUCCEEDED" if mode == "ok" else "UNKNOWN")
    assert (
        len(calls) == 1
        and calls[0]["max_output_tokens"] == 32
        and calls[0]["store"] is False
    )
    assert p.client.max_retries == 0 and p.client.timeout == 20


def test_config(monkeypatch):
    monkeypatch.setenv("PRICE_VERSION", "test")
    monkeypatch.delenv("PRICE_VERIFIED", raising=False)
    with pytest.raises(RuntimeError):
        configured()
