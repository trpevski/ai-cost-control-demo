import os
from decimal import Decimal
from uuid import UUID

import httpx
from openai import OpenAI

from app.config import secret
from app.db import one, sessions
from app.domain import LIVE, Outcome, Rates, RequestData, Tokens
from app.services.generation import rates

SOURCE = "https://developers.openai.com/api/docs/pricing"


class Responses:
    name = "openai"
    model = LIVE

    def __init__(
        self, version: str, key: str, transport: httpx.BaseTransport | None = None
    ):
        self.version = version
        self.client = OpenAI(
            api_key=key,
            base_url="https://api.openai.com/v1",
            max_retries=0,
            timeout=20,
            http_client=httpx.Client(
                transport=transport, follow_redirects=False, trust_env=False
            ),
        )

    def estimate(self, r: RequestData, p: Rates) -> Decimal:
        if min(p.input_rate, p.output_rate, p.cached_rate) <= 0 or r.model != LIVE:
            raise ValueError()
        # Byte-level BPE cannot require more ordinary text tokens than UTF-8 bytes.
        return p.reserve(len(r.input.encode()) + 256, r.max_output_tokens)

    def generate(self, r: RequestData, attempt_id: UUID) -> Outcome:
        if r.model != LIVE:
            raise ValueError()
        unknown = Outcome(status="UNKNOWN")
        try:
            response = self.client.responses.create(
                model=LIVE,
                input=r.input,
                max_output_tokens=r.max_output_tokens,
                store=False,
                stream=False,
                service_tier="default",
                extra_headers={"X-Client-Request-Id": str(attempt_id)},
            )
            u = response.usage
            if (
                response.model != LIVE
                or response.service_tier != "default"
                or not u
                or response.status not in ("completed", "incomplete", "failed")
            ):
                return unknown
            if (
                u.model_extra
                or u.input_tokens_details.model_extra
                or u.output_tokens_details.model_extra
                or u.input_tokens_details.cache_write_tokens != 0
            ):
                return unknown
            if (
                u.total_tokens != u.input_tokens + u.output_tokens
                or not 0 <= u.output_tokens_details.reasoning_tokens <= u.output_tokens
            ):
                return unknown
            tokens = Tokens(
                input_tokens=u.input_tokens,
                cached_input_tokens=u.input_tokens_details.cached_tokens,
                output_tokens=u.output_tokens,
            )
            return Outcome(
                status="SUCCEEDED"
                if response.status == "completed"
                else "FAILED_SETTLED",
                usage=tokens,
                output=response.output_text,
                provider_request_id=response._request_id,
                provider_response_id=response.id,
            )
        except Exception:
            return unknown


def configured():
    version = os.environ["PRICE_VERSION"]
    if (
        not version.strip()
        or os.getenv("PRICE_VERIFIED") != "1"
        or os.getenv("OPENAI_MODEL") != LIVE
    ):
        raise RuntimeError("Verify model and pricing")
    with sessions() as s:
        row = one(
            s,
            """select * from pricing_versions where provider='openai' and model=:model and version=:v
  and source_url=:src and effective_at<=now()""",
            model=LIVE,
            v=version,
            src=SOURCE,
        )
        if not row or min(rates(row).model_dump().values()) <= 0:
            raise RuntimeError("Missing pricing")
    return Responses(version, secret("OPENAI_API_KEY"))
