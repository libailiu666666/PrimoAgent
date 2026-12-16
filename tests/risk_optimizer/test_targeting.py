"""R1 volatility-targeting tests (P5A)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from src.risk_optimizer.constants import (
    FALLBACK_INSUFFICIENT,
    FALLBACK_INVALID,
    MIN_VOL_RETURNS,
)
from src.risk_optimizer.targeting import (
    apply_volatility_target,
    estimate_volatility,
    scale_stock_weights,
    vol_target_scale,
)


def _returns(n=60, seed=0, sigma=0.01):
    return pd.Series(np.random.default_rng(seed).normal(0.0, sigma, n))


def test_estimate_volatility_matches_sample_std_times_sqrt252():
    r = _returns(60)
    vol, n, reason = estimate_volatility(r)
    assert reason == ""
    assert n == 60
    assert vol == pytest.approx(float(r.std(ddof=1)) * math.sqrt(252))


def test_estimate_volatility_insufficient_history():
    r = _returns(MIN_VOL_RETURNS - 1)
    vol, n, reason = estimate_volatility(r)
    assert vol is None
    assert n == MIN_VOL_RETURNS - 1
    assert reason == FALLBACK_INSUFFICIENT


def test_estimate_volatility_empty_is_insufficient_not_zero():
    vol, n, reason = estimate_volatility(pd.Series(dtype=float))
    assert vol is None
    assert reason == FALLBACK_INSUFFICIENT


def test_estimate_volatility_nan_series_insufficient():
    vol, n, reason = estimate_volatility(pd.Series([float("nan")] * 60))
    assert vol is None
    assert n == 0
    assert reason == FALLBACK_INSUFFICIENT


def test_estimate_volatility_zero_variance_invalid():
    # A genuinely zero-variance history gives no usable vol estimate.
    vol, n, reason = estimate_volatility(pd.Series([0.0] * 60))
    assert vol is None
    assert reason == FALLBACK_INVALID


def test_vol_target_scale_caps_at_one_no_leverage():
    assert vol_target_scale(0.30, 0.15) == pytest.approx(0.5)
    assert vol_target_scale(0.10, 0.15) == pytest.approx(1.0)
    assert vol_target_scale(0.15, 0.15) == pytest.approx(1.0)
    # Invalid/zero estimate never scales up.
    assert vol_target_scale(None, 0.15) == 1.0
    assert vol_target_scale(0.0, 0.15) == 1.0
    assert vol_target_scale(float("nan"), 0.15) == 1.0


def test_scale_stock_weights_multiplies_and_cash_absorbs():
    out = scale_stock_weights({"A": 0.5, "B": 0.5}, 0.6)
    assert out == {"A": 0.3, "B": 0.3}
    assert sum(out.values()) == pytest.approx(0.6)


def test_apply_volatility_target_delevers_on_high_vol():
    # High vol (0.30 annualized) -> k = 0.5 -> exposure halves.
    r = pd.Series([0.30 / math.sqrt(252)] * 60)  # constant nonzero -> std ~ 0
    # Instead build a synthetic series with known std.
    r = pd.Series([0.018898, -0.018898] * 30)  # ~30% ann vol
    est = estimate_volatility(r)[0]
    vt = apply_volatility_target({"A": 1.0}, r, target_vol=0.15)
    assert vt.k == pytest.approx(min(1.0, 0.15 / est))
    assert vt.risk_adjusted_weights["A"] == pytest.approx(vt.k)
    assert vt.stock_exposure == pytest.approx(vt.k)


def test_apply_volatility_target_fallback_keeps_original():
    vt = apply_volatility_target({"A": 0.5, "B": 0.5}, pd.Series(dtype=float))
    assert vt.reason == FALLBACK_INSUFFICIENT
    assert vt.k == 1.0
    assert vt.estimated_vol is None
    assert vt.risk_adjusted_weights == {"A": 0.5, "B": 0.5}
    assert vt.stock_exposure == pytest.approx(1.0)


def test_apply_volatility_target_never_adds_leverage():
    # Low-vol history -> k capped at 1, exposure unchanged.
    r = pd.Series(np.random.default_rng(1).normal(0.0, 0.002, 60))  # tiny vol
    vt = apply_volatility_target({"A": 0.7, "B": 0.3}, r, target_vol=0.15)
    assert vt.k == 1.0
    assert vt.stock_exposure == pytest.approx(1.0)
