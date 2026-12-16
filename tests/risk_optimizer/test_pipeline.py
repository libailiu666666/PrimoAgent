"""Risk-overlay dispatch tests (R0/R1/R2/R3/fixed-exposure)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from src.risk_optimizer.constants import (
    CASH_KEY,
    FIXED_EXPOSURE,
    R0,
    R1,
    R2,
    R3,
)
from src.risk_optimizer.pipeline import (
    FLAG_RISK_TARGET_NOT_REACHED,
    apply_risk_overlay,
    calibration_mean_exposure,
)


def _high_vol_returns(n=60):
    # ~30% annualized vol, so target 15% -> k < 1.
    return pd.Series([0.018898, -0.018898] * (n // 2))


def _k(returns, target=0.15):
    est = float(pd.Series(returns).std(ddof=1)) * math.sqrt(252)
    return min(1.0, target / est)


def test_r0_is_exact_passthrough():
    base = {"A": 0.5, "B": 0.5}
    d = apply_risk_overlay(base, mode=R0)
    assert d.final_weights == base
    assert d.final_stock_exposure == pytest.approx(1.0)
    assert d.estimated_vol is None
    assert d.turnover is None
    assert d.flags == []


def test_r1_vol_target_only():
    r = _high_vol_returns()
    d = apply_risk_overlay({"A": 1.0}, mode=R1, returns=r)
    assert d.vol_scale_k == pytest.approx(_k(r))
    assert d.vol_scale_k < 1.0
    assert d.final_weights["A"] == pytest.approx(_k(r))
    assert d.turnover is None


def test_r2_turnover_only_ignores_returns():
    d = apply_risk_overlay(
        {"B": 1.0}, mode=R2, returns=_high_vol_returns(),
        current_weights={"A": 1.0, CASH_KEY: 0.0},
    )
    # R2 does not apply vol scaling; only turnover control blends.
    assert d.estimated_vol is None
    assert d.turnover_controlled is True
    assert d.final_weights["A"] == pytest.approx(0.8)
    assert d.final_weights["B"] == pytest.approx(0.2)


def test_r3_vol_then_turnover():
    # High vol reduces exposure to k in B; turnover control then limits the
    # move from all-in-A, so the final exposure overshoots the risk target.
    r = _high_vol_returns()
    k = _k(r)
    d = apply_risk_overlay(
        {"B": 1.0}, mode=R3, returns=r,
        current_weights={"A": 1.0, CASH_KEY: 0.0},
    )
    assert d.vol_scale_k == pytest.approx(k)
    assert d.risk_adjusted_weights == {"B": k}
    assert d.turnover_controlled is True
    assert FLAG_RISK_TARGET_NOT_REACHED in d.flags
    # Final exposure differs from the risk target k (turnover limits the move).
    assert d.final_stock_exposure != pytest.approx(k)


def test_r3_no_conflict_when_turnover_not_binding():
    # Current is all cash (first build): no turnover limit, risk target reached.
    r = _high_vol_returns()
    k = _k(r)
    d = apply_risk_overlay(
        {"B": 1.0}, mode=R3, returns=r,
        current_weights={CASH_KEY: 1.0},
    )
    assert d.first_build is True
    assert FLAG_RISK_TARGET_NOT_REACHED not in d.flags
    assert d.final_stock_exposure == pytest.approx(k)


def test_fixed_exposure_scales_to_constant_budget():
    d = apply_risk_overlay(
        {"A": 0.5, "B": 0.5}, mode=FIXED_EXPOSURE, fixed_exposure=0.4
    )
    assert d.final_weights == {"A": 0.2, "B": 0.2}
    assert d.final_stock_exposure == pytest.approx(0.4)


def test_fixed_exposure_no_leverage_when_budget_exceeds_invested():
    # Budget 1.2 > invested 1.0 -> multiplier capped at 1, no leverage.
    d = apply_risk_overlay(
        {"A": 0.5, "B": 0.5}, mode=FIXED_EXPOSURE, fixed_exposure=1.2
    )
    assert d.final_stock_exposure == pytest.approx(1.0)
    assert d.final_weights == {"A": 0.5, "B": 0.5}


def test_fixed_exposure_requires_budget():
    with pytest.raises(ValueError):
        apply_risk_overlay({"A": 1.0}, mode=FIXED_EXPOSURE, fixed_exposure=None)


def test_calibration_mean_exposure():
    assert calibration_mean_exposure([0.6, 0.4, 0.5]) == pytest.approx(0.5)
    assert calibration_mean_exposure([0.7, None, 0.5]) == pytest.approx(0.6)
    with pytest.raises(ValueError):
        calibration_mean_exposure([])


def test_calibration_test_isolation():
    # The fixed budget is frozen from calibration exposures only; applying it
    # during test never reads test data (no returns/current required).
    budget = calibration_mean_exposure([0.55, 0.45])
    d = apply_risk_overlay({"A": 1.0}, mode=FIXED_EXPOSURE, fixed_exposure=budget)
    assert d.final_stock_exposure == pytest.approx(budget)


def test_all_modes_nonnegative_and_no_leverage():
    base = {"A": 0.6, "B": 0.4}
    for mode in (R0, R1, R2, R3):
        d = apply_risk_overlay(
            base, mode=mode, returns=_high_vol_returns(),
            current_weights={"A": 0.6, "B": 0.4, CASH_KEY: 0.0},
        )
        assert all(w >= 0.0 for w in d.final_weights.values())
        assert sum(d.final_weights.values()) <= 1.0 + 1e-12
    d = apply_risk_overlay(base, mode=FIXED_EXPOSURE, fixed_exposure=0.5)
    assert all(w >= 0.0 for w in d.final_weights.values())
    assert sum(d.final_weights.values()) <= 1.0 + 1e-12


def test_overlay_is_base_agnostic():
    # The same overlay logic applies to B1 (equal-weight) and W0 (fused) targets;
    # given identical inputs it produces identical outputs regardless of source.
    b1 = {"A": 1 / 3, "B": 1 / 3, "C": 1 / 3}
    w0 = {"A": 1 / 3, "B": 1 / 3, "C": 1 / 3}
    d1 = apply_risk_overlay(b1, mode=R1, returns=_high_vol_returns())
    d2 = apply_risk_overlay(w0, mode=R1, returns=_high_vol_returns())
    assert d1.final_weights == d2.final_weights


def test_determinism():
    r = _high_vol_returns()
    a = apply_risk_overlay(
        {"B": 1.0}, mode=R3, returns=r, current_weights={"A": 1.0, CASH_KEY: 0.0}
    )
    b = apply_risk_overlay(
        {"B": 1.0}, mode=R3, returns=r, current_weights={"A": 1.0, CASH_KEY: 0.0}
    )
    assert a.as_dict() == b.as_dict()


def test_unknown_mode_rejected():
    with pytest.raises(ValueError):
        apply_risk_overlay({"A": 1.0}, mode="r99")
