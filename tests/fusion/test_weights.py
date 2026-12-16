"""W0-W3 weight estimator tests (P2).

Covers: laplace/normalize math, W0 availability, W1 train-only + fallback, W2
120-day window + maturity + 11/12 boundary, W3 shrinkage formula + regime filter
+ 4/5 boundary + fallback chain, availability re-normalization, and no-lookahead.
"""
from __future__ import annotations

import pandas as pd
import pytest

from src.data.contracts import close_time_utc
from src.fusion.aligned_evaluation import build_aligned_evaluation
from src.fusion.weights import (
    MIN_GLOBAL_SAMPLES,
    MIN_REGIME_SAMPLES,
    apply_availability,
    estimate_weights,
    laplace_hit_rate,
    normalize_weights,
    shrink_estimate,
    w0_raw,
    w1_static,
    w2_global,
    w3_regime,
)


class _Fold:
    def __init__(self, dates, train=(0, 19), cal=(20, 24), test=(25, 34)):
        self.index = 0
        self.train_start = dates[train[0]]
        self.train_end = dates[train[1]]
        self.calibration_start = dates[cal[0]]
        self.calibration_end = dates[cal[1]]
        self.test_start = dates[test[0]]
        self.test_end = dates[test[1]]
        self.is_partial_test = False


def make_pairs(dates, tech_hits, fund_hits, step=5):
    rows = []
    for k, i in enumerate(range(0, len(dates), step)):
        if i + step >= len(dates):
            break
        rows.append(
            {
                "anchor_id": k,
                "anchor_date": dates[i],
                "outcome_available_at": close_time_utc(dates[i + step]),
                "benchmark_gross_return": 0.0,
                "credit_technical": 0.1 if tech_hits[k] else -0.1,
                "hit_technical": int(tech_hits[k]),
                "credit_fundamental": 0.1 if fund_hits[k] else -0.1,
                "hit_fundamental": int(fund_hits[k]),
            }
        )
    return pd.DataFrame(rows)


# ------------------------------------------------------------------- primitives

def test_laplace_hit_rate():
    assert laplace_hit_rate(0, 0) == pytest.approx(0.5)
    assert laplace_hit_rate(5, 10) == pytest.approx(6 / 12)
    assert laplace_hit_rate(10, 10) == pytest.approx(11 / 12)


def test_normalize_weights():
    assert normalize_weights({"technical": 2, "fundamental": 2}) == {
        "technical": 0.5,
        "fundamental": 0.5,
    }
    assert normalize_weights({"technical": 1, "fundamental": 3}) == {
        "technical": 0.25,
        "fundamental": 0.75,
    }
    assert normalize_weights({}) == {}


def test_w0_and_apply_availability():
    assert w0_raw() == {"technical": 0.5, "fundamental": 0.5}
    assert apply_availability(w0_raw(), {"technical"}) == {"technical": 1.0}
    assert apply_availability(w0_raw(), {"technical", "fundamental"}) == {
        "technical": 0.5,
        "fundamental": 0.5,
    }
    assert apply_availability(w0_raw(), set()) == {}


# ----------------------------------------------------------------------- W1

def test_w1_static_train_only_laplace(make_dates):
    dates = make_dates(40)
    fold = _Fold(dates, train=(0, 19))
    # anchors at 0,5,10,15 -> exits at 5,10,15,20; only those with exit <= dates[19] count
    rows = []
    for k, i in enumerate([0, 5, 10, 15]):
        rows.append(
            {
                "anchor_id": k,
                "anchor_date": dates[i],
                "outcome_available_at": close_time_utc(dates[i + 5]),
                "benchmark_gross_return": 0.0,
                "credit_technical": 0.1,
                "hit_technical": 1,
                "credit_fundamental": -0.1,
                "hit_fundamental": 0,
            }
        )
    pairs = pd.DataFrame(rows)
    w, n = w1_static(pairs, fold, min_samples=1)
    assert n == 3  # anchor at dates[15] exits dates[20] > train_end dates[19]
    p_tech = laplace_hit_rate(3, 3)
    p_fund = laplace_hit_rate(0, 3)
    assert w["technical"] == pytest.approx(p_tech / (p_tech + p_fund))
    assert w["fundamental"] == pytest.approx(p_fund / (p_tech + p_fund))


def test_w1_fallback_below_12(make_dates):
    dates = make_dates(40)
    fold = _Fold(dates, train=(0, 19))
    pairs = make_pairs(dates, [1] * 10, [0] * 10)
    w, n = w1_static(pairs, fold)
    assert w is None
    assert n < 12


# ----------------------------------------------------------------------- W2

def test_w2_global_window_and_maturity(make_dates):
    dates = make_dates(40)
    pairs = make_pairs(dates, [1] * 10, [0] * 10)
    # decision at a late anchor: only mature pairs inside the 120-day window count
    d = dates[30]
    w, n = w2_global(pairs, dates, d, min_samples=1)
    # mature anchors: exit <= dates[30] -> i=0,5,10,15,20,25 (anchor 6 exits dates[35])
    assert n == 6
    p_tech = laplace_hit_rate(6, 6)
    p_fund = laplace_hit_rate(0, 6)
    assert w["technical"] == pytest.approx(p_tech / (p_tech + p_fund))
    assert w["fundamental"] == pytest.approx(p_fund / (p_tech + p_fund))


def test_w2_global_boundary_11_12(make_dates):
    dates = make_dates(80)
    pairs = make_pairs(dates, [1] * 20, [0] * 20)
    # at anchor 11 (dates[55]): 11 mature pairs -> fallback (None)
    w11, n11 = w2_global(pairs, dates, dates[55])
    assert w11 is None and n11 == 11
    # at anchor 12 (dates[60]): 12 mature pairs -> valid weights
    w12, n12 = w2_global(pairs, dates, dates[60])
    assert w12 is not None and n12 == 12


# ----------------------------------------------------------------------- W3

def test_shrink_estimate_formula():
    hits_regime = {"technical": 4, "fundamental": 1}
    hits_global = {"technical": 20, "fundamental": 3}
    n_regime, n_global, lam = 5, 23, 20
    p_global = {e: laplace_hit_rate(hits_global[e], n_global) for e in ("technical", "fundamental")}
    p_regime = {e: laplace_hit_rate(hits_regime[e], n_regime) for e in ("technical", "fundamental")}
    p_hat = {
        e: (n_regime * p_regime[e] + lam * p_global[e]) / (n_regime + lam)
        for e in ("technical", "fundamental")
    }
    expected = normalize_weights(p_hat)
    got = shrink_estimate(hits_regime, n_regime, hits_global, n_global, lam)
    assert got["technical"] == pytest.approx(expected["technical"])
    assert got["fundamental"] == pytest.approx(expected["fundamental"])


def test_w3_fallback_regime_missing(make_dates):
    dates = make_dates(80)
    pairs = make_pairs(dates, [1] * 20, [0] * 20)
    w, n_global, n_regime, fb = w3_regime(
        pairs, dates, dates[60], ("technical", "fundamental"), {}, ""
    )
    assert fb == "w2"
    assert w is None and n_global == 12 and n_regime == 0


def test_w3_fallback_regime_samples_below_5(make_dates):
    dates = make_dates(80)
    pairs = make_pairs(dates, [1] * 20, [0] * 20)
    # only 4 anchors carry the current regime -> regime samples < 5
    regime_by_date = {}
    for k, i in enumerate(range(0, len(dates), 5)):
        regime_by_date[dates[i]] = "Bull" if k < 4 else "Neutral"
    w, n_global, n_regime, fb = w3_regime(
        pairs, dates, dates[60], ("technical", "fundamental"), regime_by_date, "Bull"
    )
    assert fb == "w2"
    assert n_regime < MIN_REGIME_SAMPLES


def test_w3_regime_filter_and_shrink(make_dates):
    dates = make_dates(80)
    pairs = make_pairs(dates, [1] * 20, [0] * 20)
    # all anchors are "Bull" -> regime window = mature pairs in the 504-day window
    regime_by_date = {dates[i]: "Bull" for i in range(0, len(dates), 5)}
    w, n_global, n_regime, fb = w3_regime(
        pairs, dates, dates[60], ("technical", "fundamental"), regime_by_date, "Bull"
    )
    assert fb == ""
    assert n_global == 12
    assert n_regime >= MIN_REGIME_SAMPLES
    assert abs(w["technical"] + w["fundamental"] - 1.0) < 1e-12


# ------------------------------------------------------------------- end-to-end

def test_estimate_weights_columns_and_fallback_chain(make_dates, make_flat_prices, make_states):
    dates = make_dates(60)
    folds = [_Fold(dates, train=(0, 24), cal=(25, 34), test=(35, 49))]
    # a real aligned evaluation with both experts available and selected
    prices = make_flat_prices(dates, ["A", "B", "C", "D"], {"A": 0.10})
    states = make_states(dates, ["A", "B", "C", "D"], tech_long=("A",), fund_long=("B",))
    evaluation = build_aligned_evaluation(dates, prices, states)
    regime_by_fold = {
        0: {dates[i]: "Bull" for i in range(0, len(dates), 5)}
    }
    out = estimate_weights(evaluation, dates, folds, regime_by_fold)
    assert set(out["method"]) == {"w0", "w1", "w2", "w3"}
    # every method row's weights are non-negative and sum to 1
    sums = out["w_technical"] + out["w_fundamental"]
    assert (sums >= -1e-12).all() and (abs(sums - 1.0) < 1e-9).all()
