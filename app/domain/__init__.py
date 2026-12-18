from decimal import ROUND_CEILING, Decimal, localcontext
from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

LIVE = "gpt-5.4-mini-2026-03-17"


class Problem(Exception):
    def __init__(self, code: str, status: int = 409):
        self.code = code
        self.status = status


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RequestData(Schema):
    feature: Literal["summary"]
    model: Literal["demo", "gpt-5.4-mini-2026-03-17"]
    input: str = Field(min_length=1, max_length=4096)
    max_output_tokens: int = Field(strict=True, ge=1, le=4096)
    run_id: UUID | None = None
    retry_of: UUID | None = None

    @model_validator(mode="after")
    def bounds(self):
        if (
            (self.model == LIVE and self.max_output_tokens < 16)
            or not self.input.strip()
            or len(self.input.encode()) > 4096
        ):
            raise ValueError()
        return self


class Tokens(Schema):
    input_tokens: int = Field(strict=True, ge=0, le=10000000)
    cached_input_tokens: int = Field(strict=True, ge=0)
    output_tokens: int = Field(strict=True, ge=0, le=10000000)

    @model_validator(mode="after")
    def subset(self):
        if self.cached_input_tokens > self.input_tokens:
            raise ValueError()
        return self


class Rates(Schema):
    input_rate: Decimal = Field(strict=True, ge=0, le=1000000, decimal_places=9)
    cached_rate: Decimal = Field(strict=True, ge=0, le=1000000, decimal_places=9)
    output_rate: Decimal = Field(strict=True, ge=0, le=1000000, decimal_places=9)

    def cost(self, t: Tokens) -> Decimal:
        with localcontext() as ctx:
            ctx.prec = 40
            total = (
                (t.input_tokens - t.cached_input_tokens) * self.input_rate
                + t.cached_input_tokens * self.cached_rate
                + t.output_tokens * self.output_rate
            )
            return (total / 1000000).quantize(
                Decimal("0.000000001"), rounding=ROUND_CEILING
            )

    def reserve(self, n: int, out: int) -> Decimal:
        cost = self.cost(
            Tokens(
                input_tokens=n,
                cached_input_tokens=n if self.cached_rate > self.input_rate else 0,
                output_tokens=out,
            )
        )
        if cost <= 0:
            raise Problem("PRICING_UNAVAILABLE", 503)
        return cost


class Outcome(Schema):
    status: Literal["SUCCEEDED", "FAILED_SETTLED", "FAILED_NO_CHARGE", "UNKNOWN"]
    usage: Tokens | None = None
    output: str | None = None
    provider_request_id: str | None = None
    provider_response_id: str | None = None

    @model_validator(mode="after")
    def valid(self):
        if (self.usage is not None) != (self.status in ("SUCCEEDED", "FAILED_SETTLED")):
            raise ValueError()
        return self


class Provider(Protocol):
    name: str
    model: str
    version: str

    def estimate(self, r: RequestData, p: Rates) -> Decimal: ...
    def generate(self, r: RequestData, attempt_id: UUID) -> Outcome: ...
