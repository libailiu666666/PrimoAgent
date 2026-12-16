"""Weight-vector helper tests (P5A)."""
from __future__ import annotations

import pytest

from src.risk_optimizer.constants import CASH_KEY
from src.risk_optimizer.weights import (
    stock_only,
    stock_sum,
    validate_long_only,
    with_cash,
)


def test_with_cash_adds_explicit_cash():
    out = with_cash({"A": 0.5, "B": 0.3})
    assert out[CASH_KEY] == pytest.approx(0.2)
    assert abs(sum(out.values()) - 1.0) < 1e-12


def test_with_cash_full_investment_has_zero_cash():
    out = with_cash({"A": 0.4, "B": 0.6})
    assert out[CASH_KEY] == pytest.approx(0.0)


def test_with_cash_rejects_overweight():
    with pytest.raises(ValueError):
        with_cash({"A": 0.6, "B": 0.6})


def test_stock_only_strips_cash():
    out = stock_only({"A": 0.5, "B": 0.2, CASH_KEY: 0.3})
    assert out == {"A": 0.5, "B": 0.2}


def test_stock_sum_ignores_cash():
    assert stock_sum({"A": 0.4, "B": 0.2, CASH_KEY: 0.4}) == pytest.approx(0.6)


def test_validate_long_only_ok():
    validate_long_only({"A": 0.5, "B": 0.3, CASH_KEY: 0.2})


def test_validate_rejects_negative():
    with pytest.raises(ValueError):
        validate_long_only({"A": 1.1, CASH_KEY: -0.1})


def test_validate_rejects_nonunit_sum():
    with pytest.raises(ValueError):
        validate_long_only({"A": 0.9, CASH_KEY: 0.2})


def test_validate_rejects_nan():
    with pytest.raises(ValueError):
        validate_long_only({"A": float("nan"), CASH_KEY: 1.0})
