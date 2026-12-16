"""P3 walk-forward fusion experiment runner (core, no file I/O).

Executes the eight strategies over the frozen 5-fold walk-forward protocol and
returns a structured result dict. This module is intentionally pure so it can be
tested in isolation; the CLI in ``scripts/experiments/run_fusion_experiment.py``
handles persistence, figures, and manifests.

Strategies:

- ``b0`` — tradeable SPY buy-and-hold (frozen Gate 2 engine, costed).
- ``b1`` — 30-stock equal weight, rebalanced at the fixed 5-day anchors.
- ``b2`` / ``b3`` — technical / fundamental expert target only, 5-day anchors.
- ``w0``-``w3`` — fused expert target using the frozen W0-W3 weights.

Formal returns use only the TEST interval of each fold; folds are independently
reset to ``initial_capital``. Every strategy shares the same fixed 5-trading-day
anchor grid and the same cash-safe, long-only execution engine.
"""
from __future__ import annotations

from typing import Dict, List

import numpy as np
import pandas as pd

from ..experiments.execution import CostModel, run_backtest
from ..experiments.folds import select_dates
from ..experiments.metrics import attach_returns, compute_metrics, pool_metrics
from ..experiments.strategies import BuyAndHoldStrategy
from .p3_execution import run_p3_backtest
from .p3_targets import (
    B0,
    FIVE_DAY_STRATEGIES,
    build_expert_target_index,
    build_weight_index,
    decision_record,
    target_weights_for,
)


def _test_anchors(weights_df: pd.DataFrame, fold_index: int) -> List[dict]:
    """Sorted test-anchor rows (anchor_id, anchor_date) for one fold."""
    sub = weights_df[
        (weights_df["fold_id"] == fold_index) & (weights_df["split"] == "test")
    ]
    seen: Dict[int, pd.Timestamp] = {}
    for r in sub.itertuples(index=False):
        seen[int(r.anchor_id)] = pd.Timestamp(r.anchor_date).normalize()
    return [
        {"anchor_id": aid, "anchor_date": d}
        for aid, d in sorted(seen.items(), key=lambda kv: kv[1])
    ]


def _target_schedule(
    strategy: str,
    fold_index: int,
    anchors: List[dict],
    symbols: List[str],
    expert_index,
    weight_index,
) -> Dict[pd.Timestamp, Dict[str, float]]:
    """Map decision date -> stock target weights for one (strategy, fold)."""
    schedule: Dict[pd.Timestamp, Dict[str, float]] = {}
    for a in anchors:
        schedule[a["anchor_date"]] = target_weights_for(
            strategy, fold_index, a["anchor_id"], symbols, expert_index, weight_index
        )
    return schedule


def _result_record(
    strategy: str,
    fold_index: int,
    cost_bps: float,
    res,
    initial_capital: float,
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


def run_fusion_experiment(
    *,
    universe,
    spy_aligned,
    folds,
    evaluation: pd.DataFrame,
    weights_df: pd.DataFrame,
    initial_capital: float,
    cost_grid: List[float],
    slippage_bps: float,
) -> Dict:
    """Run all strategies over all folds/costs; return a structured dict."""
    symbols = universe.symbols
    expert_index = build_expert_target_index(evaluation)
    weight_index = build_weight_index(weights_df)

    results: List[dict] = []
    equity: Dict[str, pd.Series] = {}
    fills: Dict[str, list] = {}
    decision_logs: List[dict] = []

    for fold in folds:
        test_dates = select_dates(universe.dates, fold.test_start, fold.test_end)
        if not test_dates:
            continue
        anchors = _test_anchors(weights_df, fold.index)

        for strategy in FIVE_DAY_STRATEGIES:
            schedule = _target_schedule(
                strategy, fold.index, anchors, symbols, expert_index, weight_index
            )
            rebalance_dates = {a["anchor_date"] for a in anchors}
            for cost_bps in cost_grid:
                cost = CostModel(
                    initial_capital=initial_capital,
                    commission_bps=float(cost_bps),
                    slippage_bps=float(slippage_bps),
                )
                res = run_p3_backtest(
                    strategy, test_dates, universe.prices, cost, rebalance_dates,
                    lambda d: schedule.get(d, {}), fold_index=fold.index,
                )
                key = f"{strategy}_fold{fold.index}_cost{int(cost_bps)}"
                results.append(
                    _result_record(strategy, fold.index, cost_bps, res, initial_capital)
                )
                equity[key] = res.equity
                fills[key] = [f.as_dict() for f in res.fills]
            for a in anchors:
                decision_logs.append(
                    decision_record(
                        strategy, fold.index, a["anchor_id"], a["anchor_date"],
                        symbols, expert_index, weight_index,
                    )
                )

        if spy_aligned is not None:
            strat = BuyAndHoldStrategy()
            for cost_bps in cost_grid:
                cost = CostModel(
                    initial_capital=initial_capital,
                    commission_bps=float(cost_bps),
                    slippage_bps=float(slippage_bps),
                )
                res = run_backtest(strat, test_dates, {"SPY": spy_aligned}, cost, {0}, fold.index)
                key = f"{B0}_fold{fold.index}_cost{int(cost_bps)}"
                results.append(
                    _result_record(B0, fold.index, cost_bps, res, initial_capital)
                )
                equity[key] = res.equity
                fills[key] = [f.as_dict() for f in res.fills]

    pooled = _pool(results, cost_grid, initial_capital)

    return {
        "folds": [f.as_dict() for f in folds],
        "results": results,
        "equity": equity,
        "fills": fills,
        "decision_logs": decision_logs,
        "pooled": pooled,
    }


def _pool(
    results: List[dict], cost_grid: List[float], initial_capital: float
) -> Dict[str, Dict[float, dict]]:
    """Pool per-fold daily returns into one chained series per (strategy, cost)."""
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
