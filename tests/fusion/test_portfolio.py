"""Target-portfolio fusion tests (P2).

Covers: linear combination x = w_tech*x_tech + w_fund*x_fund, explicit cash
component, unavailable-expert re-normalization, single-expert weight=1,
both-unavailable -> 100% cash, non-negative weights summing to 1, and
determinism.
"""
from __future__ import annotations

import math

from src.fusion.portfolio import fused_target_weights


def _approx(d, places=12):
    return {k: round(v, places) for k, v in d.items()}


def test_linear_combination_and_cash():
    # 60/40 split; tech holds A,B equal-weight, fund holds B only.
    w = {"technical": 0.6, "fundamental": 0.4}
    targets = {
        "technical": {"A": 0.5, "B": 0.5},
        "fundamental": {"B": 1.0},
    }
    out = fused_target_weights(w, targets)
    assert _approx(out) == {
        "A": 0.3,          # 0.6 * 0.5
        "B": 0.7,          # 0.6 * 0.5 + 0.4 * 1.0
        "CASH": 0.0,       # tech fully invested, fund fully invested
    }


def test_cash_component_accumulates():
    # fund is all-cash (empty target dict) -> its weight flows to CASH.
    w = {"technical": 0.5, "fundamental": 0.5}
    targets = {"technical": {"A": 1.0}, "fundamental": {}}
    out = fused_target_weights(w, targets)
    assert _approx(out) == {"A": 0.5, "CASH": 0.5}


def test_single_expert_weight_one():
    out = fused_target_weights(
        {"technical": 1.0},
        {"technical": {"A": 0.5, "B": 0.5}},
    )
    assert _approx(out) == {"A": 0.5, "B": 0.5, "CASH": 0.0}


def test_both_unavailable_full_cash():
    out = fused_target_weights({}, {})
    assert out == {"CASH": 1.0}


def test_unavailable_expert_renormalization_upstream():
    # fusion assumes caller already re-normalized available experts to sum 1;
    # here the single available expert carries weight 1.0.
    out = fused_target_weights(
        {"fundamental": 1.0},
        {"fundamental": {"C": 0.5, "D": 0.5}},
    )
    assert _approx(out) == {"C": 0.5, "D": 0.5, "CASH": 0.0}


def test_weights_non_negative_and_sum_to_one():
    w = {"technical": 0.7, "fundamental": 0.3}
    targets = {
        "technical": {"A": 0.25, "B": 0.25, "C": 0.5},
        "fundamental": {"C": 1.0},
    }
    out = fused_target_weights(w, targets)
    assert all(v >= 0.0 for v in out.values())
    assert abs(sum(out.values()) - 1.0) < 1e-12
    assert all(math.isfinite(v) for v in out.values())


def test_partial_cash_from_partial_investment():
    # tech only 50% invested -> the remaining 50% of its weight goes to cash.
    w = {"technical": 1.0}
    targets = {"technical": {"A": 0.5}}
    out = fused_target_weights(w, targets)
    assert _approx(out) == {"A": 0.5, "CASH": 0.5}


def test_deterministic():
    a = fused_target_weights(
        {"technical": 0.6, "fundamental": 0.4},
        {"technical": {"A": 0.5, "B": 0.5}, "fundamental": {"B": 1.0}},
    )
    b = fused_target_weights(
        {"technical": 0.6, "fundamental": 0.4},
        {"technical": {"A": 0.5, "B": 0.5}, "fundamental": {"B": 1.0}},
    )
    assert a == b
