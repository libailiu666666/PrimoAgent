"""R2 turnover-control tests (P5A)."""
from __future__ import annotations

import pytest

from src.risk_optimizer.constants import CASH_KEY, TURNOVER_BUDGET
from src.risk_optimizer.turnover import (
    apply_turnover_control,
    blend,
    one_sided_turnover,
    turnover_eta,
)


def test_one_sided_turnover_full_rebuild_is_one():
    # Cash -> fully invested is a one-sided turnover of 1.0.
    t = one_sided_turnover({"A": 1.0, CASH_KEY: 0.0}, {"A": 0.0, CASH_KEY: 1.0})
    assert t == pytest.approx(1.0)


def test_one_sided_turnover_identical_is_zero():
    t = one_sided_turnover({"A": 0.5, CASH_KEY: 0.5}, {"A": 0.5, CASH_KEY: 0.5})
    assert t == pytest.approx(0.0)


def test_one_sided_turnover_half_swap():
    # Move 0.5 from A to B: L1 = 1.0, one-sided = 0.5.
    t = one_sided_turnover({"B": 0.5, CASH_KEY: 0.5}, {"A": 0.5, CASH_KEY: 0.5})
    assert t == pytest.approx(0.5)


def test_one_sided_turnover_includes_cash():
    # Rebalance from 60% stocks to 40% stocks: L1 = 0.4 (stocks + cash), one-sided 0.2.
    t = one_sided_turnover(
        {"A": 0.4, CASH_KEY: 0.6}, {"A": 0.6, CASH_KEY: 0.4}
    )
    assert t == pytest.approx(0.2)


def test_turnover_eta_budget_binding():
    assert turnover_eta(1.0, 0.20) == pytest.approx(0.20)
    assert turnover_eta(0.10, 0.20) == pytest.approx(1.0)
    assert turnover_eta(0.0, 0.20) == pytest.approx(1.0)


def test_blend_convex_combination():
    out = blend({"A": 1.0, CASH_KEY: 0.0}, {"B": 1.0, CASH_KEY: 0.0}, 0.2)
    assert out["A"] == pytest.approx(0.8)
    assert out["B"] == pytest.approx(0.2)
    assert sum(out.values()) == pytest.approx(1.0)


def test_apply_turnover_control_first_build_jumps_to_target():
    # First build (all cash) is exempt from the budget: goes straight to target.
    tr = apply_turnover_control(
        {"A": 1.0, CASH_KEY: 0.0}, {"A": 0.0, CASH_KEY: 1.0}
    )
    assert tr.first_build is True
    assert tr.controlled is False
    assert tr.eta == 1.0
    assert tr.final_weights == {"A": 1.0}
    assert tr.stock_exposure == pytest.approx(1.0)


def test_apply_turnover_control_budget_binding_blends():
    # Full rebuild (turnover 1.0) with a non-first-build current -> eta = 0.20.
    tr = apply_turnover_control(
        {"B": 1.0, CASH_KEY: 0.0}, {"A": 1.0, CASH_KEY: 0.0}
    )
    assert tr.first_build is False
    assert tr.controlled is True
    assert tr.eta == pytest.approx(TURNOVER_BUDGET)
    assert tr.final_weights["A"] == pytest.approx(0.8)
    assert tr.final_weights["B"] == pytest.approx(0.2)


def test_apply_turnover_control_within_budget_no_change():
    # Small change (turnover 0.1 < 0.20) -> target accepted unchanged.
    tr = apply_turnover_control(
        {"A": 0.6, CASH_KEY: 0.4}, {"A": 0.5, CASH_KEY: 0.5}
    )
    assert tr.controlled is False
    assert tr.final_weights == {"A": 0.6}


def test_turnover_control_keeps_nonnegative_and_bounded():
    tr = apply_turnover_control(
        {"B": 1.0, CASH_KEY: 0.0}, {"A": 1.0, CASH_KEY: 0.0}
    )
    assert all(w >= 0.0 for w in tr.final_weights.values())
    assert sum(tr.final_weights.values()) <= 1.0 + 1e-12
