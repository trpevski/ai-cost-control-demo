from decimal import Decimal
from uuid import UUID

from app.domain import Outcome, Rates, RequestData, Tokens


class Mock:
    name = "mock"
    model = "demo"
    version = "synthetic-v1"

    def __init__(self, profile: str = "success"):
        if profile not in (
            "success",
            "discount",
            "overrun",
            "charged",
            "free",
            "timeout",
            "missing",
        ):
            raise ValueError("Invalid mock profile")
        self.profile = profile

    def estimate(self, r: RequestData, p: Rates) -> Decimal:
        return p.reserve(len(r.input.encode()), r.max_output_tokens)

    def generate(self, r: RequestData, attempt_id: UUID) -> Outcome:
        if self.profile in ("timeout", "missing"):
            return Outcome(status="UNKNOWN")
        if self.profile == "free":
            return Outcome(status="FAILED_NO_CHARGE")
        count = {"discount": 27, "overrun": 70}.get(self.profile, r.max_output_tokens)
        return Outcome(
            status="FAILED_SETTLED" if self.profile == "charged" else "SUCCEEDED",
            usage=Tokens(
                input_tokens=len(r.input.encode()),
                cached_input_tokens=0,
                output_tokens=count,
            ),
            output="Demo summary",
        )
