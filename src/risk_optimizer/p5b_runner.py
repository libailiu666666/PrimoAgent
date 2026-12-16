"""P5B risk-overlay walk-forward runner (core, no file I/O).

Runs the ten risk arms — ``{b1, w0} x {r0, r1, r2, r3, fixed_exposure}`` — over
the frozen 5-fold walk-forward protocol. Before any risk arm is run, an explicit
R0 gate reproduces P3 B1/W0 (per fold, per cost) and refuses to continue on any
material mismatch. The fixed-exposure arm is driven by a fold-level budget frozen
from the calibration-mean R1 exposure (never fitted on test data).

The module is pure (no file I/O); the CLI in
``scripts/experiments/run_risk_experiment.py`` handles persistence, figures, and
manifests.
"""
from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from ..experiments.execution import CostModel
from ..experiments.folds import select_dates
from ..experiments.metrics import attach_returns, compute_metrics, pool_metrics
from ..fusion.p3_execution import P3BacktestResult, run_p3_backtest
from ..fusion.p3_targets import (
    B1,
    W0,
    build_expert_target_index,
    build_weight_index,
    target_weights_for,
)
from .constants import (
    FIXED_EXPOSURE,
    MODES,
    R0,
    TARGET_VOL,
    TURNOVER_BUDGET,
)
from .pipeline import calibration_mean_exposure
from .targeting import apply_volatility_target
from .history import portfolio_return_series
from .p5b_execution import run_p5b_backtest

BASES = (B1, W0)


def _anchors(weights_df: pd.DataFrame, fold_index: int, split: str) -> List[dict]:
    """Sorted anchor rows (anchor_id, anchor_date) for one fold/split."""
    sub = weights_df[
        (weights_df["fold_id"] == fold_index) & (weights_df["split"] == split)
    ]
    seen: Dict[int, pd.Timestamp] = {}
    for r in sub.itertuples(index=False):
        seen[int(r.anchor_id)] = pd.Timestamp(r.anchor_date).normalize()
    return [
        {"anchor_id": aid, "anchor_date": d}
        for aid, d in sorted(seen.items(), key=lambda kv: kv[1])
    ]


def _base_schedule(
    base: str,
    fold_index: int,
    anchors: List[dict],
    symbols: List[str],
    expert_index,
    weight_index,
) -> Dict[pd.Timestamp, Dict[str, float]]:
    """Map decision date -> base stock target weights for one (base, fold)."""
    schedule: Dict[pd.Timestamp, Dict[str, float]] = {}
    for a in anchors:
        schedule[a["anchor_date"]] = target_weights_for(
            base, fold_index, a["anchor_id"], symbols, expert_index, weight_index
        )
    return schedule


def calibrate_fixed_budgets(
    universe,
    weights_df: pd.DataFrame,
    evaluation: pd.DataFrame,
    folds,
    target_vol: float = TARGET_VOL,
) -> Dict[tuple, float]:
    """Fold-level fixed-exposure budget = calibration-mean R1 exposure."""
    symbols = universe.symbols
    closes = pd.DataFrame({s: universe.prices[s]["close"] for s in symbols})
    expert_index = build_expert_target_index(evaluation)
    weight_index = build_weight_index(weights_df)

    budgets: Dict[tuple, float] = {}
    for fold in folds:
        cal_anchors = _anchors(weights_df, fold.index, "calibration")
        for base in BASES:
            exposures: List[float] = []
            for a in cal_anchors:
                w = target_weights_for(
                    base, fold.index, a["anchor_id"], symbols, expert_index, weight_index
                )
                returns, _ = portfolio_return_series(w, closes, a["anchor_date"])
                vt = apply_volatility_target(w, returns, target_vol)
                exposures.append(vt.stock_exposure)
            budgets[(base, fold.index)] = calibration_mean_exposure(exposures)
    return budgets


def _compare_r0(ref: P3BacktestResult, got: P3BacktestResult, tol: float = 1e-6) -> List[str]:
    problems: List[str] = []
    if len(ref.equity) != len(got.equity):
        problems.append(f"equity length {len(ref.equity)} != {len(got.equity)}")
    elif len(ref.equity):
        eq_diff = float((ref.equity - got.equity).abs().max())
        if eq_diff > tol:
            problems.append(f"equity max abs diff {eq_diff:.3e} > {tol}")
    if len(ref.fills) != len(got.fills):
        problems.append(f"n_fills {len(ref.fills)} != {len(got.fills)}")
    for name, a, b in (
        ("commission", ref.total_commission, got.total_commission),
        ("slippage", ref.total_slippage, got.total_slippage),
        ("turnover", ref.total_turnover, got.total_turnover),
    ):
        if abs(a - b) > tol:
            problems.append(f"total_{name} {a:.6f} != {b:.6f}")
    if not ref.holdings_count.equals(got.holdings_count):
        problems.append("holdings_count series differs")
    return problems


def verify_r0_gate(
    universe,
    weights_df: pd.DataFrame,
    evaluation: pd.DataFrame,
    folds,
    initial_capital: float,
    cost_grid: List[float],
    slippage_bps: float,
    tol: float = 1e-6,
) -> Dict:
    """Reproduce P3 B1/W0 with the P5B engine in R0 mode; raise on mismatch."""
    symbols = universe.symbols
    closes = pd.DataFrame({s: universe.prices[s]["close"] for s in symbols})
    expert_index = build_expert_target_index(evaluation)
    weight_index = build_weight_index(weights_df)

    failures: List[str] = []
    checked = 0
    for fold in folds:
        test_dates = select_dates(universe.dates, fold.test_start, fold.test_end)
        if not test_dates:
            continue
        anchors = _anchors(weights_df, fold.index, "test")
        rebalance_dates = {a["anchor_date"] for a in anchors}
        for base in BASES:
            schedule = _base_schedule(
                base, fold.index, anchors, symbols, expert_index, weight_index
            )
            fn = lambda d, sched=schedule: sched.get(d, {})
            for cost_bps in cost_grid:
                cost = CostModel(
                    initial_capital=initial_capital,
                    commission_bps=float(cost_bps),
                    slippage_bps=float(slippage_bps),
                )
                ref = run_p3_backtest(
                    base, test_dates, universe.prices, cost, rebalance_dates,
                    fn, fold_index=fold.index,
                )
                got, _ = run_p5b_backtest(
                    f"{base}_{R0}", test_dates, universe.prices, closes, cost,
                    rebalance_dates, fn, mode=R0, fold_index=fold.index,
                )
                checked += 1
                for p in _compare_r0(ref, got, tol):
                    failures.append(f"{base} fold{fold.index} cost{int(cost_bps)}: {p}")

    if failures:
        raise RuntimeError("P5B R0 gate failed — P3 reproduction mismatch:\n" + "\n".join(failures))
    return {"checked": checked, "failures": 0, "ok": True}


def _result_record(
    strategy: str, fold_index: int, cost_bps: float, res, initial_capital: float
) -> dict:
    metrics = compute_metrics(
        res.equity,
        initial_capital,
        res.total_commission,
        res.total_slippage,
        res.total_turnover,
        n_trades=len(res.fills),
    )
    metrics = attach_returns(metrics, res.equity)
    extra = getattr(res, "cash_ratio", None)
    holdings = getattr(res, "holdings_count", None)
    metrics["avg_cash_ratio"] = (
        float(extra.mean()) if extra is not None and len(extra) else float("nan")
    )
    metrics["avg_holdings_count"] = (
        float(holdings.mean()) if holdings is not None and len(holdings) else float("nan")
    )
    return {
        "strategy": strategy,
        "fold": fold_index,
        "cost_bps": float(cost_bps),
        "metrics": {k: v for k, v in metrics.items() if not k.startswith("_")},
        "_returns": metrics.get("_returns"),
    }


def run_risk_experiment(
    *,
    universe,
    folds,
    evaluation: pd.DataFrame,
    weights_df: pd.DataFrame,
    initial_capital: float,
    cost_grid: List[float],
    slippage_bps: float,
    target_vol: float = TARGET_VOL,
    turnover_budget: float = TURNOVER_BUDGET,
    verify_r0: bool = True,
) -> Dict:
    """Run the 10 risk arms over all folds/costs; return a structured dict."""
    symbols = universe.symbols
    expert_index = build_expert_target_index(evaluation)
    weight_index = build_weight_index(weights_df)
    closes = pd.DataFrame({s: universe.prices[s]["close"] for s in symbols})

    fixed_budgets = calibrate_fixed_budgets(
        universe, weights_df, evaluation, folds, target_vol
    )

    r0_gate = (
        verify_r0_gate(
            universe, weights_df, evaluation, folds,
            initial_capital, cost_grid, slippage_bps,
        )
        if verify_r0
        else {"checked": 0, "ok": False, "skipped": True}
    )

    results: List[dict] = []
    equity: Dict[str, pd.Series] = {}
    fills: Dict[str, list] = {}
    risk_diagnostics: List[dict] = []

    for fold in folds:
        test_dates = select_dates(universe.dates, fold.test_start, fold.test_end)
        if not test_dates:
            continue
        anchors = _anchors(weights_df, fold.index, "test")
        rebalance_dates = {a["anchor_date"] for a in anchors}

        for base in BASES:
            schedule = _base_schedule(
                base, fold.index, anchors, symbols, expert_index, weight_index
            )
            fn = lambda d, sched=schedule: sched.get(d, {})
            for mode in MODES:
                strategy = f"{base}_{mode}"
                fixed_exposure = (
                    fixed_budgets[(base, fold.index)]
                    if mode == FIXED_EXPOSURE
                    else None
                )
                for cost_bps in cost_grid:
                    cost = CostModel(
                        initial_capital=initial_capital,
                        commission_bps=float(cost_bps),
                        slippage_bps=float(slippage_bps),
                    )
                    res, decisions = run_p5b_backtest(
                        strategy, test_dates, universe.prices, closes, cost,
                        rebalance_dates, fn, mode=mode, fold_index=fold.index,
                        target_vol=target_vol, turnover_budget=turnover_budget,
                        fixed_exposure=fixed_exposure,
                    )
                    key = f"{strategy}_fold{fold.index}_cost{int(cost_bps)}"
                    results.append(
                        _result_record(strategy, fold.index, cost_bps, res, initial_capital)
                    )
                    equity[key] = res.equity
                    fills[key] = [f.as_dict() for f in res.fills]
                    for dec in decisions:
                        dec["strategy"] = strategy
                        dec["fold"] = fold.index
                        dec["cost_bps"] = float(cost_bps)
                        risk_diagnostics.append(dec)

    pooled = _pool(results, cost_grid, initial_capital)

    return {
        "folds": [f.as_dict() for f in folds],
        "results": results,
        "equity": equity,
        "fills": fills,
        "risk_diagnostics": risk_diagnostics,
        "fixed_budgets": {f"{b}_fold{f}": v for (b, f), v in fixed_budgets.items()},
        "r0_gate": r0_gate,
        "pooled": pooled,
    }


def _pool(
    results: List[dict], cost_grid: List[float], initial_capital: float
) -> Dict[str, Dict[float, dict]]:
    strategies = sorted({r["strategy"] for r in results})
    out: Dict[str, Dict[float, dict]] = {}
    for s in strategies:
        out[s] = {}
        for c in cost_grid:
            per_fold = [
                r for r in results if r["strategy"] == s and r["cost_bps"] == float(c)
            ]
            if not per_fold:
                continue
            pooled = pool_metrics(per_fold)
            pooled["total_turnover"] = float(
                sum(r["metrics"]["total_turnover"] for r in per_fold)
            )
            pooled["total_cost"] = float(
                sum(r["metrics"]["total_cost"] for r in per_fold)
            )
            pooled["n_trades"] = int(sum(r["metrics"]["n_trades"] for r in per_fold))
            pooled["turnover_rate"] = pooled["total_turnover"] / float(initial_capital)
            pooled["avg_cash_ratio"] = float(
                np.mean([r["metrics"]["avg_cash_ratio"] for r in per_fold])
            )
            pooled["avg_holdings_count"] = float(
                np.mean([r["metrics"]["avg_holdings_count"] for r in per_fold])
            )
            out[s][float(c)] = pooled
    return out
