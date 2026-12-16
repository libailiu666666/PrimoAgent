"""P5B execution-engine integration tests (synthetic, no frozen artifacts).

These verify the wiring between the Risk Optimizer and the P3 execution engine:
R0 reproduces P3 bit-for-bit, the risk overlay is injected between the base
target and execution, decisions carry the full diagnostic chain, and the
fixed-exposure arm stays a hard upper bound.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.experiments.execution import CostModel
from src.fusion.p3_execution import run_p3_backtest
from src.risk_optimizer.constants import FIXED_EXPOSURE, R0, R1, R2, R3
from src.risk_optimizer.p5b_execution import run_p5b_backtest


def _synthetic(symbols=("A", "B", "C"), n=80, seed=0, drift=0.0):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2024-01-01", periods=n)
    prices = {}
    for j, s in enumerate(symbols):
        base = 100.0 + 10.0 * j
        close = base * np.cumprod(1.0 + rng.normal(0.0, 0.01, n) + drift)
        open_ = close * (1.0 + rng.normal(0.0, 0.0005, n))
        prices[s] = pd.DataFrame(
            {
                "open": open_,
                "high": close * 1.01,
                "low": close * 0.99,
                "close": close,
                "volume": np.full(n, 1e6),
            },
            index=pd.DatetimeIndex(dates, name="date"),
        )
    return prices, list(dates)


def _high_vol_prices(symbols=("A", "B"), n=100):
    """Alternating +10%/-9% closes -> ~150% annualized vol (k << 1)."""
    dates = pd.bdate_range("2024-01-01", periods=n)
    close = np.array([110.0 if i % 2 == 0 else 100.0 for i in range(n)])
    prices = {}
    for s in symbols:
        prices[s] = pd.DataFrame(
            {
                "open": close,
                "high": close * 1.01,
                "low": close * 0.99,
                "close": close,
                "volume": np.full(n, 1e6),
            },
            index=pd.DatetimeIndex(dates, name="date"),
        )
    return prices, list(dates)


def _closes(prices):
    return pd.DataFrame({s: prices[s]["close"] for s in sorted(prices)})


def _equal_weight(prices):
    syms = sorted(prices)
    w = {s: 1.0 / len(syms) for s in syms}
    return lambda d: w


def test_r0_reproduces_p3_exactly():
    prices, dates = _synthetic(n=80)
    closes = _closes(prices)
    rebalance = set(dates[::5])
    cost = CostModel(initial_capital=100000, commission_bps=10, slippage_bps=0)
    fn = _equal_weight(prices)

    ref = run_p3_backtest("b1", dates, prices, cost, rebalance, fn, fold_index=0)
    got, decisions = run_p5b_backtest(
        "b1_r0", dates, prices, closes, cost, rebalance, fn, mode=R0, fold_index=0
    )

    pd.testing.assert_series_equal(ref.equity, got.equity)
    pd.testing.assert_series_equal(ref.cash_ratio, got.cash_ratio)
    pd.testing.assert_series_equal(ref.holdings_count, got.holdings_count)
    assert ref.total_commission == pytest.approx(got.total_commission, abs=1e-9)
    assert ref.total_slippage == pytest.approx(got.total_slippage, abs=1e-9)
    assert ref.total_turnover == pytest.approx(got.total_turnover, abs=1e-9)
    assert len(ref.fills) == len(got.fills)
    assert len(decisions) == len(rebalance)
    for d in decisions:
        assert d["mode"] == R0
        assert d["estimated_vol"] is None
        assert d["turnover"] is None


def test_r1_delevers_on_high_vol_and_records_vol():
    prices, dates = _high_vol_prices(n=100)
    closes = _closes(prices)
    rebalance = set(dates[::5])
    cost = CostModel(initial_capital=100000, commission_bps=0, slippage_bps=0)
    fn = _equal_weight(prices)

    _, decisions = run_p5b_backtest(
        "b1_r1", dates, prices, closes, cost, rebalance, fn, mode=R1, fold_index=0
    )
    assert decisions
    # Every anchor after the 60-day window fills has k < 1 (vol ~150%).
    with_k = [d for d in decisions if d["vol_scale_k"] is not None and d["vol_scale_k"] < 1.0]
    assert with_k, "expected at least one de-levered decision on high-vol data"
    for d in decisions:
        assert d["mode"] == R1
        assert d["final_stock_exposure"] <= 1.0 + 1e-9
        if d["vol_scale_k"] is not None:
            # Equal-weight base sums to 1.0 -> exposure == k.
            assert d["final_stock_exposure"] == pytest.approx(d["vol_scale_k"])


def test_r2_first_build_then_controls_on_large_move():
    prices, dates = _synthetic(symbols=("A", "B"), n=30)
    closes = _closes(prices)
    rebalance = set(dates[::5])
    cost = CostModel(initial_capital=100000, commission_bps=0, slippage_bps=0)

    seq = [{"A": 1.0}, {"B": 1.0}]

    def fn(d):
        i = dates.index(d) // 5
        return seq[i % 2]

    _, decisions = run_p5b_backtest(
        "b1_r2", dates, prices, closes, cost, rebalance, fn, mode=R2, fold_index=0
    )
    assert decisions[0]["first_build"] is True
    assert decisions[0]["turnover_controlled"] is False
    # Second anchor moves all-A -> all-B: one-sided turnover ~1.0 > budget 0.2.
    assert decisions[1]["first_build"] is False
    assert decisions[1]["turnover_controlled"] is True
    assert decisions[1]["turnover_eta"] == pytest.approx(0.2, abs=1e-6)
    assert decisions[1]["final_stock_exposure"] == pytest.approx(1.0, abs=1e-6)
    fw = decisions[1]["final_weights"]
    assert fw["A"] == pytest.approx(0.8, abs=1e-6)
    assert fw["B"] == pytest.approx(0.2, abs=1e-6)


def test_r3_flags_risk_target_not_reached_when_turnover_binds():
    prices, dates = _high_vol_prices(symbols=("A", "B"), n=100)
    closes = _closes(prices)
    # First anchor builds all-A; second anchor (60 days later) targets all-B with
    # a full 60-day history, so vol targeting de-levers B heavily (k << 1) while
    # turnover control caps the move away from all-A -> the risk target is missed.
    rebalance = {dates[0], dates[60]}
    cost = CostModel(initial_capital=100000, commission_bps=0, slippage_bps=0)

    def fn(d):
        return {"A": 1.0} if d == dates[0] else {"B": 1.0}

    _, decisions = run_p5b_backtest(
        "b1_r3", dates, prices, closes, cost, rebalance, fn, mode=R3, fold_index=0
    )
    assert len(decisions) == 2
    assert decisions[0]["first_build"] is True
    assert decisions[1]["turnover_controlled"] is True
    assert decisions[1]["vol_scale_k"] is not None and decisions[1]["vol_scale_k"] < 1.0
    assert "risk_target_not_reached" in decisions[1]["flags"]


def test_fixed_exposure_is_hard_upper_bound():
    prices, dates = _synthetic(n=80)
    closes = _closes(prices)
    rebalance = set(dates[::5])
    cost = CostModel(initial_capital=100000, commission_bps=0, slippage_bps=0)
    fn = _equal_weight(prices)

    _, decisions = run_p5b_backtest(
        "b1_fixed_exposure", dates, prices, closes, cost, rebalance, fn,
        mode=FIXED_EXPOSURE, fixed_exposure=0.4, fold_index=0,
    )
    # Equal-weight base sums to 1.0 -> every decision scales to exactly 0.4.
    assert all(d["fixed_exposure"] == pytest.approx(0.4) for d in decisions)
    assert all(d["final_stock_exposure"] == pytest.approx(0.4) for d in decisions)


def test_all_modes_nonnegative_no_leverage():
    prices, dates = _synthetic(n=80)
    closes = _closes(prices)
    rebalance = set(dates[::5])
    cost = CostModel(initial_capital=100000, commission_bps=10, slippage_bps=0)
    fn = _equal_weight(prices)

    for mode, kw in (
        (R0, {}),
        (R1, {}),
        (R2, {}),
        (R3, {}),
        (FIXED_EXPOSURE, {"fixed_exposure": 0.5}),
    ):
        _, decisions = run_p5b_backtest(
            "x", dates, prices, closes, cost, rebalance, fn, mode=mode, fold_index=0, **kw
        )
        for d in decisions:
            assert all(w >= 0.0 for w in d["final_weights"].values())
            assert d["final_stock_exposure"] <= 1.0 + 1e-9
