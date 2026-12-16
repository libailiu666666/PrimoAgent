"""W0-W3 portfolio-level expert weight estimators (P2).

All weights are portfolio-level expert weights (two scalars), never per-stock.
Every method consumes the same *mature paired evaluation* history so the two
experts are compared over identical dates. Laplace-smoothed hit rates are
normalized into weights; W3 shrinks a regime-conditional estimate toward the
120-trading-day global estimate (lambda = 20).
"""
from __future__ import annotations

from typing import Mapping, Sequence

import pandas as pd

from ..data.contracts import close_time_utc
from .aligned_evaluation import (
    ANCHOR_STEP,
    EXPERTS,
    HORIZON_TRADING_DAYS,
    anchor_indices,
    build_pairs,
)

W0 = "w0"
W1 = "w1"
W2 = "w2"
W3 = "w3"
WEIGHT_METHODS = (W0, W1, W2, W3)

MIN_GLOBAL_SAMPLES = 12
MIN_REGIME_SAMPLES = 5
W1_MIN_TRAIN_SAMPLES = 12
GLOBAL_WINDOW_DAYS = 120
REGIME_WINDOW_DAYS = 504
LAMBDA = 20

WEIGHT_COLUMNS = [
    "fold_id",
    "anchor_id",
    "anchor_date",
    "split",
    "method",
    "regime",
    "w_technical",
    "w_fundamental",
    "n_global",
    "n_regime",
    "fallback_to",
    "fallback_reason",
]


def laplace_hit_rate(hits, n):
    """Posterior mean of the hit rate under a Beta(1,1) prior."""
    return (hits + 1.0) / (n + 2.0)


def normalize_weights(raw):
    total = sum(raw.values())
    if total <= 0.0:
        return {k: 0.0 for k in raw}
    return {k: v / total for k, v in raw.items()}


def w0_raw(experts=EXPERTS):
    return {e: 1.0 / len(experts) for e in experts}


def apply_availability(raw, available):
    """Zero out unavailable experts and re-normalize the survivors."""
    active = {e: raw.get(e, 0.0) for e in available}
    return normalize_weights(active)


def _window_set(dates, idx_of, anchor_date, window_days):
    idx = idx_of[pd.Timestamp(anchor_date).normalize()]
    start = max(0, idx - (window_days - 1))
    return set(dates[start : idx + 1])


def _mature(pairs, feature_as_of):
    return pairs[pairs["outcome_available_at"] <= feature_as_of]


def w1_static(pairs, fold, experts=EXPERTS, min_samples=W1_MIN_TRAIN_SAMPLES):
    """Static weight from the fold's train window (matured before train_end)."""
    train_start = pd.Timestamp(fold.train_start).normalize()
    train_end = pd.Timestamp(fold.train_end).normalize()
    train = pairs[
        (pairs["anchor_date"] >= train_start) & (pairs["anchor_date"] <= train_end)
    ]
    train = train[train["outcome_available_at"] <= close_time_utc(train_end)]
    n = int(len(train))
    if n < min_samples:
        return None, n
    hits = {e: int(train[f"hit_{e}"].sum()) for e in experts}
    p = {e: laplace_hit_rate(hits[e], n) for e in experts}
    return normalize_weights(p), n


def w2_global(pairs, dates, anchor_date, experts=EXPERTS, min_samples=MIN_GLOBAL_SAMPLES):
    """Dynamic weight from the trailing 120-trading-day mature paired history."""
    idx_of = {d: i for i, d in enumerate(dates)}
    a = pd.Timestamp(anchor_date).normalize()
    window = _window_set(dates, idx_of, a, GLOBAL_WINDOW_DAYS)
    g = _mature(pairs, close_time_utc(a))
    g = g[g["anchor_date"].isin(window)]
    n = int(len(g))
    if n < min_samples:
        return None, n
    hits = {e: int(g[f"hit_{e}"].sum()) for e in experts}
    p = {e: laplace_hit_rate(hits[e], n) for e in experts}
    return normalize_weights(p), n


def shrink_estimate(hits_regime, n_regime, hits_global, n_global, lambda_=LAMBDA, experts=EXPERTS):
    """W3 shrinkage: p_hat = (n_regime*p_regime + lambda*p_global)/(n_regime+lambda)."""
    p_global = {e: laplace_hit_rate(hits_global[e], n_global) for e in experts}
    p_regime = {e: laplace_hit_rate(hits_regime[e], n_regime) for e in experts}
    p_hat = {
        e: (n_regime * p_regime[e] + lambda_ * p_global[e]) / (n_regime + lambda_)
        for e in experts
    }
    return normalize_weights(p_hat)


def w3_regime(
    pairs,
    dates,
    anchor_date,
    experts,
    regime_by_date,
    current_regime,
    min_global=MIN_GLOBAL_SAMPLES,
    min_regime=MIN_REGIME_SAMPLES,
    lambda_=LAMBDA,
):
    """Regime-conditional estimate shrunk toward the global estimate.

    Returns ``(weights, n_global, n_regime, fallback)`` where ``fallback`` is
    ``""`` (use W3), ``"w0"`` (global samples < 12) or ``"w2"`` (regime missing
    or regime samples < 5).
    """
    idx_of = {d: i for i, d in enumerate(dates)}
    a = pd.Timestamp(anchor_date).normalize()
    mature = _mature(pairs, close_time_utc(a))

    global_window = _window_set(dates, idx_of, a, GLOBAL_WINDOW_DAYS)
    g = mature[mature["anchor_date"].isin(global_window)]
    n_global = int(len(g))
    if n_global < min_global:
        return None, n_global, 0, "w0"

    if not current_regime:
        return None, n_global, 0, "w2"

    regime_window = _window_set(dates, idx_of, a, REGIME_WINDOW_DAYS)
    rw = mature[mature["anchor_date"].isin(regime_window)]
    rw = rw[rw["anchor_date"].map(lambda d: regime_by_date.get(d, "")) == current_regime]
    n_regime = int(len(rw))
    if n_regime < min_regime:
        return None, n_global, n_regime, "w2"

    hits_global = {e: int(g[f"hit_{e}"].sum()) for e in experts}
    hits_regime = {e: int(rw[f"hit_{e}"].sum()) for e in experts}
    weights = shrink_estimate(hits_regime, n_regime, hits_global, n_global, lambda_, experts)
    return weights, n_global, n_regime, ""


def _anchor_maps(dates):
    ids = anchor_indices(dates, ANCHOR_STEP, HORIZON_TRADING_DAYS)
    date_by_id = {i: dates[j] for i, j in enumerate(ids)}
    id_by_date = {dates[j]: i for i, j in enumerate(ids)}
    return date_by_id, id_by_date


def estimate_weights(evaluation, dates, folds, regime_by_fold, experts=EXPERTS):
    """Full W0-W3 weight table over each fold's calibration/test anchors.

    ``regime_by_fold`` maps ``fold.index`` -> ``{date: regime}`` using that
    fold's frozen threshold labels (from ``output/regime_history/v1``).
    """
    pairs = build_pairs(evaluation, experts)
    dates = [pd.Timestamp(d).normalize() for d in dates]
    _, id_by_date = _anchor_maps(dates)

    avail = {
        (int(r.anchor_id), r.expert_id): bool(r.available)
        for r in evaluation.itertuples(index=False)
    }
    w0 = w0_raw(experts)
    rows = []

    for fold in folds:
        regime_by_date = regime_by_fold[fold.index]
        cal_start = pd.Timestamp(fold.calibration_start).normalize()
        cal_end = pd.Timestamp(fold.calibration_end).normalize()
        test_end = pd.Timestamp(fold.test_end).normalize()
        decision_dates = [
            d for d in dates if cal_start <= d <= test_end and d in id_by_date
        ]

        w1_weights, _n_train = w1_static(pairs, fold, experts)

        for d in decision_dates:
            anchor_id = id_by_date[d]
            available = {e for e in experts if avail.get((anchor_id, e), False)}
            regime = regime_by_date.get(d, "")

            def _emit(method, final_w, n_global, n_regime, fb, reason):
                rows.append(
                    {
                        "fold_id": int(fold.index),
                        "anchor_id": anchor_id,
                        "anchor_date": d,
                        "split": "calibration" if d <= cal_end else "test",
                        "method": method,
                        "regime": regime,
                        "w_technical": final_w.get("technical", 0.0),
                        "w_fundamental": final_w.get("fundamental", 0.0),
                        "n_global": n_global,
                        "n_regime": n_regime,
                        "fallback_to": fb,
                        "fallback_reason": reason,
                    }
                )

            _emit(W0, apply_availability(w0, available), 0, 0, "", "")

            if w1_weights is None:
                _emit(W1, apply_availability(w0, available), 0, 0, W0, "train_pairs_below_12")
            else:
                _emit(W1, apply_availability(w1_weights, available), 0, 0, "", "")

            w2_weights, n_global = w2_global(pairs, dates, d, experts)
            if w2_weights is None:
                _emit(W2, apply_availability(w0, available), n_global, 0, W0, "global_pairs_below_12")
            else:
                _emit(W2, apply_availability(w2_weights, available), n_global, 0, "", "")

            w3_weights, n_global3, n_regime, fb = w3_regime(
                pairs, dates, d, experts, regime_by_date, regime
            )
            if fb == "w0":
                _emit(W3, apply_availability(w0, available), n_global3, n_regime, W0, "global_pairs_below_12")
            elif fb == "w2":
                w2_weights2, _ = w2_global(pairs, dates, d, experts)
                if w2_weights2 is None:
                    w2_weights2 = w0
                reason = "regime_missing" if not regime else "regime_samples_below_5"
                _emit(W3, apply_availability(w2_weights2, available), n_global3, n_regime, W2, reason)
            else:
                _emit(W3, apply_availability(w3_weights, available), n_global3, n_regime, "", "")

    return pd.DataFrame(rows, columns=WEIGHT_COLUMNS)
