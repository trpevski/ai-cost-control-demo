from decimal import Decimal as D
from uuid import uuid4

import pytest

from app.domain import Problem, Rates, RequestData, Tokens
from app.providers.mock import Mock


def test_c20():
    r = Rates(input_rate=D(2), cached_rate=D("0.5"), output_rate=D("0.0001"))

    def t(**extra):
        return Tokens(input_tokens=10, cached_input_tokens=3, output_tokens=1, **extra)

    assert r.cost(t()) == D("0.000015501")
    assert r.cost(Tokens(input_tokens=0, cached_input_tokens=0, output_tokens=0)) == 0
    with pytest.raises(ValueError):
        t(audio=1)
    for bad in (11, 1.5, -1, True):
        with pytest.raises(ValueError):
            Tokens(input_tokens=10, cached_input_tokens=bad, output_tokens=1)
    for bad in (1.0, D("NaN"), D(-1), D("Infinity")):
        with pytest.raises(ValueError):
            Rates(input_rate=bad, cached_rate=D(0), output_rate=D(0))
    with pytest.raises(Problem):
        Rates(input_rate=D(0), cached_rate=D(0), output_rate=D(0)).reserve(1, 1)


@pytest.mark.parametrize(
    "profile,status",
    [
        ("success", "SUCCEEDED"),
        ("charged", "FAILED_SETTLED"),
        ("free", "FAILED_NO_CHARGE"),
        ("missing", "UNKNOWN"),
        ("timeout", "UNKNOWN"),
    ],
)
def test_mock(profile, status):
    r = RequestData(
        feature="summary", model="demo", input="example", max_output_tokens=40
    )
    assert Mock(profile).generate(r, uuid4()).status == status
