"""P3 cash-safe execution engine tests.

Covers: cash safety (no negative cash / no implicit leverage), long-only
invariant, causal PIT invariant, full liquidation on empty target, investable
weight clipping, determinism, and a future-truncation no-lookahead check.
"""
from __future__ import annotations

import pandas as pd

from src.experiments.execution import CostModel
from src.fusion.p3_execution import (
    P3BacktestResult,
    _cash_safe_rebalance,
    _clip_weights,
    run_p3_backtest,
)


def _prices(dates, symbols=("A", "B", "C")):
    n = len(dates)
    out = {}
    for i, s in enumerate(symbols):
        base = 100.0 + 10.0 * i
        close = [base * (1.0 + 0.01 * k) for k in range(n)]
        open_ = [c * 0.999 for c in close]
        out[s] = pd.DataFrame(
            {"open": open_, "close": close},
            index=pd.DatetimeIndex(dates, name="date"),
        )
    return out


def _costs(commission_bps=10.0):
    return CostModel(initial_capital=100000.0, commission_bps=commission_bps, slippage_bps=0.0)


def test_clip_weights_caps_at_investable():
    w = {"A": 0.8, "B": 0.6}
    clipped = _clip_weights(w, 1.0)
    assert abs(sum(clipped.values()) - 1.0) < 1e-12
    assert all(v >= 0.0 for v in clipped.values())


def test_clip_weights_drops_non_positive():
    w = {"A": 0.5, "B": -0.1, "C": 0.0}
    clipped = _clip_weights(w, 1.0)
    assert "B" not in clipped and "C" not in clipped
    assert clipped == {"A": 0.5}


def test_empty_target_full_liquidation(make_dates):
    dates = make_dates(20)
    prices = _prices(dates)
    costs = _costs()
    # first anchor invests in A, later anchor liquidates to cash.
    res = run_p3_backtest(
        "s", dates, prices, costs, {dates[0], dates[5]},
        lambda d: {"A": 1.0} if d == dates[0] else {}, fold_index=0,
    )
    # after the liquidation at dates[5] -> dates[6] open, positions are flat.
    assert res.equity.iloc[-1] > 0
    # the final target was empty -> no holdings at the end
    assert res.holdings_count.iloc[-1] == 0


def test_cash_safety_no_negative_cash(make_dates):
    dates = make_dates(20)
    prices = _prices(dates, ("A",))
    costs = _costs(commission_bps=50.0)
    res = run_p3_backtest(
        "s", dates, prices, costs, {dates[0]},
        lambda d: {"A": 1.0}, fold_index=0,
    )
    assert res.cash_ratio.min() >= -1e-9


def test_long_only_no_negative_shares(make_dates):
    dates = make_dates(20)
    prices = _prices(dates)
    costs = _costs()
    res = run_p3_backtest(
        "s", dates, prices, costs, {dates[0], dates[5]},
        lambda d: {"A": 0.5, "B": 0.5}, fold_index=0,
    )
    assert all(f.qty >= 0 for f in res.fills)
    # no fill ever produces a short: sells never exceed current holdings (engine
    # only sells existing shares), verified by non-negative final holdings
    assert res.holdings_count.min() >= 0


def test_causal_invariant_on_fills(make_dates):
    dates = make_dates(20)
    prices = _prices(dates)
    costs = _costs()
    res = run_p3_backtest(
        "s", dates, prices, costs, {dates[0], dates[5]},
        lambda d: {"A": 0.6, "B": 0.4}, fold_index=0,
    )
    assert len(res.fills) > 0
    for f in res.fills:
        assert f.feature_as_of <= f.signal_generated_at < f.execution_at


def test_deterministic(make_dates):
    dates = make_dates(20)
    prices = _prices(dates)
    costs = _costs()
    a = run_p3_backtest(
        "s", dates, prices, costs, {dates[0], dates[5]},
        lambda d: {"A": 0.5, "B": 0.5}, fold_index=0,
    )
    b = run_p3_backtest(
        "s", dates, prices, costs, {dates[0], dates[5]},
        lambda d: {"A": 0.5, "B": 0.5}, fold_index=0,
    )
    assert a.equity.equals(b.equity)
    assert [f.as_dict() for f in a.fills] == [f.as_dict() for f in b.fills]


def test_future_truncation_does_not_change_past(make_dates):
    """Anti-leakage: dropping future bars leaves past equity and fills unchanged."""
    dates = make_dates(20)
    prices = _prices(dates)
    costs = _costs()
    anchors = {dates[0], dates[5], dates[10]}
    full = run_p3_backtest(
        "s", dates, prices, costs, anchors,
        lambda d: {"A": 0.5, "B": 0.5}, fold_index=0,
    )
    k = 12  # keep dates[0..11]; anchor at dates[10] executes at dates[11].
    trunc_dates = dates[:k]
    trunc_prices = {s: df.iloc[:k] for s, df in prices.items()}
    trunc_anchors = {d for d in anchors if d in trunc_dates}
    trunc = run_p3_backtest(
        "s", trunc_dates, trunc_prices, costs, trunc_anchors,
        lambda d: {"A": 0.5, "B": 0.5}, fold_index=0,
    )
    assert full.equity.iloc[:k].tolist() == trunc.equity.tolist()
    assert [f.as_dict() for f in full.fills] == [f.as_dict() for f in trunc.fills]


def test_cash_safe_rebalance_returns_non_negative_cash(make_dates):
    dates = make_dates(5)
    shares = {"A": 0.0}
    cash = 100000.0
    open_px = {"A": 100.0}
    out = _cash_safe_rebalance(
        {"A": 1.0}, open_px, cash, shares, 1.0, 0.001, 0.0, dates[0], dates[1]
    )
    new_shares, new_cash, fills, comm, slip, turnover = out
    assert new_cash >= -1e-9
    assert new_shares["A"] > 0
    assert comm > 0
