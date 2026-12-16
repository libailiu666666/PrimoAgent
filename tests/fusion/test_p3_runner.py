"""P3 runner integration tests (synthetic universe).

Verifies the runner produces all 8 strategies, correct result/equity/decision-log
counts, and sensible pooled metrics.
"""
from __future__ import annotations

import pandas as pd

from src.experiments.data import UniversePrices
from src.experiments.folds import Fold
from src.fusion.p3_runner import run_fusion_experiment

SYMBOLS = ["A", "B", "C", "D"]


def _prices(dates):
    n = len(dates)
    out = {}
    for i, s in enumerate(SYMBOLS):
        base = 100.0 + 10.0 * i
        close = [base * (1.0 + 0.005 * k) for k in range(n)]
        open_ = [c * 0.999 for c in close]
        out[s] = pd.DataFrame(
            {"open": open_, "close": close},
            index=pd.DatetimeIndex(dates, name="date"),
        )
    return out


def _evaluation(anchor_ids):
    rows = []
    for aid in anchor_ids:
        rows.append(
            {"anchor_id": aid, "expert_id": "technical", "selected_symbols": ["A", "B"],
             "available": True, "cash_target": False}
        )
        rows.append(
            {"anchor_id": aid, "expert_id": "fundamental", "selected_symbols": ["C", "D"],
             "available": True, "cash_target": False}
        )
    return pd.DataFrame(rows)


def _weights(anchor_ids, dates):
    rows = []
    for aid, d in zip(anchor_ids, dates):
        for m, wt in (("w0", 0.5), ("w1", 0.55), ("w2", 0.45), ("w3", 0.52)):
            rows.append(
                {"fold_id": 0, "anchor_id": aid, "anchor_date": d, "split": "test",
                 "method": m, "regime": "Bull", "w_technical": wt,
                 "w_fundamental": 1.0 - wt, "n_global": 23, "n_regime": 12,
                 "fallback_to": "", "fallback_reason": ""}
            )
    return pd.DataFrame(rows)


def _setup():
    dates = [pd.Timestamp(d) for d in pd.bdate_range("2021-01-01", periods=60)]
    fold = Fold(
        index=0,
        train_start=dates[0], train_end=dates[29],
        calibration_start=dates[30], calibration_end=dates[39],
        test_start=dates[40], test_end=dates[59],
    )
    universe = UniversePrices(prices=_prices(dates), dates=dates)
    spy = pd.DataFrame(
        {"open": [100.0] * len(dates), "close": [100.0 * (1 + 0.003 * k) for k in range(len(dates))]},
        index=pd.DatetimeIndex(dates, name="date"),
    )
    anchor_ids = [0, 1, 2, 3]
    anchor_dates = [dates[40], dates[45], dates[50], dates[55]]
    evaluation = _evaluation(anchor_ids)
    weights = _weights(anchor_ids, anchor_dates)
    return universe, spy, [fold], evaluation, weights


def test_run_all_strategies():
    universe, spy, folds, evaluation, weights = _setup()
    out = run_fusion_experiment(
        universe=universe, spy_aligned=spy, folds=folds,
        evaluation=evaluation, weights_df=weights,
        initial_capital=100000.0, cost_grid=[10.0], slippage_bps=0.0,
    )
    strategies = {r["strategy"] for r in out["results"]}
    assert strategies == {"b0", "b1", "b2", "b3", "w0", "w1", "w2", "w3"}
    assert len(out["results"]) == 8  # 8 strategies x 1 fold x 1 cost
    assert set(out["pooled"].keys()) == strategies
    assert len(out["equity"]) == 8
    # 7 five-day strategies x 4 test anchors
    assert len(out["decision_logs"]) == 28


def test_pooled_metrics_present():
    universe, spy, folds, evaluation, weights = _setup()
    out = run_fusion_experiment(
        universe=universe, spy_aligned=spy, folds=folds,
        evaluation=evaluation, weights_df=weights,
        initial_capital=100000.0, cost_grid=[10.0], slippage_bps=0.0,
    )
    p = out["pooled"]["w0"][10.0]
    for key in ("total_return", "annualized_return", "sharpe_ratio", "max_drawdown",
                "turnover_rate", "total_cost", "n_trades", "avg_cash_ratio",
                "avg_holdings_count"):
        assert key in p


def test_b1_holds_all_symbols():
    universe, spy, folds, evaluation, weights = _setup()
    out = run_fusion_experiment(
        universe=universe, spy_aligned=spy, folds=folds,
        evaluation=evaluation, weights_df=weights,
        initial_capital=100000.0, cost_grid=[10.0], slippage_bps=0.0,
    )
    b1 = [r for r in out["results"] if r["strategy"] == "b1"][0]
    assert b1["metrics"]["avg_holdings_count"] > 3.5  # ~4 symbols (first day all cash)
